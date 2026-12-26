"""Υλοποίηση του YouTubeResolver για YouTube & YouTube Music (single tracks & playlists)."""

import asyncio
import logging
import re
from typing import Any, Optional
from urllib.parse import parse_qs, urlparse
import httpx
import yt_dlp

from backend.config import settings
from backend.models import TrackJob
from backend.resolvers.base import BaseResolver
from backend.services.metadata import parse_title_and_channel

logger = logging.getLogger(__name__)

# Έγκυρα domains του YouTube & YouTube Music
YOUTUBE_HOSTS = {
    "youtube.com",
    "www.youtube.com",
    "m.youtube.com",
    "music.youtube.com",
    "youtu.be",
    "www.youtu.be",
}

# Προθέματα αυτόματων Radio/Mix λιστών του YouTube που ΔΕΝ πρέπει να γίνονται μαζικό import
AUTO_MIX_PREFIXES = ("RD", "UL", "PU", "LL", "WL")

VIDEO_ID_RE = re.compile(r"^[A-Za-z0-9_-]{11}$")


def is_auto_mix_list(list_id: str) -> bool:
    """Ελέγχει αν το list ID αφορά δυναμικό YouTube Radio/Mix αντί για κανονική playlist."""
    return any(list_id.startswith(prefix) for prefix in AUTO_MIX_PREFIXES)


def extract_youtube_ids(url: str) -> tuple[Optional[str], Optional[str], bool]:
    """Εξάγει (video_id, playlist_id, is_dedicated_playlist_page) από ένα YouTube URL."""
    parsed = urlparse(url.strip())
    host = (parsed.hostname or "").lower()
    path = parsed.path.rstrip("/")
    query = parse_qs(parsed.query)

    video_id: Optional[str] = None
    playlist_id: Optional[str] = query.get("list", [None])[0]

    if host in {"youtu.be", "www.youtu.be"}:
        candidate = path.lstrip("/").split("/")[0]
        if VIDEO_ID_RE.match(candidate):
            video_id = candidate
    elif path == "/watch":
        candidate = query.get("v", [None])[0]
        if candidate and VIDEO_ID_RE.match(candidate):
            video_id = candidate
    elif path.startswith("/shorts/") or path.startswith("/embed/"):
        parts = path.strip("/").split("/")
        if len(parts) >= 2 and VIDEO_ID_RE.match(parts[1]):
            video_id = parts[1]

    is_playlist_page = path == "/playlist" and bool(playlist_id)
    return video_id, playlist_id, is_playlist_page


class YouTubeResolver(BaseResolver):
    """Resolver για YouTube και YouTube Music με προστασία από Radio Mixes."""

    platform_name = "youtube"

    def can_handle(self, url: str) -> bool:
        """Επιστρέφει True αν το URL ανήκει σε YouTube ή YouTube Music."""
        try:
            parsed = urlparse(url.strip())
            host = (parsed.hostname or "").lower()
            return host in YOUTUBE_HOSTS and parsed.scheme in {"http", "https"}
        except Exception:
            return False

    async def resolve(self, url: str, allow_playlist: bool = False) -> list[TrackJob]:
        """Επιλύει single video (αστραπιαία) ή playlist (μέσω yt-dlp extract_flat)."""
        video_id, playlist_id, is_playlist_page = extract_youtube_ids(url)

        # Περίπτωση 1: Σελίδα playlist (/playlist?list=...) ή ρητή επιλογή επέκτασης κανονικής λίστας
        should_expand_playlist = is_playlist_page or (
            allow_playlist and bool(playlist_id) and not is_auto_mix_list(playlist_id or "")
        )

        if should_expand_playlist and playlist_id:
            if is_auto_mix_list(playlist_id) and not is_playlist_page:
                logger.info("Αγνοείται αυτόματο YouTube Mix (%s), επιλύεται μόνο το βίντεο.", playlist_id)
            else:
                return await self._resolve_playlist(playlist_id)

        # Περίπτωση 2: Μεμονωμένο κομμάτι (/watch?v=... ακόμα κι αν έχει &list=RD...)
        if video_id:
            canonical_url = f"https://www.youtube.com/watch?v={video_id}"
            artist, title = await self._fetch_quick_oembed_preview(canonical_url)
            return [
                TrackJob(
                    source_platform=self.platform_name,
                    source_id=video_id,
                    source_url=canonical_url,
                    detected_artist=artist,
                    detected_title=title,
                )
            ]

        raise ValueError("Δεν βρέθηκε έγκυρο YouTube video ID ή playlist ID στο URL.")

    async def _fetch_quick_oembed_preview(
        self, canonical_url: str
    ) -> tuple[Optional[str], Optional[str]]:
        """Ανακτά γρήγορη προεπισκόπηση τίτλου/καναλιού (~100ms) μέσω YouTube oEmbed για το 1-Click Toast."""
        oembed_url = "https://www.youtube.com/oembed"
        try:
            async with httpx.AsyncClient(timeout=2.0) as client:
                resp = await client.get(
                    oembed_url, params={"url": canonical_url, "format": "json"}
                )
                if resp.status_code == 200:
                    data = resp.json()
                    raw_title = data.get("title") or ""
                    author = data.get("author_name") or ""
                    parsed = parse_title_and_channel(raw_title, author)
                    return parsed.artist, parsed.title
        except Exception as exc:
            logger.debug("Αποτυχία γρήγορου oEmbed preview (%s), θα αναλυθεί από τον worker.", exc)
        return None, None

    async def _resolve_playlist(self, playlist_id: str) -> list[TrackJob]:
        """Αναπτύσσει μια λίστα YouTube σε επιμέρους TrackJobs με extract_flat για μέγιστη ταχύτητα."""
        playlist_url = f"https://www.youtube.com/playlist?list={playlist_id}"

        def _extract() -> dict[str, Any]:
            ydl_opts: dict[str, Any] = {
                "extract_flat": "in_playlist",
                "quiet": True,
                "no_warnings": True,
                "ignoreerrors": True,
            }
            if settings.cookies_file.exists():
                ydl_opts["cookiefile"] = str(settings.cookies_file)
            with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                info = ydl.extract_info(playlist_url, download=False)
                return info or {}

        info = await asyncio.to_thread(_extract)
        entries = info.get("entries") or []
        playlist_title = (info.get("title") or "").strip() or None

        jobs: list[TrackJob] = []
        seen_ids: set[str] = set()

        for entry in entries:
            if not entry:
                continue
            vid = entry.get("id")
            raw_title = (entry.get("title") or "").strip()
            # Παράβλεψη διαγραμμένων ή ιδιωτικών βίντεο της λίστας
            if not vid or not VIDEO_ID_RE.match(str(vid)):
                continue
            if raw_title in {"[Deleted video]", "[Private video]"}:
                continue
            if vid in seen_ids:
                continue
            seen_ids.add(vid)

            channel = entry.get("channel") or entry.get("uploader") or ""
            parsed = parse_title_and_channel(raw_title, channel) if raw_title else None

            jobs.append(
                TrackJob(
                    source_platform=self.platform_name,
                    source_id=vid,
                    source_url=f"https://www.youtube.com/watch?v={vid}",
                    detected_artist=parsed.artist if parsed else None,
                    detected_title=parsed.title if parsed else None,
                    playlist_name=playlist_title,
                )
            )

        if not jobs:
            raise ValueError("Η λίστα YouTube είναι κενή, ιδιωτική ή μη προσβάσιμη.")
        return jobs
