"""Δοκιμές επαλήθευσης Φάσης 4: Web Dashboard (/), /api/playlists και /api/navidrome/scan."""

from pathlib import Path
import pytest
from fastapi.testclient import TestClient

from backend.config import settings
from backend.database import Database
from backend.main import create_app


@pytest.mark.asyncio
async def test_dashboard_playlists_and_manual_scan_endpoints(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Επαληθεύει ότι το Dashboard σερβίρεται στο '/' και τα βοηθητικά endpoints λειτουργούν."""
    monkeypatch.setattr(settings, "api_key", "siphon-key")
    monkeypatch.setattr(settings, "music_dir", tmp_path / "music")
    monkeypatch.setattr(settings, "data_dir", tmp_path / "data")
    monkeypatch.setattr(settings, "temp_dir", tmp_path / "data" / "tmp")
    monkeypatch.setattr(settings, "navidrome_user", "")
    settings.ensure_directories()

    db = Database(settings.db_path)
    await db.init_db()
    app = create_app(custom_db=db, start_background_worker=False)
    headers = {"X-API-Key": "siphon-key"}

    with TestClient(app) as client:
        # 1. Το '/' επιστρέφει το HTML Dashboard του Siphon χωρίς να απαιτεί header στο ίδιο το HTML
        r_ui = client.get("/")
        assert r_ui.status_code == 200
        assert "Siphon" in r_ui.text
        assert "Self-Hosted Music Ingestor" in r_ui.text

        # 2. Κατά την εκκίνηση δημιουργήθηκε αυτόματα η έξυπνη λίστα .nsp
        nsp_file = settings.music_dir / "playlists" / "Recently Ingested.nsp"
        assert nsp_file.exists()

        # 3. Έλεγχος /api/playlists & /api/navidrome/scan
        r_pl = client.get("/api/playlists", headers=headers)
        assert r_pl.status_code == 200
        assert r_pl.json() == {"playlists": []}

        r_scan = client.post("/api/navidrome/scan", headers=headers)
        assert r_scan.status_code == 200
        assert r_scan.json() == {"triggered": False}
