"""Stub υλοποίηση του SpotifyResolver για μελλοντική επέκταση χωρίς αλλαγή του core pipeline."""

from urllib.parse import urlparse
from backend.models import TrackJob
from backend.resolvers.base import BaseResolver


class SpotifyResolver(BaseResolver):
    """Stub Resolver για Spotify URLs (προετοιμασία αρχιτεκτονικής)."""

    platform_name = "spotify"

    def can_handle(self, url: str) -> bool:
        """Αναγνωρίζει συνδέσμους open.spotify.com."""
        try:
            parsed = urlparse(url.strip())
            host = (parsed.hostname or "").lower()
            return host in {"open.spotify.com", "play.spotify.com"}
        except Exception:
            return False

    async def resolve(self, url: str, allow_playlist: bool = False) -> list[TrackJob]:
        """Δεν έχει υλοποιηθεί ακόμη — προβλέπεται για μελλοντική φάση."""
        raise NotImplementedError(
            "Ο SpotifyResolver είναι υπό κατασκευή (stub). Προς το παρόν υποστηρίζεται το YouTube & YouTube Music."
        )
