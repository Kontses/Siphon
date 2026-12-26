# Ελαφρύ container για το Siphon — Self-Hosted Music Ingestor
FROM python:3.12-slim-bookworm

# Αποτροπή δημιουργίας .pyc αρχείων και buffering στα logs
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    MUSIC_DIR=/music \
    DATA_DIR=/data \
    TEMP_DIR=/data/tmp

# Εγκατάσταση ffmpeg (μετατροπή m4a & 1:1 crop εξωφύλλων), nodejs (JS runtime για yt-dlp EJS), curl και unzip
RUN set -e; \
    apt-get update; \
    apt-get install -y --no-install-recommends \
        ffmpeg \
        nodejs \
        curl \
        unzip \
        ca-certificates; \
    rm -rf /var/lib/apt/lists/*

# Επιπλέον εγκατάσταση Deno runtime ως πρωτεύον JS runtime για το yt-dlp-ejs
RUN curl -fsSL https://deno.land/install.sh | DENO_INSTALL=/usr/local sh || true

# Προαιρετική εγκατάσταση rsgain (ReplayGain 2.0 / EBU R128 loudness tagger για .m4a / Amperfy)
RUN set -e; \
    ARCH="$(dpkg --print-architecture)"; \
    if [ "$ARCH" = "amd64" ]; then \
        curl -fsSL -o /tmp/rsgain.deb https://github.com/complexlogic/rsgain/releases/download/v3.5.3/rsgain_3.5.3_amd64.deb; \
        apt-get update; \
        apt-get install -y --no-install-recommends /tmp/rsgain.deb || true; \
        rm -rf /tmp/rsgain.deb /var/lib/apt/lists/*; \
    fi

WORKDIR /app

# Εγκατάσταση εξαρτήσεων Python (συμπεριλαμβανομένων των yt-dlp-ejs & curl-cffi)
COPY requirements.txt .
RUN set -e; \
    pip install --no-cache-dir --upgrade pip; \
    pip install --no-cache-dir -r requirements.txt

# Αντιγραφή κώδικα backend
COPY backend ./backend

# Δημιουργία φακέλων δεδομένων και μουσικής
RUN mkdir -p /data/tmp /music/playlists

EXPOSE 27453

# Εκκίνηση FastAPI server + ενσωματωμένου background worker στο μη-συγκρουόμενο port 27453
CMD ["uvicorn", "backend.main:app", "--host", "0.0.0.0", "--port", "27453"]
