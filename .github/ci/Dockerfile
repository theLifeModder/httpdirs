FROM python:3.12-slim-bookworm
RUN apt-get update && apt-get install -y --no-install-recommends \
    ca-certificates curl openjdk-17-jre-headless libpulse0 libx11-6 libnss3 \
    libnspr4 libpng16-16 libexpat1 libdrm2 libxcb1 libxi6 libxext6 libdbus-1-3 \
    libxkbfile1 libgl1 libxkbcommon0 libxcb-cursor0 libvulkan1 \
    && rm -rf /var/lib/apt/lists/*
RUN python -m pip install --no-cache-dir setuptools wheel build twine pytest pytest-cov 'click>=8,<9'
WORKDIR /project
