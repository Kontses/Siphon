# Ελαφρύ container για τον Self-Hosted Music Ingestor
FROM python:3.12-slim-bookworm

# Αποτροπή δημιουργίας .pyc αρχείων και buffering στα logs
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    MUSIC_DIR=/music \
    DATA_DIR=/data \
    TEMP_DIR=/data/tmp

# Εγκατάσταση ffmpeg (για μετατροπή m4a & 1:1 crop εξωφύλλων), curl, unzip και βιβλιοθηκών για rsgain
RUN set -e; \
    apt-get update; \
    apt-get install -y --no-install-recommends \
        ffmpeg \
        curl \
        unzip \
        ca-certificates; \
    rm -rf /var/lib/apt/lists/*

# Εγκατάσταση Deno runtime ώστε το yt-dlp να επιλύει αξιόπιστα τα JS signature challenges του YouTube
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

# Εγκατάσταση εξαρτήσεων Python
COPY requirements.txt .
RUN set -e; \
    pip install --no-cache-dir --upgrade pip; \
    pip install --no-cache-dir -r requirements.txt

# Αντιγραφή κώδικα backend
COPY backend ./backend

# Δημιουργία φακέλων δεδομένων και μουσικής
RUN mkdir -p /data/tmp /music/playlists

EXPOSE 8000

# Εκκίνηση FastAPI server + ενσωματωμένου background worker
CMD ["uvicorn", "backend.main:app", "--host", "0.0.0.0", "--port", "8000"]
