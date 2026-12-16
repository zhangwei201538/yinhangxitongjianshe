# ---- Stage 1: build the Vite/TypeScript frontend ------------------------------------------
FROM node:22-alpine AS frontend-build
WORKDIR /frontend
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY frontend/ ./
RUN npm run build

# ---- Stage 2: build Python wheels (keeps compilers out of the runtime image) --------------
FROM python:3.11-slim AS python-build
ENV PIP_NO_CACHE_DIR=1
WORKDIR /build
RUN apt-get update \
    && apt-get install -y --no-install-recommends gcc libffi-dev \
    && rm -rf /var/lib/apt/lists/*
COPY requirements.txt .
RUN pip wheel --wheel-dir /wheels -r requirements.txt

# ---- Stage 3: minimal non-root runtime ----------------------------------------------------
FROM python:3.11-slim AS runtime
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1
WORKDIR /app

RUN apt-get update \
    && apt-get install -y --no-install-recommends curl \
    && rm -rf /var/lib/apt/lists/* \
    && groupadd --gid 10001 aether \
    && useradd --uid 10001 --gid aether --create-home --shell /usr/sbin/nologin aether

COPY --from=python-build /wheels /wheels
COPY requirements.txt .
RUN pip install --no-cache-dir --no-index --find-links=/wheels -r requirements.txt \
    && rm -rf /wheels

COPY --chown=aether:aether backend ./backend
COPY --from=frontend-build --chown=aether:aether /frontend/dist ./frontend/dist
RUN mkdir -p /app/data && chown -R aether:aether /app

USER aether
EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health/ready', timeout=3)"

# Trust X-Forwarded-* only from explicitly configured proxies. Default: loopback only,
# so a directly exposed container port cannot spoof the audited client IP via X-Forwarded-For.
CMD ["sh", "-c", "exec uvicorn backend.main:app --host 0.0.0.0 --port 8000 --proxy-headers --forwarded-allow-ips \"${OPS_FORWARDED_ALLOW_IPS:-127.0.0.1}\""]
