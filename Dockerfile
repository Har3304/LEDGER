# Build the web app, then run the API which also serves it. No GPU, no paid service, no credentials required.
FROM node:22-slim AS web
WORKDIR /web
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY frontend/ ./
RUN npm run build

FROM python:3.12-slim
ENV PYTHONUNBUFFERED=1 LEDGER_DATA_DIR=/data LEDGER_DATABASE_URL=sqlite:////data/ledger.db LEDGER_FRONTEND_DIST=/app/frontend/dist
WORKDIR /app/backend
COPY backend/requirements.lock ./
RUN pip install --no-cache-dir -r requirements.lock
COPY backend/ ./
COPY --from=web /web/dist /app/frontend/dist
RUN useradd -m ledger && mkdir -p /data && chown ledger /data
USER ledger
EXPOSE 8000
CMD ["python", "-m", "uvicorn", "ledger.main:app", "--host", "0.0.0.0", "--port", "8000"]
