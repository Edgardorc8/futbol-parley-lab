# Stage 1: Compilación del frontend modular V4 (React 19 + TypeScript + Vite)
FROM node:22-alpine AS frontend-builder
ARG FPL_BUILD_HASH=v4-prod
ENV FPL_BUILD_HASH=${FPL_BUILD_HASH}
WORKDIR /frontend
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY frontend/ ./
RUN npm run build

# Stage 2: Runtime ligero Python 3.12 + FastAPI + SPA compilada
FROM python:3.12-slim
WORKDIR /app
ENV TZ=America/Caracas \
    PYTHONUNBUFFERED=1
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY . .
COPY --from=frontend-builder /frontend/dist /app/frontend/dist
EXPOSE 8001
CMD ["uvicorn", "server:app", "--host", "0.0.0.0", "--port", "8001"]
