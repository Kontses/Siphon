"""Δοκιμές επαλήθευσης Φάσης 2: Λίστες .m3u/.nsp, MusicBrainz εμπλουτισμός & Navidrome debounced scan."""

import hashlib
import json
from pathlib import Path
import pytest

from backend.config import settings
from backend.database import Database
from backend.models import ParsedMetadata
from backend.services.musicbrainz import MusicBrainzEnricher
from backend.services.navidrome import NavidromeScanner, build_subsonic_auth_params
from backend.services.organizer import (
    append_to_m3u_playlist,
    ensure_default_smart_playlist,
    list_existing_playlists,
    relocate_existing_track,
)


def test_m3u_creation_dedup_relocation_and_smart_playlist(tmp_path: Path) -> None:
    """Επαληθεύει τα POSIX σχετικά paths στα .m3u, την αποφυγή διπλοεγγραφών και το .nsp αρχείο."""
    music_dir = tmp_path / "music"
    track1 = music_dir / "Daft Punk" / "Singles" / "Get Lucky.m4a"
    track1.parent.mkdir(parents=True, exist_ok=True)
    track1.write_bytes(b"audio")

    # 1. Έξυπνη λίστα .nsp
    nsp = ensure_default_smart_playlist(music_dir)
    assert nsp.exists()
    nsp_data = json.loads(nsp.read_text(encoding="utf-8"))
    assert nsp_data["name"] == "Siphon — Recently Added"

    # 2. Δημιουργία .m3u και αποφυγή διπλοτύπου
    m3u = append_to_m3u_playlist(music_dir, "Chill Vibes", track1)
    append_to_m3u_playlist(music_dir, "Chill Vibes", track1)

    lines = m3u.read_text(encoding="utf-8").splitlines()
    assert lines[0] == "#EXTM3U"
    assert lines[1] == "#PLAYLIST:Chill Vibes"
    track_entries = [ln for ln in lines if not ln.startswith("#")]
    assert track_entries == ["../Daft Punk/Singles/Get Lucky.m4a"]

    # 3. Μετακίνηση κομματιού σε νέο άλμπουμ -> αυτόματη ενημέρωση του .m3u!
    new_path = relocate_existing_track(
        track1,
        music_dir,
        artist="Daft Punk",
        album="Random Access Memories",
        title="Get Lucky",
    )
    updated_lines = [
        ln for ln in m3u.read_text(encoding="utf-8").splitlines() if not ln.startswith("#")
    ]
    assert updated_lines == ["../Daft Punk/Random Access Memories/Get Lucky.m4a"]
    assert new_path.exists()
    assert list_existing_playlists(music_dir) == ["Chill Vibes"]


def test_musicbrainz_recording_selection() -> None:
    """Επαληθεύει την επιλογή Official Studio Album έναντι Compilation στο MusicBrainz."""
    enricher = MusicBrainzEnricher()
    meta = ParsedMetadata(
        artist="Daft Punk feat. Pharrell Williams",
        album_artist="Daft Punk",
        title="Get Lucky",
        album="Singles",
        confidence=0.80,
    )
    sample_recordings = [
        {
            "score": 100,
            "title": "Get Lucky",
            "first-release-date": "2013-04-19",
            "artist-credit": [{"name": "Daft Punk"}, {"name": "Pharrell Williams"}],
            "releases": [
                {
                    "id": "rel-comp",
                    "title": "Summer Hits 2013",
                    "status": "Official",
                    "release-group": {
                        "primary-type": "Album",
                        "secondary-types": ["Compilation"],
                    },
                },
                {
                    "id": "rel-official",
                    "title": "Random Access Memories",
                    "status": "Official",
                    "release-group": {
                        "primary-type": "Album",
                        "secondary-types": [],
                    },
                },
            ],
        }
    ]
    picked = enricher._pick_best_recording(sample_recordings, meta)
    assert picked is not None
    album_title, year, rel_id, conf = picked
    assert album_title == "Random Access Memories"
    assert year == "2013"
    assert rel_id == "rel-official"
    assert conf >= 0.90


@pytest.mark.asyncio
async def test_subsonic_auth_and_debounced_navidrome_scan(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Επαληθεύει το Subsonic MD5 token+salt auth και το debouncing του startScan."""
    params = build_subsonic_auth_params("vasilis", "my-pass")
    expected_md5 = hashlib.md5(f"my-pass{params['s']}".encode("utf-8")).hexdigest()
    assert params["u"] == "vasilis"
    assert params["t"] == expected_md5
    assert params["c"] == "siphon"
    assert params["v"] == "1.16.1"

    monkeypatch.setattr(settings, "navidrome_url", "http://navidrome:4533")
    monkeypatch.setattr(settings, "navidrome_user", "vasilis")
    monkeypatch.setattr(settings, "navidrome_password", "my-pass")
    monkeypatch.setattr(settings, "navidrome_scan_batch_size", 3)

    db = Database(tmp_path / "siphon.db")
    await db.init_db()
    scanner = NavidromeScanner(db=db)

    scan_calls = 0

    async def fake_trigger() -> bool:
        nonlocal scan_calls
        scanner._unscanned_count = 0
        scan_calls += 1
        return True

    monkeypatch.setattr(scanner, "trigger_scan", fake_trigger)

    # Όταν υπάρχουν ακόμη εκκρεμή jobs στην ουρά, το scan κάνει debounce μέχρι το batch_size (3)
    await db.enqueue_job(
        source_platform="youtube",
        source_url="https://www.youtube.com/watch?v=aaaaaaaaaaa",
        source_id="aaaaaaaaaaa",
        grace_seconds=30.0,
    )
    assert await scanner.notify_track_ingested() is False
    assert await scanner.notify_track_ingested() is False
    assert scan_calls == 0
    # Στο 3ο κομμάτι ενεργοποιείται το batch scan!
    assert await scanner.notify_track_ingested() is True
    assert scan_calls == 1
