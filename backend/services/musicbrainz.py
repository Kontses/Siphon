"""Εμπλουτισμός metadata μέσω MusicBrainz API και λήψη εξωφύλλου από το Cover Art Archive."""

import asyncio
from difflib import SequenceMatcher
import logging
import time
from typing import Any, Optional
import httpx

from backend.config import settings
from backend.database import normalize_key
from backend.models import ParsedMetadata

logger = logging.getLogger(__name__)

MUSICBRAINZ_API = "https://musicbrainz.org/ws/2/recording/"
COVER_ART_API = "https://coverartarchive.org/release"
USER_AGENT = "Siphon/1.0 (https://github.com/Kontses/Siphon)"


def _similarity(a: str, b: str) -> float:
    """Υπολογίζει ομοιότητα [0.0, 1.0] μεταξύ δύο κανονικοποιημένων συμβολοσειρών."""
    na, nb = normalize_key(a), normalize_key(b)
    if not na or not nb:
        return 0.0
    if na == nb:
        return 1.0
    return SequenceMatcher(None, na, nb).ratio()


class MusicBrainzEnricher:
    """Αναζητά επίσημο Άλμπουμ, Έτος Κυκλοφορίας και Εξώφυλλο με σεβασμό στο 1 req/sec rate limit."""

    def __init__(self) -> None:
        self._lock = asyncio.Lock()
        self._last_request_ts: float = 0.0

    async def _throttle(self) -> None:
        """Εξασφαλίζει τουλάχιστον 1.1 δευτερόλεπτα απόσταση μεταξύ διαδοχικών κλήσεων στο MusicBrainz."""
        async with self._lock:
            elapsed = time.monotonic() - self._last_request_ts
            if elapsed < 1.1:
                await asyncio.sleep(1.1 - elapsed)
            self._last_request_ts = time.monotonic()

    async def enrich(self, meta: ParsedMetadata) -> ParsedMetadata:
        """Εμπλουτίζει best-effort το ParsedMetadata. Σε αποτυχία επιστρέφει ανέπαφο το αρχικό αντικείμενο."""
        if not settings.enable_musicbrainz:
            return meta
        if not meta.artist or not meta.title:
            return meta

        query = f'recording:"{meta.title}" AND artist:"{meta.album_artist}"'
        headers = {"User-Agent": USER_AGENT, "Accept": "application/json"}

        try:
            await self._throttle()
            async with httpx.AsyncClient(timeout=8.0, follow_redirects=True, headers=headers) as client:
                resp = await client.get(
                    MUSICBRAINZ_API,
                    params={"query": query, "fmt": "json", "limit": "5"},
                )
                if resp.status_code != 200:
                    logger.debug("Το MusicBrainz επέστρεψε HTTP %d", resp.status_code)
                    return meta

                recordings = resp.json().get("recordings") or []
                best_match = self._pick_best_recording(recordings, meta)
                if not best_match:
                    return meta

                album_title, release_year, release_id, match_confidence = best_match

                # Αν το άλμπουμ ήταν το προεπιλεγμένο "Singles", το αναβαθμίζουμε στο επίσημο άλμπουμ
                if meta.album == "Singles" and album_title:
                    meta.album = album_title
                if not meta.year and release_year:
                    meta.year = release_year

                meta.confidence = max(meta.confidence, match_confidence)

                # Προσπάθεια ανάκτησης επίσημου τετράγωνου εξωφύλλου από το Cover Art Archive
                if release_id:
                    cover_data = await self._fetch_cover_art(client, release_id)
                    if cover_data:
                        meta.cover_bytes, meta.cover_mime = cover_data
        except Exception as exc:
            logger.debug("Παράλειψη MusicBrainz εμπλουτισμού λόγω σφάλματος δικτύου: %s", exc)

        return meta

    def _pick_best_recording(
        self, recordings: list[dict[str, Any]], meta: ParsedMetadata
    ) -> Optional[tuple[Optional[str], Optional[str], Optional[str], float]]:
        """Επιλέγει την καταλληλότερη ηχογράφηση & επίσημη κυκλοφορία αν η ομοιότητα είναι επαρκής."""
        for rec in recordings:
            mb_score = int(rec.get("score") or 0)
            if mb_score < 85:
                continue

            rec_title = str(rec.get("title") or "")
            title_sim = _similarity(rec_title, meta.title)
            if title_sim < 0.78:
                continue

            artist_credits = rec.get("artist-credit") or []
            credited_names = [
                str(c.get("name") or (c.get("artist") or {}).get("name") or "")
                for c in artist_credits
                if isinstance(c, dict)
            ]
            artist_sim = max(
                (_similarity(name, meta.album_artist) for name in credited_names),
                default=0.0,
            )
            if artist_sim < 0.75:
                continue

            releases = rec.get("releases") or []
            chosen_release = self._select_preferred_release(releases)
            album_title: Optional[str] = None
            release_id: Optional[str] = None
            release_year: Optional[str] = None

            first_date = str(rec.get("first-release-date") or "")
            if len(first_date) >= 4:
                release_year = first_date[:4]

            if chosen_release:
                album_title = str(chosen_release.get("title") or "").strip() or None
                release_id = str(chosen_release.get("id") or "").strip() or None
                rel_date = str(chosen_release.get("date") or "")
                if not release_year and len(rel_date) >= 4:
                    release_year = rel_date[:4]

            computed_conf = min(0.95, round((title_sim * 0.5 + artist_sim * 0.5), 2))
            return album_title, release_year, release_id, max(0.85, computed_conf)

        return None

    @staticmethod
    def _select_preferred_release(releases: list[dict[str, Any]]) -> Optional[dict[str, Any]]:
        """Προτιμά Official Studio Albums έναντι Compilations ή Bootlegs."""
        if not releases:
            return None

        def release_rank(rel: dict[str, Any]) -> tuple[int, int]:
            is_official = 1 if str(rel.get("status") or "").lower() == "official" else 0
            rg = rel.get("release-group") or {}
            primary_type = str(rg.get("primary-type") or "").lower()
            secondary_types = [str(s).lower() for s in (rg.get("secondary-types") or [])]
            is_clean_album = (
                2
                if (primary_type == "album" and "compilation" not in secondary_types)
                else (1 if primary_type in {"single", "ep", "album"} else 0)
            )
            return (is_official, is_clean_album)

        sorted_rels = sorted(releases, key=release_rank, reverse=True)
        return sorted_rels[0]

    @staticmethod
    async def _fetch_cover_art(
        client: httpx.AsyncClient, release_id: str
    ) -> Optional[tuple[bytes, str]]:
        """Κατεβάζει το 500x500 εξώφυλλο της κυκλοφορίας αν υπάρχει στο Cover Art Archive."""
        url = f"{COVER_ART_API}/{release_id}/front-500"
        try:
            resp = await client.get(url, timeout=6.0)
            if resp.status_code == 200 and resp.content:
                content_type = resp.headers.get("content-type", "image/jpeg").split(";")[0].strip()
                if content_type in {"image/jpeg", "image/png"}:
                    return resp.content, content_type
        except Exception:
            pass
        return None
