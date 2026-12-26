"""Κεντρική εφαρμογή FastAPI του Siphon: Endpoints /api/*, CORS, X-API-Key & Lifecycle."""

import asyncio
from contextlib import asynccontextmanager
import logging
from pathlib import Path
from typing import Any, AsyncIterator, Optional

from fastapi import Depends, FastAPI, HTTPException, Query, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse
import yt_dlp

from backend.auth import verify_api_key
from backend.config import settings
from backend.database import Database, utc_now_iso
from backend.models import (
    HealthResponse,
    IngestRequest,
    IngestResponse,
    JobPatchRequest,
    JobRecord,
    JobStatus,
    ParsedMetadata,
)
from backend.resolvers import get_resolver_for_url
from backend.services.metadata import extract_primary_artist
from backend.services.musicbrainz import MusicBrainzEnricher
from backend.services.navidrome import NavidromeScanner
from backend.services.organizer import (
    append_to_m3u_playlist,
    ensure_default_smart_playlist,
    list_existing_playlists,
    relocate_existing_track,
)
from backend.services.tagger import update_existing_m4a_tags
from backend.worker import IngestionWorker

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger(__name__)


def create_app(
    custom_db: Optional[Database] = None,
    start_background_worker: bool = True,
) -> FastAPI:
    """Εργοστασιακή συνάρτηση δημιουργίας του Siphon FastAPI app."""
    db = custom_db or Database(settings.db_path)
    enricher = MusicBrainzEnricher()
    scanner = NavidromeScanner(db=db)

    async def post_process_track(
        job: dict[str, Any], parsed: ParsedMetadata, final_file_path: str
    ) -> None:
        """Ενημερώνει τη λίστα .m3u (αν ζητήθηκε) και ενεργοποιεί debounced Navidrome scan."""
        playlist_name = (job.get("playlist_name") or "").strip()
        if playlist_name:
            await asyncio.to_thread(
                append_to_m3u_playlist,
                settings.music_dir,
                playlist_name,
                Path(final_file_path),
            )
        await scanner.notify_track_ingested()

    worker = IngestionWorker(
        db=db,
        enrich_hook=enricher.enrich,
        post_process_hook=post_process_track,
    )

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        settings.ensure_directories()
        ensure_default_smart_playlist(settings.music_dir)
        await db.init_db()
        if start_background_worker:
            worker.start()
        yield
        if worker.is_running:
            await worker.stop()

    app = FastAPI(
        title="Siphon",
        description="Self-hosted υπηρεσία λήψης, καθαρισμού metadata και οργάνωσης μουσικής για το Navidrome.",
        version="1.0.0",
        lifespan=lifespan,
    )

    app.state.db = db
    app.state.worker = worker
    app.state.scanner = scanner
    app.state.enricher = enricher

    # Πλήρης υποστήριξη CORS για το Siphon Browser Extension & το Dashboard
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=False,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    template_path = Path(__file__).parent / "templates" / "index.html"

    @app.get("/", response_class=HTMLResponse, include_in_schema=False)
    async def serve_dashboard() -> HTMLResponse:
        """Σερβίρει το ελαφρύ Web UI διαχείρισης ουράς και review metadata του Siphon."""
        html = await asyncio.to_thread(template_path.read_text, encoding="utf-8")
        return HTMLResponse(content=html)

    @app.get("/api/health", response_model=HealthResponse, dependencies=[Depends(verify_api_key)])
    async def get_health() -> HealthResponse:
        """Επιστρέφει την κατάσταση του Siphon, την έκδοση yt-dlp και σύνοψη ουράς."""
        pending = await db.count_jobs_by_status("pending")
        needs_review = await db.count_jobs_by_status("needs_review")
        return HealthResponse(
            status="ok",
            yt_dlp_version=yt_dlp.version.__version__,
            worker_running=worker.is_running,
            pending_jobs=pending,
            needs_review_jobs=needs_review,
        )

    @app.get("/api/playlists", dependencies=[Depends(verify_api_key)])
    async def get_playlists() -> dict[str, list[str]]:
        """Επιστρέφει τις υπάρχουσες .m3u λίστες για το dropdown του Browser Extension & του UI."""
        playlists = await asyncio.to_thread(list_existing_playlists, settings.music_dir)
        return {"playlists": playlists}

    @app.post("/api/navidrome/scan", dependencies=[Depends(verify_api_key)])
    async def force_navidrome_scan() -> dict[str, bool]:
        """Χειροκίνητη ενεργοποίηση Navidrome library scan από το UI."""
        triggered = await scanner.trigger_scan()
        return {"triggered": triggered}

    @app.post(
        "/api/ingest",
        response_model=IngestResponse,
        status_code=status.HTTP_201_CREATED,
        dependencies=[Depends(verify_api_key)],
    )
    async def ingest_url(payload: IngestRequest) -> IngestResponse:
        """Επικυρώνει το URL μέσω Resolver, φιλτράρει διπλότυπα και εντάσσει νέα jobs στην ουρά."""
        resolver = get_resolver_for_url(payload.url)
        if resolver is None:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Μη υποστηριζόμενο URL. Υποστηρίζονται σύνδεσμοι YouTube και YouTube Music.",
            )

        try:
            resolved_tracks = await resolver.resolve(
                payload.url, allow_playlist=payload.allow_playlist
            )
        except NotImplementedError as exc:
            raise HTTPException(
                status_code=status.HTTP_501_NOT_IMPLEMENTED,
                detail=str(exc),
            ) from exc
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=str(exc),
            ) from exc
        except Exception as exc:
            logger.exception("Σφάλμα κατά την ανάλυση του URL %s: %s", payload.url, exc)
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail=f"Αποτυχία επικοινωνίας με τον πάροχο: {exc}",
            ) from exc

        is_single = len(resolved_tracks) == 1
        queued_jobs: list[JobRecord] = []
        skipped_duplicates = 0

        for item in resolved_tracks:
            if await db.is_duplicate_source(item.source_platform, item.source_id):
                skipped_duplicates += 1
                continue

            target_playlist = (
                payload.playlist_name.strip()
                if payload.playlist_name and payload.playlist_name.strip()
                else item.playlist_name
            )

            job_dict = await db.enqueue_job(
                source_platform=item.source_platform,
                source_url=item.source_url,
                source_id=item.source_id,
                detected_artist=item.detected_artist,
                detected_title=item.detected_title,
                detected_album=item.detected_album,
                override_artist=payload.artist if is_single else None,
                override_title=payload.title if is_single else None,
                override_album=payload.album if is_single else None,
                playlist_name=target_playlist,
                grace_seconds=settings.ingest_grace_seconds,
                hold_for_edit=payload.hold_for_edit,
            )
            queued_jobs.append(JobRecord(**job_dict))

        return IngestResponse(
            queued_count=len(queued_jobs),
            skipped_duplicates=skipped_duplicates,
            jobs=queued_jobs,
        )

    @app.get(
        "/api/jobs",
        response_model=list[JobRecord],
        dependencies=[Depends(verify_api_key)],
    )
    async def list_jobs(
        job_status: Optional[JobStatus] = Query(default=None, alias="status"),
        limit: int = Query(default=100, ge=1, le=500),
    ) -> list[JobRecord]:
        """Επιστρέφει την τρέχουσα ουρά και το ιστορικό εργασιών."""
        rows = await db.list_jobs(status=job_status, limit=limit)
        return [JobRecord(**row) for row in rows]

    @app.patch(
        "/api/jobs/{job_id}",
        response_model=JobRecord,
        dependencies=[Depends(verify_api_key)],
    )
    async def patch_job(job_id: int, payload: JobPatchRequest) -> JobRecord:
        """Επεξεργάζεται metadata για pending/editing/needs_review/failed jobs και κάνει re-tag ή re-queue."""
        existing = await db.get_job(job_id)
        if not existing:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Το job #{job_id} δεν βρέθηκε.",
            )

        current_status = existing["status"]

        if payload.hold is True:
            if current_status == "pending":
                updated = await db.update_job(job_id, status="editing")
                assert updated is not None
                return JobRecord(**updated)
            return JobRecord(**existing)

        updates: dict[str, object] = {}
        if payload.artist is not None:
            updates["override_artist"] = payload.artist.strip() or None
        if payload.title is not None:
            updates["override_title"] = payload.title.strip() or None
        if payload.album is not None:
            updates["override_album"] = payload.album.strip() or None
        if payload.playlist_name is not None:
            updates["playlist_name"] = payload.playlist_name.strip() or None

        existing_file_str = existing.get("file_path")
        existing_file = Path(existing_file_str) if existing_file_str else None

        if existing_file and existing_file.exists() and current_status in {"needs_review", "completed"}:
            new_artist = (
                str(updates.get("override_artist") or "")
                or existing.get("override_artist")
                or existing.get("detected_artist")
                or "Unknown Artist"
            )
            new_title = (
                str(updates.get("override_title") or "")
                or existing.get("override_title")
                or existing.get("detected_title")
                or "Unknown Title"
            )
            new_album = (
                str(updates.get("override_album") or "")
                or existing.get("override_album")
                or existing.get("detected_album")
                or "Singles"
            )
            album_artist = extract_primary_artist(new_artist)

            await asyncio.to_thread(
                update_existing_m4a_tags,
                existing_file,
                artist=new_artist,
                album_artist=album_artist,
                title=new_title,
                album=new_album,
            )
            new_path = await asyncio.to_thread(
                relocate_existing_track,
                existing_file,
                settings.music_dir,
                artist=album_artist,
                album=new_album,
                title=new_title,
            )

            target_pl = str(
                updates.get("playlist_name")
                if "playlist_name" in updates
                else (existing.get("playlist_name") or "")
            ).strip()
            if target_pl:
                await asyncio.to_thread(
                    append_to_m3u_playlist,
                    settings.music_dir,
                    target_pl,
                    new_path,
                )

            await db.upsert_track(
                source_platform=existing["source_platform"],
                source_id=existing["source_id"],
                artist=new_artist,
                title=new_title,
                album=new_album,
                file_path=str(new_path),
            )

            updates.update(
                {
                    "status": "completed",
                    "detected_artist": new_artist,
                    "detected_title": new_title,
                    "detected_album": new_album,
                    "file_path": str(new_path),
                    "confidence": 1.0,
                    "error_message": None,
                }
            )
            updated = await db.update_job(job_id, **updates)
            await scanner.trigger_scan()
            assert updated is not None
            return JobRecord(**updated)

        if payload.requeue and current_status in {"pending", "editing", "failed", "needs_review"}:
            updates["status"] = "pending"
            updates["available_at"] = utc_now_iso(offset_seconds=0.0)
            updates["error_message"] = None

        updated = await db.update_job(job_id, **updates)
        assert updated is not None
        return JobRecord(**updated)

    @app.delete(
        "/api/jobs/{job_id}",
        status_code=status.HTTP_204_NO_CONTENT,
        dependencies=[Depends(verify_api_key)],
    )
    async def delete_job(job_id: int) -> None:
        """Ακυρώνει/διαγράφει ένα job που βρίσκεται σε pending, editing ή failed."""
        deleted = await db.delete_job(job_id)
        if not deleted:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Το job δεν μπορεί να διαγραφεί (δεν υπάρχει ή εκτελείται/ολοκληρώθηκε ήδη).",
            )

    return app


app = create_app()
