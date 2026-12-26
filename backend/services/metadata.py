"""Tiered Metadata Parser: Ιεραρχική εξαγωγή και καθαρισμός Καλλιτέχνη, Τίτλου & Άλμπουμ."""

import re
from typing import Any, Optional
from backend.models import ParsedMetadata

# Θόρυβος σε παρενθέσεις ή αγκύλες που αφαιρείται (διατηρώντας όμως Remix, Live, Acoustic, Unplugged!)
BRACKET_NOISE_PATTERNS = [
    r"\(\s*(?:official\s*)?(?:music\s*)?(?:hd\s*|4k\s*)?(?:video|audio|lyric\s*video|lyrics|visualizer|clip|mv)\s*\)",
    r"\[\s*(?:official\s*)?(?:music\s*)?(?:hd\s*|4k\s*)?(?:video|audio|lyric\s*video|lyrics|visualizer|clip|mv)\s*\]",
    r"\(\s*(?:επίσημο\s*)?(?:βίντεο\s*κλιπ|βιντεο\s*κλιπ|στίχοι|στιχοι)\s*\)",
    r"\[\s*(?:επίσημο\s*)?(?:βίντεο\s*κλιπ|βιντεο\s*κλιπ|στίχοι|στιχοι)\s*\]",
    r"\(\s*(?:hd|hq|4k|1080p|720p|full\s*hd|remastered(?:\s*\d{4})?)\s*\)",
    r"\[\s*(?:hd|hq|4k|1080p|720p|full\s*hd|remastered(?:\s*\d{4})?)\s*\]",
    r"\(\s*prod\.?\s*by[^)]+\)",
    r"\[\s*prod\.?\s*by[^\]]+\]",
]

# Μεμονωμένες καταλήξεις θορύβου στο τέλος του τίτλου
TRAILING_NOISE_RE = re.compile(
    r"(?:\s+[-|•]\s*(?:official\s*(?:music\s*)?(?:video|audio|lyrics?|visualizer)|επίσημο\s*βίντεο(?:\s*κλιπ)?))"
    r"|(?:\s+\b(?:4k|1080p|hd|hq)\b\s*$)",
    flags=re.IGNORECASE,
)

# Καθαρισμός ονόματος καναλιού YouTube όταν χρησιμοποιείται ως fallback καλλιτέχνης
CHANNEL_SUFFIX_RE = re.compile(
    r"(?:\s*-\s*topic$)|(?:vevo$)|(?:\s+official(?:\s+channel|\s+music)?$)|(?:\s+tv$)",
    flags=re.IGNORECASE,
)

# Διαχωριστικά Καλλιτέχνη - Τίτλου κατά σειρά προτεραιότητας
SEPARATORS = [" - ", " – ", " — ", " | ", ": "]

# Μοτίβο συμμετοχής καλλιτεχνών (feat. / ft. / συμμετέχει)
FEAT_SPLIT_RE = re.compile(
    r"\s+(?:feat\.?|ft\.?|featuring|συμμετέχει|συμ\.?)\s+",
    flags=re.IGNORECASE,
)

# Μοτίβο δισκογραφικών τύπου: Artist "Track Title" ή Artist «Τίτλος» - (Album)
QUOTED_TITLE_PATTERN_RE = re.compile(
    r'^([^"«“\-–—|]+?)\s+["«“]([^"»”]+)["»”](?:\s*[-–—|]\s*[\(\[]?([^)\]]+)[\)\]]?)?$'
)


def clean_channel_name(channel: str) -> str:
    """Καθαρίζει το όνομα καναλιού αφαιρώντας '- Topic', 'VEVO', 'Official' κ.λπ."""
    if not channel:
        return "Unknown Artist"
    cleaned = channel.strip()
    if cleaned.lower().endswith("vevo") and len(cleaned) > 4:
        base = cleaned[:-4].strip()
        if " " not in base:
            base = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", base)
        cleaned = base
    else:
        cleaned = CHANNEL_SUFFIX_RE.sub("", cleaned).strip()
    return cleaned or channel.strip()


def extract_primary_artist(artist: str) -> str:
    """Εξάγει τον κύριο καλλιτέχνη (Album Artist / aART) ώστε να μη σπάνε τα άλμπουμ στο Navidrome."""
    if not artist:
        return "Unknown Artist"
    primary = FEAT_SPLIT_RE.split(artist, maxsplit=1)[0].strip()
    if "," in primary:
        primary = primary.split(",", maxsplit=1)[0].strip()
    return primary or artist.strip()


def clean_raw_video_title(raw_title: str) -> str:
    """Αφαιρεί θόρυβο (Official Video, Lyrics, 4K, hashtags κ.λπ.) από τον τίτλο του YouTube."""
    text = raw_title.strip()
    text = re.sub(r"(?:^|\s)#\w+", "", text, flags=re.UNICODE)
    for pattern in BRACKET_NOISE_PATTERNS:
        text = re.sub(pattern, "", text, flags=re.IGNORECASE)
    text = TRAILING_NOISE_RE.sub("", text)
    text = re.sub(r"\s{2,}", " ", text).strip(" -–—|•\t")
    return text


def strip_wrapping_quotes(value: str) -> str:
    """Αφαιρεί εισαγωγικά («...», "...", '...') που αγκαλιάζουν ολόκληρο τον τίτλο."""
    val = value.strip()
    pairs = [('"', '"'), ("'", "'"), ("«", "»"), ("“", "”")]
    for left, right in pairs:
        if val.startswith(left) and val.endswith(right) and len(val) > 2:
            val = val[1:-1].strip()
    return val


def split_top_level_separator(text: str, sep: str) -> Optional[tuple[str, str]]:
    """Διαχωρίζει στο πρώτο `sep` που βρίσκεται ΕΚΤΟΣ παρενθέσεων (...), αγκυλών [...] ή εισαγωγικών."""
    depth_paren = 0
    depth_bracket = 0
    in_quotes = False
    sep_len = len(sep)

    for i, ch in enumerate(text):
        if ch in {'"', "“", "”", "«", "»"}:
            in_quotes = not in_quotes
        elif not in_quotes:
            if ch == "(":
                depth_paren += 1
            elif ch == ")" and depth_paren > 0:
                depth_paren -= 1
            elif ch == "[":
                depth_bracket += 1
            elif ch == "]" and depth_bracket > 0:
                depth_bracket -= 1

        if (
            depth_paren == 0
            and depth_bracket == 0
            and not in_quotes
            and text.startswith(sep, i)
        ):
            left = text[:i].strip()
            right = text[i + sep_len :].strip()
            if left and right:
                return left, right
    return None


def relocate_feat_from_title_to_artist(artist: str, title: str) -> tuple[str, str]:
    """Αν το '(feat. X)' ή 'ft. X' βρίσκεται στον τίτλο, το μεταφέρει καθαρά στον καλλιτέχνη."""
    match = re.search(
        r"[\(\[]\s*(?:([^)\]]*?)\s*[-–—]\s*)?(?:feat\.?|ft\.?|featuring)\s+([^\)\]]+)[\)\]]",
        title,
        flags=re.IGNORECASE,
    )
    if match:
        kept_prefix = (match.group(1) or "").strip()
        guest = match.group(2).strip()
        replacement = f"({kept_prefix})" if kept_prefix else ""
        title = (title[: match.start()] + replacement + title[match.end() :]).strip()
        title = re.sub(r"\s{2,}", " ", title)
        if guest.lower() not in artist.lower():
            artist = f"{artist} feat. {guest}"
    else:
        parts = FEAT_SPLIT_RE.split(title, maxsplit=1)
        if len(parts) == 2:
            title = parts[0].strip()
            guest = parts[1].strip()
            if guest.lower() not in artist.lower():
                artist = f"{artist} feat. {guest}"
    return artist, title


def parse_title_and_channel(raw_title: str, raw_channel: str = "") -> ParsedMetadata:
    """Priority 3: Καθαρισμός με Regex και διαχωρισμός Artist - Title με fallback στο κανάλι."""
    cleaned = clean_raw_video_title(raw_title)
    fallback_artist = clean_channel_name(raw_channel)

    # 1. Έλεγχος μοτίβου δισκογραφικών: Artist "Song Title" [- (Album)]
    q_match = QUOTED_TITLE_PATTERN_RE.match(cleaned)
    if q_match:
        q_artist = q_match.group(1).strip()
        q_title = q_match.group(2).strip()
        q_album = (q_match.group(3) or "").strip() or "Singles"
        q_artist, q_title = relocate_feat_from_title_to_artist(q_artist, q_title)
        return ParsedMetadata(
            artist=q_artist,
            album_artist=extract_primary_artist(q_artist),
            title=q_title,
            album=q_album,
            confidence=0.85,
        )

    # 2. Διαχωρισμός μόνο εκτός παρενθέσεων/αγκυλών (ώστε το '(Radio Edit - feat. X)' να μη κόβεται στη μέση!)
    for sep in SEPARATORS:
        split_res = split_top_level_separator(cleaned, sep)
        if split_res:
            left, right = split_res
            artist = left.strip()
            title = strip_wrapping_quotes(right.strip())
            if artist and title:
                artist, title = relocate_feat_from_title_to_artist(artist, title)
                return ParsedMetadata(
                    artist=artist,
                    album_artist=extract_primary_artist(artist),
                    title=title,
                    album="Singles",
                    confidence=0.80,
                )

    # 3. Fallback: Δεν βρέθηκε top-level διαχωριστικό -> Χρήση καθαρισμένου καναλιού ως Καλλιτέχνη
    title = strip_wrapping_quotes(cleaned or raw_title.strip() or "Unknown Title")
    artist = fallback_artist
    artist, title = relocate_feat_from_title_to_artist(artist, title)
    is_topic = raw_channel.strip().lower().endswith("- topic")
    confidence = 0.85 if is_topic else 0.55

    return ParsedMetadata(
        artist=artist,
        album_artist=extract_primary_artist(artist),
        title=title,
        album="Singles",
        confidence=confidence,
    )


def build_tiered_metadata(
    info: dict[str, Any],
    override_artist: Optional[str] = None,
    override_title: Optional[str] = None,
    override_album: Optional[str] = None,
) -> ParsedMetadata:
    """Εφαρμόζει την ιεραρχία Priority 1 (Override) -> Priority 2 (yt-dlp fields) -> Priority 3 (Regex)."""
    raw_title = str(info.get("title") or "").strip()
    raw_channel = str(info.get("channel") or info.get("uploader") or "").strip()

    structured_track = str(info.get("track") or "").strip()
    structured_artist = str(info.get("artist") or info.get("creator") or "").strip()
    structured_album = str(info.get("album") or "").strip()

    year: Optional[str] = None
    if info.get("release_year"):
        year = str(info["release_year"])[:4]
    elif info.get("release_date"):
        year = str(info["release_date"])[:4]
    elif info.get("upload_date"):
        year = str(info["upload_date"])[:4]

    if structured_track and structured_artist:
        base = ParsedMetadata(
            artist=structured_artist,
            album_artist=extract_primary_artist(structured_artist),
            title=clean_raw_video_title(structured_track) or structured_track,
            album=structured_album or "Singles",
            year=year,
            confidence=0.95,
        )
    else:
        base = parse_title_and_channel(raw_title, raw_channel)
        if structured_album:
            base.album = structured_album
        base.year = year

    has_override = False
    if override_artist and override_artist.strip():
        base.artist = override_artist.strip()
        base.album_artist = extract_primary_artist(base.artist)
        has_override = True
    if override_title and override_title.strip():
        base.title = override_title.strip()
        has_override = True
    if override_album and override_album.strip():
        base.album = override_album.strip()
        has_override = True

    if has_override:
        base.confidence = 1.0

    return base
