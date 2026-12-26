"""Επικοινωνία με το Subsonic API του Navidrome (/rest/startScan) με έξυπνο debouncing."""

import hashlib
import logging
import secrets
import httpx

from backend.config import settings
from backend.database import Database

logger = logging.getLogger(__name__)


def build_subsonic_auth_params(username: str, password: str) -> dict[str, str]:
    """Δημιουργεί τις παραμέτρους αυθεντικοποίησης Subsonic (u, t=md5(password+salt), s, v, c, f)."""
    salt = secrets.token_hex(6)
    token = hashlib.md5(f"{password}{salt}".encode("utf-8")).hexdigest()
    return {
        "u": username,
        "t": token,
        "s": salt,
        "v": "1.16.1",
        "c": "siphon",
        "f": "json",
    }


class NavidromeScanner:
    """Διαχειρίζεται τις κλήσεις startScan στο Navidrome χωρίς να το κατακλύζει σε μεγάλες λίστες."""

    def __init__(self, db: Database) -> None:
        self.db = db
        self._unscanned_count: int = 0

    @property
    def is_configured(self) -> bool:
        """Ελέγχει αν έχουν οριστεί URL και διαπιστευτήρια Navidrome."""
        return bool(
            settings.navidrome_url.strip()
            and settings.navidrome_user.strip()
            and settings.navidrome_password.strip()
        )

    async def notify_track_ingested(self) -> bool:
        """Καλείται μετά από κάθε νέο κομμάτι. Κάνει scan αν άδειασε η ουρά ή συμπληρώθηκε batch."""
        self._unscanned_count += 1
        has_more_jobs = await self.db.has_ready_or_pending_jobs()
        batch_size = max(1, settings.navidrome_scan_batch_size)

        if not has_more_jobs or self._unscanned_count >= batch_size:
            return await self.trigger_scan()
        return False

    async def trigger_scan(self) -> bool:
        """Εκτελεί άμεσα GET {NAVIDROME_URL}/rest/startScan μέσω Subsonic token auth."""
        self._unscanned_count = 0
        if not self.is_configured:
            logger.info(
                "Δεν έχουν οριστεί NAVIDROME_USER/NAVIDROME_PASSWORD — παράλειψη Subsonic startScan."
            )
            return False

        base_url = settings.navidrome_url.rstrip("/")
        endpoint = f"{base_url}/rest/startScan"
        params = build_subsonic_auth_params(
            settings.navidrome_user.strip(),
            settings.navidrome_password,
        )

        try:
            async with httpx.AsyncClient(timeout=8.0) as client:
                resp = await client.get(endpoint, params=params)
                if resp.status_code != 200:
                    logger.warning("Το Navidrome startScan επέστρεψε HTTP %d", resp.status_code)
                    return False
                payload = resp.json()
                sub_resp = payload.get("subsonic-response") or {}
                if sub_resp.get("status") == "ok":
                    logger.info("Ενεργοποιήθηκε επιτυχώς το Navidrome library scan.")
                    return True
                err = (sub_resp.get("error") or {}).get("message", "Άγνωστο σφάλμα Subsonic")
                logger.warning("Σφάλμα Subsonic κατά το startScan: %s", err)
                return False
        except Exception as exc:
            logger.warning("Αδυναμία επικοινωνίας με το Navidrome (%s): %s", endpoint, exc)
            return False
