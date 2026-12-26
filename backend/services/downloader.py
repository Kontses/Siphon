"""Λήψη ήχου .m4a (AAC) μέσω yt-dlp, EJS JS runtimes, SponsorBlock trimming, 1:1 thumbnail crop & ReplayGain."""

import asyncio
from dataclasses import dataclass
import logging
import os
from pathlib import Path
import shutil
import subprocess
from typing import Any, Optional
import yt_dlp

from backend.config import settings

logger = logging.getLogger(__name__)


def find_ffmpeg_dir() -> Optional[Path]:
    """Εντοπίζει τον φάκελο του ffmpeg/ffprobe στο PATH ή στα WinGet packages των Windows."""
    sys_ffmpeg = shutil.which("ffmpeg")
    if sys_ffmpeg:
        return Path(sys_ffmpeg).resolve().parent

    # Αυτόματος εντοπισμός στα Windows αν εγκαταστάθηκε μόλις μέσω winget χωρίς restart του shell
    local_app_data = os.environ.get("LOCALAPPDATA")
    if local_app_data:
        base = Path(local_app_data) / "Microsoft" / "WinGet"
        links_exe = base / "Links" / "ffmpeg.exe"
        if links_exe.exists():
            return links_exe.parent
        packages_dir = base / "Packages"
        if packages_dir.exists():
            matches = list(packages_dir.glob("Gyan.FFmpeg*/**/bin/ffmpeg.exe"))
            if matches:
                return matches[0].parent

    return None


def find_ffmpeg_executable() -> Optional[str]:
    """Επιστρέφει το πλήρες μονοπάτι του εκτελέσιμου ffmpeg αν υπάρχει."""
    ff_dir = find_ffmpeg_dir()
    if not ff_dir:
        return None
    for name in ("ffmpeg.exe", "ffmpeg"):
        candidate = ff_dir / name
        if candidate.exists():
            return str(candidate)
    return shutil.which("ffmpeg")


def build_common_ydl_opts(work_dir: Optional[Path] = None) -> dict[str, Any]:
    """Κατασκευάζει τις κοινές επιλογές yt-dlp (EJS JS runtimes, ffmpeg, IPv4, ασφαλές αντίγραφο cookies)."""
    opts: dict[str, Any] = {
        # Ενεργοποίηση τόσο του Deno όσο και του Node.js για επίλυση των YouTube JS challenges (yt-dlp-ejs)
        "js_runtimes": {
            "deno": {},
            "node": {},
        },
        "quiet": True,
        "no_warnings": True,
    }

    ffmpeg_dir = find_ffmpeg_dir()
    if ffmpeg_dir:
        opts["ffmpeg_location"] = str(ffmpeg_dir)

    if settings.force_ipv4:
        opts["source_address"] = "0.0.0.0"

    cookies_src = settings.resolved_cookies_file
    if cookies_src.exists() and cookies_src.stat().st_size > 0:
        # Αντιγραφή σε προσωρινό αρχείο ανά εργασία ώστε το yt-dlp να μην αλλοιώνει/κλειδώνει το master cookies.txt
        if work_dir is not None:
            work_dir.mkdir(parents=True, exist_ok=True)
            working_copy = work_dir / "cookies_working.txt"
            shutil.copy2(cookies_src, working_copy)
            opts["cookiefile"] = str(working_copy)
        else:
            opts["cookiefile"] = str(cookies_src)
    elif settings.cookies_from_browser.strip():
        browser_spec = settings.cookies_from_browser.strip()
        opts["cookiesfrombrowser"] = (browser_spec,)

    return opts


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

        ydl_opts = build_common_ydl_opts(work_dir=job_temp_dir)
        ydl_opts.update(
            {
                "format": "bestaudio[ext=m4a]/bestaudio/best",
                "outtmpl": outtmpl,
                "noplaylist": True,
                "writethumbnail": True,
                "postprocessors": postprocessors,
            }
        )

        try:
            with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                info = ydl.extract_info(url, download=True)
                if not info:
                    raise RuntimeError("Το yt-dlp δεν επέστρεψε πληροφορίες για το βίντεο.")
        except Exception as exc:
            msg = str(exc)
            if "Sign in to confirm" in msg and not settings.resolved_cookies_file.exists():
                raise RuntimeError(
                    f"{msg} — Συμβουλή Siphon: Πατήστε 'YouTube Cookies' πάνω δεξιά στο Siphon Dashboard "
                    "για να ανεβάσετε ένα cookies.txt (ή ενεργοποιήστε FORCE_IPV4=true στο .env)."
                ) from exc
            raise

        audio_path = job_temp_dir / "track.m4a"
        if not audio_path.exists():
            m4a_files = list(job_temp_dir.glob("*.m4a"))
            if not m4a_files:
                raise FileNotFoundError("Δεν παρήχθη αρχείο ήχου .m4a μετά τη λήψη (ελέγξτε την εγκατάσταση του ffmpeg).")
            audio_path = m4a_files[0]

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
        ffmpeg_bin = find_ffmpeg_executable()

        if ffmpeg_bin:
            cmd = [
                ffmpeg_bin,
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

        # Εφεδρικό τετράγωνο crop μέσω Pillow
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
