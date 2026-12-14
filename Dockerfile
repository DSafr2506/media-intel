FROM node:22-bookworm-slim AS frontend
WORKDIR /src/frontend
COPY frontend/package*.json ./
RUN npm ci
COPY frontend/ ./
RUN npm run build

FROM python:3.12-slim-bookworm
LABEL org.opencontainers.image.source="https://github.com/DSafr2506/media-intel"
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
WORKDIR /app
COPY backend/requirements.lock backend/requirements.lock
RUN pip install --no-cache-dir -r backend/requirements.lock && useradd --uid 10001 --create-home mediaintel
ENV PLAYWRIGHT_BROWSERS_PATH=/opt/browsers
RUN python -m playwright install --with-deps --only-shell chromium
COPY backend/ backend/
COPY --from=frontend /src/frontend/dist frontend/dist
COPY frontend/src/data frontend/src/data
COPY apps/mac-calendar/ apps/mac-calendar/
USER mediaintel
EXPOSE 8000
CMD ["python", "-m", "uvicorn", "backend.service.api:app", "--host", "0.0.0.0", "--port", "8000", "--no-access-log", "--proxy-headers", "--forwarded-allow-ips", "*"]
