"""Πακέτο Resolvers (Provider Pattern) για εξαγωγή κομματιών από εξωτερικές πλατφόρμες."""

from backend.resolvers.base import BaseResolver
from backend.resolvers.spotify import SpotifyResolver
from backend.resolvers.youtube import YouTubeResolver

# Εγγεγραμμένοι resolvers κατά σειρά προτεραιότητας
RESOLVERS: list[BaseResolver] = [
    YouTubeResolver(),
    SpotifyResolver(),
]


def get_resolver_for_url(url: str) -> BaseResolver | None:
    """Επιστρέφει τον κατάλληλο Resolver που μπορεί να διαχειριστεί το δοθέν URL."""
    for resolver in RESOLVERS:
        if resolver.can_handle(url):
            return resolver
    return None
