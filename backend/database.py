"""Διαχείριση βάσης δεδομένων SQLite για ιστορικό κομματιών (deduplication) και ουρά εργασιών."""

import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Optional
import aiosqlite


def utc_now_iso(offset_seconds: float = 0.0) -> str:
    """Επιστρέφει το τρέχον UTC timestamp σε ISO-8601 μορφή (με προαιρετική μετατόπιση)."""
    dt = datetime.now(timezone.utc) + timedelta(seconds=offset_seconds)
    return dt.strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def normalize_key(text: str) -> str:
    """Κανονικοποιεί κείμενο καλλιτέχνη/τίτλου για δευτερεύοντα έλεγχο διπλοτύπων."""
    cleaned = text.lower().strip()
    cleaned = re.sub(r"[^\w\s]", "", cleaned, flags=re.UNICODE)
    cleaned = re.sub(r"\s+", " ", cleaned)
    return cleaned


class Database:
    """Ασύγχρονος wrapper πάνω από το SQLite για τα tables tracks και jobs."""

    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path

    async def init_db(self) -> None:
        """Δημιουργεί τους πίνακες και τα ευρετήρια αν δεν υπάρχουν και επαναφέρει interrupted jobs."""
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute("PRAGMA journal_mode=WAL;")
            await db.execute("PRAGMA foreign_keys=ON;")

            await db.execute(
                """
                CREATE TABLE IF NOT EXISTS tracks (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    source_platform TEXT NOT NULL,
                    source_id TEXT NOT NULL,
                    artist TEXT NOT NULL,
                    title TEXT NOT NULL,
                    album TEXT NOT NULL,
                    norm_artist TEXT NOT NULL,
                    norm_title TEXT NOT NULL,
                    file_path TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    UNIQUE(source_platform, source_id)
                );
                """
            )
            await db.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_tracks_norm
                ON tracks(norm_artist, norm_title);
                """
            )

            await db.execute(
                """
                CREATE TABLE IF NOT EXISTS jobs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    source_platform TEXT NOT NULL DEFAULT 'youtube',
                    source_url TEXT NOT NULL,
                    source_id TEXT NOT NULL,
                    status TEXT NOT NULL,
                    detected_artist TEXT,
                    detected_title TEXT,
                    detected_album TEXT,
                    override_artist TEXT,
                    override_title TEXT,
                    override_album TEXT,
                    playlist_name TEXT,
                    file_path TEXT,
                    confidence REAL,
                    error_message TEXT,
                    available_at TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                """
            )
            await db.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_jobs_status_available
                ON jobs(status, available_at);
                """
            )
            await db.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_jobs_source
                ON jobs(source_platform, source_id);
                """
            )

            # Αν ο server έκλεισε απότομα ενώ κάποιο job ήταν 'processing', το γυρνάμε σε 'pending'
            now = utc_now_iso()
            await db.execute(
                """
                UPDATE jobs
                SET status = 'pending', updated_at = ?
                WHERE status = 'processing';
                """,
                (now,),
            )
            await db.commit()

    async def is_duplicate_source(self, source_platform: str, source_id: str) -> bool:
        """Ελέγχει αν το source_id υπάρχει ήδη στα αποθηκευμένα tracks ή σε ενεργό job στην ουρά."""
        async with aiosqlite.connect(self.db_path) as db:
            cursor = await db.execute(
                "SELECT 1 FROM tracks WHERE source_platform = ? AND source_id = ? LIMIT 1;",
                (source_platform, source_id),
            )
            if await cursor.fetchone():
                return True

            cursor = await db.execute(
                """
                SELECT 1 FROM jobs
                WHERE source_platform = ? AND source_id = ?
                  AND status IN ('pending', 'editing', 'processing')
                LIMIT 1;
                """,
                (source_platform, source_id),
            )
            return (await cursor.fetchone()) is not None

    async def find_track_by_metadata(self, artist: str, title: str) -> Optional[dict[str, Any]]:
        """Ελέγχει αν υπάρχει ήδη κατεβασμένο κομμάτι με τον ίδιο κανονικοποιημένο καλλιτέχνη & τίτλο."""
        na, nt = normalize_key(artist), normalize_key(title)
        if not na or not nt:
            return None
        async with aiosqlite.connect(self.db_path) as db:
            db.row_factory = aiosqlite.Row
            cursor = await db.execute(
                "SELECT * FROM tracks WHERE norm_artist = ? AND norm_title = ? LIMIT 1;",
                (na, nt),
            )
            row = await cursor.fetchone()
            return dict(row) if row else None

    async def enqueue_job(
        self,
        *,
        source_platform: str,
        source_url: str,
        source_id: str,
        detected_artist: Optional[str] = None,
        detected_title: Optional[str] = None,
        detected_album: Optional[str] = None,
        override_artist: Optional[str] = None,
        override_title: Optional[str] = None,
        override_album: Optional[str] = None,
        playlist_name: Optional[str] = None,
        grace_seconds: float = 6.0,
        hold_for_edit: bool = False,
    ) -> dict[str, Any]:
        """Προσθέτει νέο job στην ουρά με grace period για το Optimistic 1-Click UX."""
        now = utc_now_iso()
        available_at = utc_now_iso(offset_seconds=grace_seconds)
        initial_status = "editing" if hold_for_edit else "pending"

        async with aiosqlite.connect(self.db_path) as db:
            db.row_factory = aiosqlite.Row
            cursor = await db.execute(
                """
                INSERT INTO jobs (
                    source_platform, source_url, source_id, status,
                    detected_artist, detected_title, detected_album,
                    override_artist, override_title, override_album,
                    playlist_name, available_at, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
                """,
                (
                    source_platform,
                    source_url,
                    source_id,
                    initial_status,
                    detected_artist,
                    detected_title,
                    detected_album,
                    override_artist,
                    override_title,
                    override_album,
                    playlist_name,
                    available_at,
                    now,
                    now,
                ),
            )
            job_id = cursor.lastrowid
            await db.commit()

            cursor = await db.execute("SELECT * FROM jobs WHERE id = ?;", (job_id,))
            row = await cursor.fetchone()
            return dict(row)

    async def claim_next_pending_job(self) -> Optional[dict[str, Any]]:
        """Επιλέγει ατομικά το επόμενο διαθέσιμο pending job του οποίου παρήλθε το available_at."""
        now = utc_now_iso()
        async with aiosqlite.connect(self.db_path) as db:
            db.row_factory = aiosqlite.Row
            await db.execute("BEGIN IMMEDIATE;")
            cursor = await db.execute(
                """
                SELECT * FROM jobs
                WHERE status = 'pending' AND available_at <= ?
                ORDER BY id ASC
                LIMIT 1;
                """,
                (now,),
            )
            row = await cursor.fetchone()
            if not row:
                await db.commit()
                return None

            job_id = row["id"]
            await db.execute(
                "UPDATE jobs SET status = 'processing', updated_at = ? WHERE id = ?;",
                (now, job_id),
            )
            await db.commit()

            cursor = await db.execute("SELECT * FROM jobs WHERE id = ?;", (job_id,))
            updated = await cursor.fetchone()
            return dict(updated) if updated else None

    async def has_ready_or_pending_jobs(self) -> bool:
        """Επιστρέφει True αν υπάρχουν ακόμη jobs σε κατάσταση pending, editing ή processing."""
        async with aiosqlite.connect(self.db_path) as db:
            cursor = await db.execute(
                "SELECT 1 FROM jobs WHERE status IN ('pending', 'editing', 'processing') LIMIT 1;"
            )
            return (await cursor.fetchone()) is not None

    async def get_job(self, job_id: int) -> Optional[dict[str, Any]]:
        """Ανακτά ένα job με βάση το ID του."""
        async with aiosqlite.connect(self.db_path) as db:
            db.row_factory = aiosqlite.Row
            cursor = await db.execute("SELECT * FROM jobs WHERE id = ?;", (job_id,))
            row = await cursor.fetchone()
            return dict(row) if row else None

    async def list_jobs(
        self, status: Optional[str] = None, limit: int = 100
    ) -> list[dict[str, Any]]:
        """Επιστρέφει λίστα jobs (προαιρετικά φιλτραρισμένη ανά status), νεότερα πρώτα."""
        async with aiosqlite.connect(self.db_path) as db:
            db.row_factory = aiosqlite.Row
            if status:
                cursor = await db.execute(
                    "SELECT * FROM jobs WHERE status = ? ORDER BY id DESC LIMIT ?;",
                    (status, limit),
                )
            else:
                cursor = await db.execute(
                    "SELECT * FROM jobs ORDER BY id DESC LIMIT ?;",
                    (limit,),
                )
            rows = await cursor.fetchall()
            return [dict(r) for r in rows]

    async def count_jobs_by_status(self, status: str) -> int:
        """Μετράει πόσα jobs βρίσκονται στη συγκεκριμένη κατάσταση."""
        async with aiosqlite.connect(self.db_path) as db:
            cursor = await db.execute(
                "SELECT COUNT(*) FROM jobs WHERE status = ?;", (status,)
            )
            row = await cursor.fetchone()
            return int(row[0]) if row else 0

    async def update_job(self, job_id: int, **fields: Any) -> Optional[dict[str, Any]]:
        """Ενημερώνει δυναμικά πεδία ενός job."""
        if not fields:
            return await self.get_job(job_id)

        fields["updated_at"] = utc_now_iso()
        columns = ", ".join(f"{col} = ?" for col in fields.keys())
        values = list(fields.values()) + [job_id]

        async with aiosqlite.connect(self.db_path) as db:
            db.row_factory = aiosqlite.Row
            await db.execute(f"UPDATE jobs SET {columns} WHERE id = ?;", values)
            await db.commit()

            cursor = await db.execute("SELECT * FROM jobs WHERE id = ?;", (job_id,))
            row = await cursor.fetchone()
            return dict(row) if row else None

    async def delete_job(self, job_id: int) -> bool:
        """Διαγράφει ένα job (χρήσιμο για ακύρωση/Undo όσο είναι ακόμη pending ή editing)."""
        async with aiosqlite.connect(self.db_path) as db:
            cursor = await db.execute(
                "DELETE FROM jobs WHERE id = ? AND status IN ('pending', 'editing', 'failed');",
                (job_id,),
            )
            await db.commit()
            return cursor.rowcount > 0

    async def upsert_track(
        self,
        *,
        source_platform: str,
        source_id: str,
        artist: str,
        title: str,
        album: str,
        file_path: str,
    ) -> None:
        """Καταχωρεί ή ενημερώνει ένα ολοκληρωμένο κομμάτι στον πίνακα tracks."""
        now = utc_now_iso()
        na, nt = normalize_key(artist), normalize_key(title)
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute(
                """
                INSERT INTO tracks (
                    source_platform, source_id, artist, title, album,
                    norm_artist, norm_title, file_path, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(source_platform, source_id) DO UPDATE SET
                    artist = excluded.artist,
                    title = excluded.title,
                    album = excluded.album,
                    norm_artist = excluded.norm_artist,
                    norm_title = excluded.norm_title,
                    file_path = excluded.file_path;
                """,
                (source_platform, source_id, artist, title, album, na, nt, file_path, now),
            )
            await db.commit()
