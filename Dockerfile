# --- Frontend bauen -------------------------------------------------------
FROM node:22-alpine AS frontend
WORKDIR /app/frontend
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci
COPY frontend/ ./
RUN npm run build

# --- Backend --------------------------------------------------------------
FROM python:3.12-slim
WORKDIR /app/backend
COPY backend/pyproject.toml ./
COPY backend/app ./app
RUN pip install --no-cache-dir . && pip install --no-cache-dir "psycopg[binary]"
COPY --from=frontend /app/frontend/dist /app/frontend/dist

ENV DQI_DATA_DIR=/data \
    DQI_FRONTEND_DIST=/app/frontend/dist
VOLUME ["/data"]
EXPOSE 8000
CMD ["uvicorn", "app.main:create_app", "--factory", "--host", "0.0.0.0", "--port", "8000"]
