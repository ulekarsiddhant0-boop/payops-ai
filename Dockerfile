FROM node:22-bookworm-slim AS web
WORKDIR /build
COPY frontend/package*.json ./
RUN npm ci --no-audit --no-fund
COPY frontend/ ./
RUN npm run build

FROM python:3.13-slim-bookworm
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
WORKDIR /app
COPY backend/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt \
    && useradd --system --create-home payops \
    && mkdir /app/.data \
    && chown payops /app/.data
COPY backend/app/ /app/backend/app/
COPY backend/migrations/ /app/backend/migrations/
COPY evaluations/results.json evaluations/v2-results.json /app/evaluations/
COPY --from=web /build/dist /app/frontend/dist
COPY scripts/start-container.sh /usr/local/bin/payops-start
USER payops
EXPOSE 8000
CMD ["sh", "/usr/local/bin/payops-start"]
