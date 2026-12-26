"""Οργάνωση αρχείων μουσικής, λιστών .m3u και έξυπνων λιστών .nsp στον φάκελο του Navidrome."""

import json
import os
from pathlib import Path
import re
import shutil
from typing import Optional

# Απαγορευμένοι χαρακτήρες σε συστήματα αρχείων Windows & Linux
ILLEGAL_FS_CHARS_RE = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
RESERVED_WIN_NAMES = {
    "CON", "PRN", "AUX", "NUL",
    "COM1", "COM2", "COM3", "COM4", "COM5", "COM6", "COM7", "COM8", "COM9",
    "LPT1", "LPT2", "LPT3", "LPT4", "LPT5", "LPT6", "LPT7", "LPT8", "LPT9",
}


def sanitize_filename(name: str, fallback: str = "Unknown") -> str:
    """Καθαρίζει ένα όνομα φακέλου ή αρχείου ώστε να είναι ασφαλές σε Windows & Linux."""
    cleaned = ILLEGAL_FS_CHARS_RE.sub("_", (name or "").strip())
    cleaned = re.sub(r"\s+", " ", cleaned)
    cleaned = cleaned.strip(" .")
    if not cleaned:
        return fallback
    if cleaned.upper() in RESERVED_WIN_NAMES:
        cleaned = f"_{cleaned}"
    return cleaned[:140]


def build_target_track_path(
    music_dir: Path,
    *,
    artist: str,
    album: Optional[str],
    title: str,
) -> Path:
    """Υπολογίζει την τελική διαδρομή /music/{Artist}/{Album_or_Singles}/{Title}.m4a."""
    safe_artist = sanitize_filename(artist, fallback="Unknown Artist")
    safe_album = sanitize_filename(album or "Singles", fallback="Singles")
    safe_title = sanitize_filename(title, fallback="Unknown Title")
    return music_dir / safe_artist / safe_album / f"{safe_title}.m4a"


def place_track_file(
    source_file: Path,
    music_dir: Path,
    *,
    artist: str,
    album: Optional[str],
    title: str,
    source_id: str = "",
) -> Path:
    """Μεταφέρει το τελικό .m4a στον οργανωμένο φάκελο του Navidrome χωρίς ακούσιο overwrite."""
    target = build_target_track_path(
        music_dir, artist=artist, album=album, title=title
    )
    target.parent.mkdir(parents=True, exist_ok=True)

    if target.exists() and target.resolve() != source_file.resolve():
        suffix = f" [{source_id[:6]}]" if source_id else " (2)"
        target = target.with_name(f"{target.stem}{suffix}.m4a")

    shutil.move(str(source_file), str(target))
    return target


def _posix_relative_to_playlists(playlists_dir: Path, track_path: Path) -> str:
    """Υπολογίζει σχετικό POSIX μονοπάτι (με '/') από το /music/playlists/ προς το κομμάτι."""
    rel = os.path.relpath(track_path.resolve(), start=playlists_dir.resolve())
    return rel.replace("\\", "/")


def append_to_m3u_playlist(
    music_dir: Path,
    playlist_name: str,
    track_path: Path,
) -> Path:
    """Προσθέτει το σχετικό μονοπάτι του κομματιού σε λίστα .m3u αποφεύγοντας διπλοεγγραφές."""
    clean_name = sanitize_filename(playlist_name, fallback="Favorites")
    playlists_dir = music_dir / "playlists"
    playlists_dir.mkdir(parents=True, exist_ok=True)

    m3u_path = playlists_dir / f"{clean_name}.m3u"
    rel_entry = _posix_relative_to_playlists(playlists_dir, track_path)

    existing_lines: list[str] = []
    if m3u_path.exists():
        existing_lines = m3u_path.read_text(encoding="utf-8").splitlines()
    else:
        existing_lines = ["#EXTM3U", f"#PLAYLIST:{playlist_name.strip() or clean_name}"]

    # Έλεγχος διπλοεγγραφής (κανονικοποιημένα slashes)
    normalized_existing = {
        line.strip().replace("\\", "/")
        for line in existing_lines
        if line.strip() and not line.startswith("#")
    }
    if rel_entry not in normalized_existing:
        existing_lines.append(rel_entry)
        m3u_path.write_text("\n".join(existing_lines) + "\n", encoding="utf-8")

    return m3u_path


def update_track_in_playlists(
    music_dir: Path,
    old_track_path: Path,
    new_track_path: Path,
) -> None:
    """Ενημερώνει όλες τις λίστες .m3u όταν ένα κομμάτι μετακινείται μετά από διόρθωση metadata."""
    playlists_dir = music_dir / "playlists"
    if not playlists_dir.exists():
        return

    old_rel = _posix_relative_to_playlists(playlists_dir, old_track_path)
    new_rel = _posix_relative_to_playlists(playlists_dir, new_track_path)
    if old_rel == new_rel:
        return

    for m3u_file in playlists_dir.glob("*.m3u"):
        lines = m3u_file.read_text(encoding="utf-8").splitlines()
        changed = False
        updated_lines: list[str] = []
        for line in lines:
            stripped = line.strip().replace("\\", "/")
            if not stripped.startswith("#") and stripped == old_rel:
                updated_lines.append(new_rel)
                changed = True
            else:
                updated_lines.append(line)
        if changed:
            m3u_file.write_text("\n".join(updated_lines) + "\n", encoding="utf-8")


def list_existing_playlists(music_dir: Path) -> list[str]:
    """Επιστρέφει αλφαβητικά τα ονόματα όλων των υπαρχουσών .m3u λιστών."""
    playlists_dir = music_dir / "playlists"
    if not playlists_dir.exists():
        return []
    names = [p.stem for p in playlists_dir.glob("*.m3u") if p.is_file()]
    return sorted(names, key=lambda s: s.lower())


def ensure_default_smart_playlist(music_dir: Path) -> Path:
    """Δημιουργεί αυτόματη έξυπνη λίστα Navidrome (.nsp) για εύκολο offline sync στο Amperfy."""
    playlists_dir = music_dir / "playlists"
    playlists_dir.mkdir(parents=True, exist_ok=True)
    nsp_path = playlists_dir / "Recently Ingested.nsp"

    if not nsp_path.exists():
        smart_spec = {
            "name": "Siphon — Recently Added",
            "comment": "Κομμάτια που προστέθηκαν πρόσφατα μέσω Siphon (τελευταίες 30 ημέρες)",
            "all": [{"inTheLast": {"dateAdded": 30}}],
            "sort": "dateAdded",
            "order": "desc",
            "limit": 200,
        }
        nsp_path.write_text(
            json.dumps(smart_spec, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
    return nsp_path


def relocate_existing_track(
    current_path: Path,
    music_dir: Path,
    *,
    artist: str,
    album: Optional[str],
    title: str,
) -> Path:
    """Μετακινεί υπάρχον .m4a σε νέο φάκελο, ενημερώνει τις .m3u λίστες και καθαρίζει κενούς φακέλους."""
    new_target = build_target_track_path(
        music_dir, artist=artist, album=album, title=title
    )
    if current_path.resolve() == new_target.resolve():
        return current_path

    new_target.parent.mkdir(parents=True, exist_ok=True)
    old_album_dir = current_path.parent
    old_artist_dir = old_album_dir.parent

    shutil.move(str(current_path), str(new_target))
    update_track_in_playlists(music_dir, current_path, new_target)

    for directory in (old_album_dir, old_artist_dir):
        try:
            if directory != music_dir and directory.exists() and not any(directory.iterdir()):
                directory.rmdir()
        except OSError:
            pass

    return new_target
