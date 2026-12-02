FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1

# MediaPipe needs these system libraries (OpenGL ES and EGL), even for CPU-only use
RUN apt-get update && apt-get install -y --no-install-recommends \
        libgl1 libgles2 libegl1 libgbm1 libglib2.0-0 libgomp1 \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .

# Face-check models are baked into the image (it does not import Django, so it needs no env vars).
RUN python scripts/fetch_face_models.py

# collectstatic, migrate etc. run in start.sh, where the Render environment variables exist.
CMD ["bash", "start.sh"]
