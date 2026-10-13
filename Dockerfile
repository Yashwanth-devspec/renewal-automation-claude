# Star Health Renewal Automation — hosted image.
# One container: the backend serves the dashboard and drives headless Chromium
# (Star Health portal + WhatsApp Web). Everything it writes lives in /data.

# ── 1. Build the dashboard ───────────────────────────────────
FROM node:22-slim AS dashboard
WORKDIR /app/frontend
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci
COPY frontend/ ./
RUN npm run build

# ── 2. Server: Python + Chromium ─────────────────────────────
FROM python:3.11-slim
ENV PYTHONUNBUFFERED=1 \
    DATA_DIR=/data \
    HEADLESS=1 \
    HOST=0.0.0.0 \
    PORT=8000 \
    TZ=Asia/Kolkata \
    PLAYWRIGHT_BROWSERS_PATH=/ms-playwright
WORKDIR /app
RUN apt-get update \
 && apt-get install -y --no-install-recommends tzdata procps curl fonts-noto-color-emoji age rclone \
 && rm -rf /var/lib/apt/lists/*
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt \
 && python -m playwright install --with-deps chromium
COPY . .
COPY --from=dashboard /app/frontend/dist ./frontend/dist
VOLUME /data
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s CMD curl -fs http://localhost:8000/health || exit 1
CMD ["python", "backend/main.py"]
