"""Λήψη ήχου .m4a (AAC) μέσω yt-dlp, SponsorBlock trimming, 1:1 thumbnail crop (ffmpeg) & ReplayGain."""

import asyncio
import logging
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional
import yt_dlp

from backend.config import settings

logger = logging.getLogger(__name__)


@dataclass
class DownloadResult:
    """Αποτέλεσμα λήψης ενός job στον προσωρινό φάκελο."""

    audio_path: Path
    info: dict[str, Any]
    cropped_cover_bytes: Optional[bytes] = None


class AudioDownloader:
    """Διαχειρίζεται τη λήψη ήχου με yt-dlp, το SponsorBlock, το εξώφυλλο και το ReplayGain."""

    async def download(self, url: str, job_id: int) -> DownloadResult:
        """Εκτελεί τη λήψη σε worker thread ώστε να μη μπλοκάρει το event loop του FastAPI."""
        return await asyncio.to_thread(self._download_sync, url, job_id)

    def _download_sync(self, url: str, job_id: int) -> DownloadResult:
        job_temp_dir = settings.temp_dir / f"job_{job_id}"
        if job_temp_dir.exists():
            shutil.rmtree(job_temp_dir, ignore_errors=True)
        job_temp_dir.mkdir(parents=True, exist_ok=True)

        outtmpl = str(job_temp_dir / "track.%(ext)s")

        postprocessors: list[dict[str, Any]] = []
        # Ενσωμάτωση SponsorBlock για αυτόματη αφαίρεση μη-μουσικών intros/outros
        if settings.enable_sponsorblock:
            postprocessors.append(
                {
                    "key": "SponsorBlock",
                    "categories": ["music_offtopic"],
                    "when": "after_filter",
                }
            )
            postprocessors.append(
                {
                    "key": "ModifyChapters",
                    "remove_sponsor_segments": ["music_offtopic"],
                }
            )

        # Εξαγωγή σε .m4a (AAC) για βέλτιστη συμβατότητα με iOS & Amperfy
        postprocessors.append(
            {
                "key": "FFmpegExtractAudio",
                "preferredcodec": "m4a",
                "preferredquality": "0",
            }
        )

        ydl_opts: dict[str, Any] = {
            "format": "bestaudio[ext=m4a]/bestaudio/best",
            "outtmpl": outtmpl,
            "noplaylist": True,
            "writethumbnail": True,
            "quiet": True,
            "no_warnings": True,
            "postprocessors": postprocessors,
        }

        if settings.cookies_file.exists():
            ydl_opts["cookiefile"] = str(settings.cookies_file)

        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            info = ydl.extract_info(url, download=True)
            if not info:
                raise RuntimeError("Το yt-dlp δεν επέστρεψε πληροφορίες για το βίντεο.")

        audio_path = job_temp_dir / "track.m4a"
        if not audio_path.exists():
            # Fallback αναζήτησης σε περίπτωση διαφορετικού ονόματος εξόδου
            m4a_files = list(job_temp_dir.glob("*.m4a"))
            if not m4a_files:
                raise FileNotFoundError("Δεν παρήχθη αρχείο ήχου .m4a μετά τη λήψη.")
            audio_path = m4a_files[0]

        # Εντοπισμός thumbnail και crop σε τετράγωνο 1:1 JPEG μέσω ffmpeg
        cropped_cover = self._crop_thumbnail_to_square_jpeg(job_temp_dir)

        return DownloadResult(
            audio_path=audio_path,
            info=dict(info),
            cropped_cover_bytes=cropped_cover,
        )

    def _crop_thumbnail_to_square_jpeg(self, job_temp_dir: Path) -> Optional[bytes]:
        """Βρίσκει το κατεβασμένο thumbnail (.webp/.jpg/.png) και το κόβει σε 1:1 τετράγωνο JPEG."""
        thumb_candidates: list[Path] = []
        for ext in ("*.jpg", "*.jpeg", "*.png", "*.webp"):
            thumb_candidates.extend(job_temp_dir.glob(ext))

        if not thumb_candidates:
            return None

        src_thumb = thumb_candidates[0]
        out_jpg = job_temp_dir / "cover_square.jpg"

        if shutil.which("ffmpeg"):
            cmd = [
                "ffmpeg",
                "-y",
                "-i",
                str(src_thumb),
                "-vf",
                "crop=min(iw\\,ih):min(iw\\,ih),scale=800:800",
                "-q:v",
                "2",
                str(out_jpg),
            ]
            try:
                subprocess.run(
                    cmd,
                    check=True,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    timeout=20,
                )
                if out_jpg.exists():
                    return out_jpg.read_bytes()
            except Exception as exc:
                logger.warning("Αποτυχία ffmpeg thumbnail crop, δοκιμή με Pillow: %s", exc)

        # Εφεδρικό τετράγωνο crop μέσω Pillow αν δεν υπάρχει το ffmpeg τοπικά
        try:
            from io import BytesIO
            from PIL import Image

            with Image.open(src_thumb) as img:
                rgb = img.convert("RGB")
                w, h = rgb.size
                side = min(w, h)
                left = (w - side) // 2
                top = (h - side) // 2
                square = rgb.crop((left, top, left + side, top + side))
                buf = BytesIO()
                square.save(buf, format="JPEG", quality=92)
                return buf.getvalue()
        except Exception as exc:
            logger.warning("Αποτυχία επεξεργασίας εξωφύλλου: %s", exc)
            return None

    @staticmethod
    def apply_replaygain(audio_path: Path) -> None:
        """Εφαρμόζει ReplayGain 2.0 atoms στο .m4a μέσω rsgain (αν είναι διαθέσιμο στο σύστημα)."""
        rsgain_bin = shutil.which("rsgain")
        if not rsgain_bin:
            logger.debug("Το rsgain δεν βρέθηκε στο PATH — παράλειψη ReplayGain tagging.")
            return
        try:
            subprocess.run(
                [rsgain_bin, "custom", "-s", "i", "-q", str(audio_path)],
                check=True,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=30,
            )
        except Exception as exc:
            logger.warning("Αποτυχία εφαρμογής ReplayGain στο %s: %s", audio_path.name, exc)

    @staticmethod
    def cleanup_temp_job(job_id: int) -> None:
        """Καθαρίζει τον προσωρινό φάκελο του job."""
        job_temp_dir = settings.temp_dir / f"job_{job_id}"
        if job_temp_dir.exists():
            shutil.rmtree(job_temp_dir, ignore_errors=True)
