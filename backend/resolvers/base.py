"""Αφηρημένη κλάση BaseResolver για την αρχιτεκτονική Provider/Resolver."""

from abc import ABC, abstractmethod
from backend.models import TrackJob


class BaseResolver(ABC):
    """Διεπαφή που υλοποιεί κάθε πάροχος μουσικής (YouTube, Spotify κ.λπ.)."""

    platform_name: str = "unknown"

    @abstractmethod
    def can_handle(self, url: str) -> bool:
        """Ελέγχει αν το URL ανήκει στη συγκεκριμένη πλατφόρμα."""

    @abstractmethod
    async def resolve(self, url: str, allow_playlist: bool = False) -> list[TrackJob]:
        """Αναλύει το URL και επιστρέφει λίστα από TrackJob (1 για single track, N για playlist)."""
