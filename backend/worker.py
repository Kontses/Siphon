"""Background Worker: Επεξεργάζεται σειριακά την ουρά SQLite με jitter και πλήρες audio pipeline."""

import asyncio
import logging
import random
from typing import Any, Callable, Coroutine, Optional

from backend.config import settings
from backend.database import Database
from backend.models import ParsedMetadata
from backend.services.downloader import AudioDownloader
from backend.services.metadata import build_tiered_metadata
from backend.services.organizer import place_track_file
from backend.services.tagger import write_m4a_tags

logger = logging.getLogger(__name__)

# Τύπος προαιρετικών hooks για εμπλουτισμό, λίστες και Navidrome scan (επεκτείνονται στη Φάση 2)
EnrichHook = Callable[[ParsedMetadata], Coroutine[Any, Any, ParsedMetadata]]
PostProcessHook = Callable[[dict[str, Any], ParsedMetadata, str], Coroutine[Any, Any, None]]


class IngestionWorker:
    """Μοναδικός background worker που καταναλώνει pending jobs με προστασία rate-limit."""

    def __init__(
        self,
        db: Database,
        downloader: Optional[AudioDownloader] = None,
        enrich_hook: Optional[EnrichHook] = None,
        post_process_hook: Optional[PostProcessHook] = None,
    ) -> None:
        self.db = db
        self.downloader = downloader or AudioDownloader()
        self.enrich_hook = enrich_hook
        self.post_process_hook = post_process_hook
        self._task: Optional[asyncio.Task[None]] = None
        self._stop_event = asyncio.Event()

    @property
    def is_running(self) -> bool:
        """Επιστρέφει True αν ο βρόχος του worker εκτελείται ενεργά."""
        return self._task is not None and not self._task.done()

    def start(self) -> None:
        """Εκκινεί τον ασύγχρονο βρόχο του worker."""
        if self.is_running:
            return
        self._stop_event.clear()
        self._task = asyncio.create_task(self._run_loop(), name="yt-ingestion-worker")
        logger.info("Ο IngestionWorker ξεκίνησε.")

    async def stop(self) -> None:
        """Τερματίζει ομαλά τον worker."""
        self._stop_event.set()
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
            self._task = None
        logger.info("Ο IngestionWorker τερματίστηκε.")

    async def _run_loop(self) -> None:
        processed_prior_job = False
        while not self._stop_event.is_set():
            try:
                job = await self.db.claim_next_pending_job()
                if not job:
                    processed_prior_job = False
                    await asyncio.sleep(settings.worker_poll_interval)
                    continue

                # Εφαρμογή τυχαίου jitter (π.χ. 5-15s) μεταξύ διαδοχικών λήψεων για αποφυγή IP ban
                if processed_prior_job and settings.download_jitter_max > 0:
                    delay = random.uniform(
                        settings.download_jitter_min,
                        max(settings.download_jitter_min, settings.download_jitter_max),
                    )
                    logger.info("Αναμονή jitter %.1fs πριν το job #%s...", delay, job["id"])
                    await asyncio.sleep(delay)

                await self.process_single_job(job)
                processed_prior_job = True
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.exception("Απρόσμενο σφάλμα στον κεντρικό βρόχο του worker: %s", exc)
                await asyncio.sleep(2.0)

    async def process_single_job(self, job: dict[str, Any]) -> None:
        """Εκτελεί όλα τα στάδια επεξεργασίας για ένα μεμονωμένο job."""
        job_id = int(job["id"])
        url = str(job["source_url"])
        source_platform = str(job["source_platform"])
        source_id = str(job["source_id"])

        logger.info("Έναρξη επεξεργασίας job #%d (%s)", job_id, url)
        try:
            # 1 & 2. Λήψη ήχου .m4a (AAC) + SponsorBlock trimming + 1:1 thumbnail crop
            dl_result = await self.downloader.download(url, job_id)

            # 3. Tiered Metadata Parsing (Override -> yt-dlp structured -> Regex cleaning)
            parsed = build_tiered_metadata(
                dl_result.info,
                override_artist=job.get("override_artist"),
                override_title=job.get("override_title"),
                override_album=job.get("override_album"),
            )
            parsed.cover_bytes = dl_result.cropped_cover_bytes

            # Priority 4: Προαιρετικός εμπλουτισμός (π.χ. MusicBrainz στη Φάση 2)
            if self.enrich_hook is not None:
                parsed = await self.enrich_hook(parsed)

            # Δευτερεύων έλεγχος διπλοτύπου με βάση κανονικοποιημένο (artist, title)
            existing_by_meta = await self.db.find_track_by_metadata(parsed.artist, parsed.title)
            if existing_by_meta and existing_by_meta.get("source_id") != source_id:
                existing_file = existing_by_meta.get("file_path", "")
                logger.info(
                    "Το κομμάτι '%s - %s' υπάρχει ήδη (%s). Σύνδεση χωρίς διπλή αποθήκευση.",
                    parsed.artist,
                    parsed.title,
                    existing_file,
                )
                await self.db.update_job(
                    job_id,
                    status="completed",
                    detected_artist=parsed.artist,
                    detected_title=parsed.title,
                    detected_album=parsed.album,
                    file_path=existing_file,
                    confidence=parsed.confidence,
                    error_message=None,
                )
                if self.post_process_hook is not None and existing_file:
                    await self.post_process_hook(job, parsed, existing_file)
                return

            # 4. Tagging με mutagen + εφαρμογή ReplayGain (rsgain)
            await asyncio.to_thread(write_m4a_tags, dl_result.audio_path, parsed)
            await asyncio.to_thread(self.downloader.apply_replaygain, dl_result.audio_path)

            # 5. Μετακίνηση στον φάκελο του Navidrome: /music/{Artist}/{Album}/{Title}.m4a
            final_path = await asyncio.to_thread(
                place_track_file,
                dl_result.audio_path,
                settings.music_dir,
                artist=parsed.album_artist,
                album=parsed.album,
                title=parsed.title,
                source_id=source_id,
            )

            # Καταχώρηση στον πίνακα tracks για μελλοντικό deduplication
            await self.db.upsert_track(
                source_platform=source_platform,
                source_id=source_id,
                artist=parsed.artist,
                title=parsed.title,
                album=parsed.album,
                file_path=str(final_path),
            )

            # Αν η εμπιστοσύνη είναι χαμηλή, το αποθηκεύουμε κανονικά αλλά το μαρκάρουμε needs_review
            final_status = (
                "needs_review"
                if parsed.confidence < settings.review_confidence_threshold
                else "completed"
            )

            await self.db.update_job(
                job_id,
                status=final_status,
                detected_artist=parsed.artist,
                detected_title=parsed.title,
                detected_album=parsed.album,
                file_path=str(final_path),
                confidence=parsed.confidence,
                error_message=None,
            )

            # 5β & 6. Ενημέρωση λίστας .m3u & Debounced Navidrome startScan (Φάση 2 hook)
            if self.post_process_hook is not None:
                await self.post_process_hook(job, parsed, str(final_path))

            logger.info(
                "Ολοκληρώθηκε το job #%d -> %s [%s]",
                job_id,
                final_path,
                final_status,
            )
        except Exception as exc:
            logger.exception("Αποτυχία στο job #%d: %s", job_id, exc)
            await self.db.update_job(
                job_id,
                status="failed",
                error_message=str(exc)[:500],
            )
        finally:
            self.downloader.cleanup_temp_job(job_id)
