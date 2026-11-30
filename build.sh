#!/usr/bin/env bash
# Render build command:  ./build.sh      (make it executable once:  git update-index --chmod=+x build.sh)
set -o errexit

pip install -r requirements.txt

# Face-check models (yunet.onnx, sface.onnx, face_landmarker.task) go into FACE_MODEL_DIR, or ./models.
# If this fails the build stops on purpose: without the models every signup face check would fail.
python scripts/fetch_face_models.py
python manage.py face_selfcheck || true     # prints the engine check into the build log

mkdir -p models
[ -f models/yunet.onnx ] || curl -fsSL -o models/yunet.onnx https://github.com/opencv/opencv_zoo/raw/main/models/face_detection_yunet/face_detection_yunet_2023mar.onnx
[ -f models/sface.onnx ] || curl -fsSL -o models/sface.onnx https://github.com/opencv/opencv_zoo/raw/main/models/face_recognition_sface/face_recognition_sface_2021dec.onnx

python manage.py collectstatic --noinput
python manage.py migrate --noinput
python manage.py createcachetable          # rate-limit counters shared by all server processes

# First admin. Needs DJANGO_SUPERUSER_USERNAME, DJANGO_SUPERUSER_EMAIL, DJANGO_SUPERUSER_PASSWORD.
# Harmless when the admin already exists.
python manage.py createsuperuser --noinput || echo "admin not created (already exists, or the DJANGO_SUPERUSER_* variables are not set)"
