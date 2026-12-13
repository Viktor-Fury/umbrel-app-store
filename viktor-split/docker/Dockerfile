# Split's runtime: the stock Python image plus Tesseract OCR for reading order screenshots.
# The app code itself is not in the image; it ships in hooks/web and is mounted at /app.
FROM python:3.13-alpine@sha256:b47659d21a60135f52f162f9a9234784dcef99bdbaf6cd57c8486bfd0eddb29d

RUN apk add --no-cache \
      tesseract-ocr \
      tesseract-ocr-data-eng \
      tesseract-ocr-data-deu \
      tesseract-ocr-data-dan \
 && tesseract --version && tesseract --list-langs

LABEL org.opencontainers.image.source="https://github.com/Viktor-Fury/umbrel-app-store" \
      org.opencontainers.image.description="Split runtime: Python 3.13 + Tesseract (eng, deu, dan)" \
      org.opencontainers.image.licenses="MIT"
