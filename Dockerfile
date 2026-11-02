# Stage 1: build the React dashboard
FROM node:24-slim AS web
WORKDIR /web
COPY web/package.json web/package-lock.json ./
RUN npm ci
COPY web/ ./
RUN npm run build

# Stage 2: API + scraper runtime
FROM python:3.13-slim
ENV PYTHONUNBUFFERED=1 PLAYWRIGHT_BROWSERS_PATH=/ms-playwright
WORKDIR /app/pipeline
COPY pipeline/requirements.txt ./
# xvfb/x11vnc/novnc: only for the one-time headed login (`docker compose run login`)
RUN pip install --no-cache-dir -r requirements.txt \
 && playwright install --with-deps chromium \
 && apt-get update && apt-get install -y --no-install-recommends xvfb x11vnc novnc websockify \
 && apt-get clean && rm -rf /var/lib/apt/lists/*
COPY pipeline/ ./
COPY --from=web /web/dist /app/web/dist
EXPOSE 8000
CMD ["uvicorn", "api:app", "--host", "0.0.0.0", "--port", "8000"]
