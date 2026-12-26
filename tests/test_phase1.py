"""Δοκιμές επαλήθευσης Φάσης 1: Resolvers, Tiered Metadata, Mutagen M4A Tagging, SQLite & API."""

from io import BytesIO
from pathlib import Path
import struct
import pytest
from fastapi.testclient import TestClient
from mutagen.mp4 import MP4
from PIL import Image

from backend.config import settings
from backend.database import Database
from backend.main import create_app
from backend.models import ParsedMetadata
from backend.resolvers.spotify import SpotifyResolver
from backend.resolvers.youtube import YouTubeResolver, extract_youtube_ids, is_auto_mix_list
from backend.services.downloader import DownloadResult
from backend.services.metadata import build_tiered_metadata, parse_title_and_channel
from backend.services.tagger import write_m4a_tags
from backend.worker import IngestionWorker


def create_minimal_valid_m4a(path: Path) -> None:
    """Δημιουργεί ένα ελάχιστο έγκυρο MP4/M4A container για έλεγχο εγγραφής atoms με το mutagen."""
    def box(box_type: bytes, payload: bytes) -> bytes:
        return struct.pack(">I4s", 8 + len(payload), box_type) + payload

    def full_box(box_type: bytes, version: int, flags: int, payload: bytes) -> bytes:
        vf = (version << 24) | (flags & 0xFFFFFF)
        return box(box_type, struct.pack(">I", vf) + payload)

    ftyp = box(b"ftyp", b"M4A \x00\x00\x02\x00M4A mp42isom")
    mvhd = full_box(
        b"mvhd",
        0,
        0,
        struct.pack(">IIIIIIH10s9I6I", 0, 0, 1000, 1000, 0x00010000, 0x0100 << 16, 0, b"\x00" * 10,
                    0x00010000, 0, 0, 0, 0x00010000, 0, 0, 0, 0x40000000,
                    0, 0, 0, 0, 0, 1),
    )
    udta = box(b"udta", b"")
    moov = box(b"moov", mvhd + udta)
    mdat = box(b"mdat", b"\x00" * 16)
    path.write_bytes(ftyp + moov + mdat)


def test_youtube_url_extraction_and_radio_mix_protection() -> None:
    """Επαληθεύει ότι τα Radio Mixes (&list=RD...) δεν εκλαμβάνονται ως playlists."""
    resolver = YouTubeResolver()
    assert resolver.can_handle("https://www.youtube.com/watch?v=dQw4w9WgXcQ")
    assert resolver.can_handle("https://music.youtube.com/watch?v=dQw4w9WgXcQ&list=RDAMVMdQw4w9WgXcQ")
    assert resolver.can_handle("https://youtu.be/dQw4w9WgXcQ")
    assert not resolver.can_handle("https://open.spotify.com/track/123")

    vid, pid, is_pl = extract_youtube_ids("https://www.youtube.com/watch?v=dQw4w9WgXcQ&list=RDdQw4w9WgXcQ")
    assert vid == "dQw4w9WgXcQ"
    assert pid == "RDdQw4w9WgXcQ"
    assert is_pl is False
    assert is_auto_mix_list(pid) is True

    spotify = SpotifyResolver()
    assert spotify.can_handle("https://open.spotify.com/track/4cOdK2wGLETKBW3PvgPWqT")


def test_tiered_metadata_cleaning_english_and_greek() -> None:
    """Επαληθεύει τον καθαρισμό θορύβου, διατήρηση Remix/Live και εξαγωγή Album Artist."""
    m1 = parse_title_and_channel(
        "Daft Punk - Get Lucky (Official Audio) ft. Pharrell Williams",
        "DaftPunkVEVO",
    )
    assert m1.artist == "Daft Punk feat. Pharrell Williams"
    assert m1.album_artist == "Daft Punk"
    assert m1.title == "Get Lucky"

    m2 = parse_title_and_channel(
        "Παύλος Παυλίδης - Η Μαίρη (Επίσημο Βίντεο Κλιπ) [4K]",
        "Pavlos Pavlidis Official",
    )
    assert m2.artist == "Παύλος Παυλίδης"
    assert m2.title == "Η Μαίρη"

    # Διατήρηση του (Remix) ενώ αφαιρείται το [Official Video]
    m3 = parse_title_and_channel(
        "Moderat - Bad Kingdom (DJ Koze Remix) [Official Video]",
        "Monkeytown Records",
    )
    assert m3.artist == "Moderat"
    assert m3.title == "Bad Kingdom (DJ Koze Remix)"

    # Μοτίβο δισκογραφικής Artist "Track" - (Album) & παύλα εντός παρένθεσης (Radio Edit - feat. ...)
    m4 = parse_title_and_channel('Moderat "Eating Hooks" - (III)', "Monkeytown Records")
    assert m4.artist == "Moderat"
    assert m4.title == "Eating Hooks"
    assert m4.album == "III"

    m5 = parse_title_and_channel(
        "Get Lucky (Radio Edit - feat. Pharrell Williams and Nile Rodgers)",
        "Daft Punk - Topic",
    )
    assert m5.album_artist == "Daft Punk"
    assert m5.title == "Get Lucky (Radio Edit)"

    # Priority 2 (yt-dlp structured) & Priority 1 (User override)
    info = {
        "title": "Some Messy Title",
        "track": "Veridis Quo",
        "artist": "Daft Punk",
        "album": "Discovery",
        "release_year": 2001,
    }
    structured = build_tiered_metadata(info)
    assert structured.artist == "Daft Punk"
    assert structured.title == "Veridis Quo"
    assert structured.album == "Discovery"
    assert structured.year == "2001"
    assert structured.confidence == 0.95

    overridden = build_tiered_metadata(info, override_title="Veridis Quo (Edit)")
    assert overridden.title == "Veridis Quo (Edit)"
    assert overridden.confidence == 1.0


def test_mutagen_m4a_tagging_and_cover_art(tmp_path: Path) -> None:
    """Επαληθεύει ότι το mutagen γράφει σωστά ©nam, ©ART, aART, ©alb, ©day και covr."""
    m4a_file = tmp_path / "sample.m4a"
    create_minimal_valid_m4a(m4a_file)

    img = Image.new("RGB", (200, 200), color=(40, 120, 200))
    buf = BytesIO()
    img.save(buf, format="JPEG")

    meta = ParsedMetadata(
        artist="Daft Punk feat. Pharrell",
        album_artist="Daft Punk",
        title="Get Lucky",
        album="Random Access Memories",
        year="2013",
        cover_bytes=buf.getvalue(),
    )
    write_m4a_tags(m4a_file, meta)

    read_back = MP4(str(m4a_file))
    assert read_back.tags is not None
    assert read_back.tags["\xa9nam"] == ["Get Lucky"]
    assert read_back.tags["\xa9ART"] == ["Daft Punk feat. Pharrell"]
    assert read_back.tags["aART"] == ["Daft Punk"]
    assert read_back.tags["\xa9alb"] == ["Random Access Memories"]
    assert read_back.tags["\xa9day"] == ["2013"]
    assert len(read_back.tags["covr"]) == 1


@pytest.mark.asyncio
async def test_api_ingest_dedup_hold_worker_and_retag(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Ελέγχει ολόκληρη τη ροή API -> SQLite -> Grace/Hold -> Worker -> Re-tag (PATCH)."""
    monkeypatch.setattr(settings, "api_key", "secret-test-key")
    monkeypatch.setattr(settings, "music_dir", tmp_path / "music")
    monkeypatch.setattr(settings, "data_dir", tmp_path / "data")
    monkeypatch.setattr(settings, "temp_dir", tmp_path / "data" / "tmp")
    monkeypatch.setattr(settings, "ingest_grace_seconds", 0.0)
    settings.ensure_directories()

    db = Database(settings.db_path)
    await db.init_db()

    # Αποφυγή εξωτερικού δικτύου στο oEmbed κατά το test
    async def fake_oembed(self: YouTubeResolver, canonical_url: str) -> tuple[str, str]:
        return ("Test Artist", "Test Song")

    monkeypatch.setattr(YouTubeResolver, "_fetch_quick_oembed_preview", fake_oembed)

    app = create_app(custom_db=db, start_background_worker=False)
    headers = {"X-API-Key": "secret-test-key"}

    with TestClient(app) as client:
        # 1. Έλεγχος 401 χωρίς API Key
        r_unauth = client.get("/api/health")
        assert r_unauth.status_code == 401

        # 2. Έλεγχος /api/health
        r_health = client.get("/api/health", headers=headers)
        assert r_health.status_code == 200
        assert r_health.json()["status"] == "ok"

        # 3. POST /api/ingest
        r_ing = client.post(
            "/api/ingest",
            headers=headers,
            json={"url": "https://www.youtube.com/watch?v=dQw4w9WgXcQ&list=RDdQw4w9WgXcQ"},
        )
        assert r_ing.status_code == 201
        body = r_ing.json()
        assert body["queued_count"] == 1
        assert body["skipped_duplicates"] == 0
        job_id = body["jobs"][0]["id"]

        # 4. Δεύτερο ingest ίδιου video -> skipped_duplicates == 1
        r_dup = client.post(
            "/api/ingest",
            headers=headers,
            json={"url": "https://youtu.be/dQw4w9WgXcQ"},
        )
        assert r_dup.status_code == 201
        assert r_dup.json()["queued_count"] == 0
        assert r_dup.json()["skipped_duplicates"] == 1

        # 5. Προσομοίωση "Edit" hold από το Toast -> ο worker δεν πρέπει να το πάρει!
        r_hold = client.patch(f"/api/jobs/{job_id}", headers=headers, json={"hold": True})
        assert r_hold.status_code == 200
        assert r_hold.json()["status"] == "editing"
        assert await db.claim_next_pending_job() is None

        # 6. Αποθήκευση αλλαγών από το Toast -> ξαναγίνεται pending
        r_save = client.patch(
            f"/api/jobs/{job_id}",
            headers=headers,
            json={"artist": "Rick Astley", "title": "Never Gonna Give You Up"},
        )
        assert r_save.status_code == 200
        assert r_save.json()["status"] == "pending"

        # 7. Εκτέλεση του worker με mock downloader που παράγει έγκυρο .m4a
        class DummyDownloader:
            async def download(self, url: str, jid: int) -> DownloadResult:
                jdir = settings.temp_dir / f"job_{jid}"
                jdir.mkdir(parents=True, exist_ok=True)
                audio = jdir / "track.m4a"
                create_minimal_valid_m4a(audio)
                return DownloadResult(
                    audio_path=audio,
                    info={"title": "Rick Astley - Never Gonna Give You Up (Official Video)"},
                    cropped_cover_bytes=None,
                )

            @staticmethod
            def apply_replaygain(audio_path: Path) -> None:
                pass

            @staticmethod
            def cleanup_temp_job(jid: int) -> None:
                pass

        worker = IngestionWorker(db=db, downloader=DummyDownloader())  # type: ignore[arg-type]
        claimed = await db.claim_next_pending_job()
        assert claimed is not None
        await worker.process_single_job(claimed)

        expected_file = settings.music_dir / "Rick Astley" / "Singles" / "Never Gonna Give You Up.m4a"
        assert expected_file.exists()

        # 8. PATCH σε ολοκληρωμένο αρχείο -> άμεσο re-tag & μετακίνηση σε νέο φάκελο άλμπουμ!
        r_retag = client.patch(
            f"/api/jobs/{job_id}",
            headers=headers,
            json={"album": "Whenever You Need Somebody"},
        )
        assert r_retag.status_code == 200
        relocated = (
            settings.music_dir
            / "Rick Astley"
            / "Whenever You Need Somebody"
            / "Never Gonna Give You Up.m4a"
        )
        assert relocated.exists()
        assert not expected_file.exists()
        mp4 = MP4(str(relocated))
        assert mp4.tags["\xa9alb"] == ["Whenever You Need Somebody"]
