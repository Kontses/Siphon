"""Εγγραφή και ενημέρωση MP4/M4A tags (ID3 ισοδύναμα atoms) μέσω της βιβλιοθήκης mutagen."""

from pathlib import Path
from typing import Optional
from mutagen.mp4 import MP4, MP4Cover
from backend.models import ParsedMetadata


def write_m4a_tags(audio_path: Path, metadata: ParsedMetadata) -> None:
    """Ενσωματώνει ARTIST, ALBUMARTIST, TITLE, ALBUM, DATE και Cover Art απευθείας στο .m4a."""
    mp4 = MP4(str(audio_path))
    if mp4.tags is None:
        mp4.add_tags()

    assert mp4.tags is not None
    # Βασικά iTunes / MP4 metadata atoms που διαβάζει το Navidrome & το Amperfy
    mp4.tags["\xa9nam"] = [metadata.title]
    mp4.tags["\xa9ART"] = [metadata.artist]
    mp4.tags["aART"] = [metadata.album_artist]
    mp4.tags["\xa9alb"] = [metadata.album or "Singles"]

    if metadata.year:
        mp4.tags["\xa9day"] = [str(metadata.year)]

    if metadata.cover_bytes:
        img_fmt = (
            MP4Cover.FORMAT_PNG
            if metadata.cover_mime == "image/png"
            else MP4Cover.FORMAT_JPEG
        )
        mp4.tags["covr"] = [MP4Cover(metadata.cover_bytes, imageformat=img_fmt)]

    mp4.save()


def update_existing_m4a_tags(
    audio_path: Path,
    *,
    artist: str,
    album_artist: str,
    title: str,
    album: str,
    year: Optional[str] = None,
) -> None:
    """Ενημερώνει τα βασικά κειμενικά tags υπάρχοντος .m4a χωρίς να σβήσει το εξώφυλλο ή το ReplayGain."""
    mp4 = MP4(str(audio_path))
    if mp4.tags is None:
        mp4.add_tags()

    assert mp4.tags is not None
    mp4.tags["\xa9nam"] = [title]
    mp4.tags["\xa9ART"] = [artist]
    mp4.tags["aART"] = [album_artist]
    mp4.tags["\xa9alb"] = [album or "Singles"]
    if year:
        mp4.tags["\xa9day"] = [str(year)]
    mp4.save()
