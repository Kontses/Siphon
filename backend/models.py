"""Μοντέλα δεδομένων (Pydantic & εσωτερικές δομές) για το API και τους Resolvers."""

from dataclasses import dataclass
from typing import Literal, Optional
from pydantic import BaseModel, Field


# Επιτρεπτές καταστάσεις ενός job στην ουρά
JobStatus = Literal["pending", "editing", "processing", "completed", "failed", "needs_review"]


@dataclass
class TrackJob:
    """Εσωτερική αναπαράσταση ενός κομματιού όπως εξάγεται από έναν Resolver."""

    source_platform: str
    source_id: str
    source_url: str
    detected_artist: Optional[str] = None
    detected_title: Optional[str] = None
    detected_album: Optional[str] = None
    playlist_name: Optional[str] = None


@dataclass
class ParsedMetadata:
    """Αποτέλεσμα ανάλυσης και εμπλουτισμού metadata για ένα κομμάτι."""

    artist: str
    album_artist: str
    title: str
    album: str = "Singles"
    year: Optional[str] = None
    confidence: float = 0.8
    cover_bytes: Optional[bytes] = None
    cover_mime: str = "image/jpeg"


class IngestRequest(BaseModel):
    """Σώμα αιτήματος POST /api/ingest."""

    url: str = Field(..., min_length=5, description="URL κομματιού ή λίστας (π.χ. YouTube)")
    artist: Optional[str] = Field(default=None, description="Χειροκίνητη παράκαμψη καλλιτέχνη")
    title: Optional[str] = Field(default=None, description="Χειροκίνητη παράκαμψη τίτλου")
    album: Optional[str] = Field(default=None, description="Χειροκίνητη παράκαμψη άλμπουμ")
    playlist_name: Optional[str] = Field(default=None, description="Όνομα λίστας .m3u για προσθήκη")
    allow_playlist: bool = Field(
        default=False,
        description="Αν είναι true σε /watch?list=PL..., επιτρέπει επέκταση ολόκληρης της λίστας",
    )
    hold_for_edit: bool = Field(
        default=False,
        description="Αν είναι true, το job ξεκινά σε κατάσταση editing μέχρι ο χρήστης να αποθηκεύσει",
    )


class JobRecord(BaseModel):
    """Αναπαράσταση εγγραφής job που επιστρέφεται από το API."""

    id: int
    source_platform: str
    source_url: str
    source_id: str
    status: JobStatus
    detected_artist: Optional[str] = None
    detected_title: Optional[str] = None
    detected_album: Optional[str] = None
    override_artist: Optional[str] = None
    override_title: Optional[str] = None
    override_album: Optional[str] = None
    playlist_name: Optional[str] = None
    file_path: Optional[str] = None
    confidence: Optional[float] = None
    error_message: Optional[str] = None
    available_at: str
    created_at: str
    updated_at: str


class IngestResponse(BaseModel):
    """Απάντηση του POST /api/ingest."""

    queued_count: int
    skipped_duplicates: int
    jobs: list[JobRecord]


class JobPatchRequest(BaseModel):
    """Σώμα αιτήματος PATCH /api/jobs/{id} για επεξεργασία metadata, hold ή retry."""

    artist: Optional[str] = None
    title: Optional[str] = None
    album: Optional[str] = None
    playlist_name: Optional[str] = None
    hold: Optional[bool] = Field(
        default=None,
        description="Αν true, παγώνει το job σε κατάσταση editing όσο ο χρήστης πληκτρολογεί στο modal",
    )
    requeue: bool = Field(
        default=True,
        description="Επανένταξη στην ουρά ή άμεσο re-tag αν το αρχείο ήδη υπάρχει",
    )


class CookiesUploadRequest(BaseModel):
    """Σώμα αιτήματος POST /api/cookies για αποθήκευση Netscape cookies.txt."""

    content: str = Field(..., min_length=10, description="Περιεχόμενο αρχείου cookies.txt (Netscape format)")


class CookiesStatusResponse(BaseModel):
    """Κατάσταση ρύθμισης YouTube cookies."""

    configured: bool
    youtube_cookies_count: int = 0
    cookies_from_browser: str = ""


class HealthResponse(BaseModel):
    """Απάντηση του GET /api/health."""

    status: str
    yt_dlp_version: str
    worker_running: bool
    pending_jobs: int
    needs_review_jobs: int
    ffmpeg_available: bool = True
    cookies_configured: bool = False
