"""Κεντρική διαχείριση ρυθμίσεων εφαρμογής μέσω μεταβλητών περιβάλλοντος (.env)."""

from pathlib import Path
from typing import Optional
from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Ρυθμίσεις λειτουργίας του Siphon."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # Αυθεντικοποίηση API
    api_key: str = Field(default="dev-api-key", alias="API_KEY")

    # Διαδρομές αποθήκευσης
    music_dir: Path = Field(default=Path("./data/music"), alias="MUSIC_DIR")
    data_dir: Path = Field(default=Path("./data"), alias="DATA_DIR")
    temp_dir: Path = Field(default=Path("./data/tmp"), alias="TEMP_DIR")

    # Σύνδεση με Navidrome (Subsonic API)
    navidrome_url: str = Field(default="http://navidrome:4533", alias="NAVIDROME_URL")
    navidrome_user: str = Field(default="", alias="NAVIDROME_USER")
    navidrome_password: str = Field(default="", alias="NAVIDROME_PASSWORD")
    navidrome_scan_batch_size: int = Field(default=5, alias="NAVIDROME_SCAN_BATCH_SIZE")

    # Καθυστερήσεις worker & grace period για το Optimistic 1-Click Toast
    download_jitter_min: float = Field(default=5.0, alias="DOWNLOAD_JITTER_MIN")
    download_jitter_max: float = Field(default=15.0, alias="DOWNLOAD_JITTER_MAX")
    ingest_grace_seconds: float = Field(default=6.0, alias="INGEST_GRACE_SECONDS")
    worker_poll_interval: float = Field(default=1.5, alias="WORKER_POLL_INTERVAL")

    # Ποιότητα & εμπλουτισμός metadata
    review_confidence_threshold: float = Field(default=0.60, alias="REVIEW_CONFIDENCE_THRESHOLD")
    enable_sponsorblock: bool = Field(default=True, alias="ENABLE_SPONSORBLOCK")
    enable_musicbrainz: bool = Field(default=True, alias="ENABLE_MUSICBRAINZ")

    # Ρυθμίσεις αυθεντικοποίησης & δικτύου για το yt-dlp
    cookies_file: Optional[Path] = Field(default=None, alias="COOKIES_FILE")
    cookies_from_browser: str = Field(default="", alias="COOKIES_FROM_BROWSER")
    force_ipv4: bool = Field(default=False, alias="FORCE_IPV4")

    @property
    def db_path(self) -> Path:
        """Επιστρέφει το πλήρες μονοπάτι του αρχείου SQLite του Siphon."""
        return self.data_dir / "siphon.db"

    @property
    def playlists_dir(self) -> Path:
        """Επιστρέφει τον φάκελο όπου αποθηκεύονται οι λίστες .m3u και .nsp."""
        return self.music_dir / "playlists"

    @property
    def resolved_cookies_file(self) -> Path:
        """Επιστρέφει τη διαδρομή του cookies.txt (προεπιλογή: <DATA_DIR>/cookies.txt)."""
        if self.cookies_file is not None:
            return self.cookies_file
        return self.data_dir / "cookies.txt"

    def ensure_directories(self) -> None:
        """Δημιουργεί όλους τους απαραίτητους φακέλους αν δεν υπάρχουν."""
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.temp_dir.mkdir(parents=True, exist_ok=True)
        self.music_dir.mkdir(parents=True, exist_ok=True)
        self.playlists_dir.mkdir(parents=True, exist_ok=True)


# Καθολικό στιγμιότυπο ρυθμίσεων
settings = Settings()
