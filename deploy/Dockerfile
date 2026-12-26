# ---- Stage 1: build the Vite/TypeScript frontend ------------------------------------------
FROM node:22-alpine AS frontend-build
WORKDIR /frontend
# 跨系统切换绝对地址（compose 传入 http://<host>；默认值为本地六进程入口）。
ARG VITE_AAM_URL=http://aam.localhost:8181
ARG VITE_DEV_RELEASE_URL=http://dev.localhost:8182
ARG VITE_AUDIT_URL=http://audit.localhost:8183
ARG VITE_INFRA_URL=http://infra.localhost:8184
ARG VITE_OBS_URL=http://obs.localhost:8185
ARG VITE_ITSM_URL=http://itsm.localhost:8186
ENV VITE_AAM_URL=${VITE_AAM_URL} \
    VITE_DEV_RELEASE_URL=${VITE_DEV_RELEASE_URL} \
    VITE_AUDIT_URL=${VITE_AUDIT_URL} \
    VITE_INFRA_URL=${VITE_INFRA_URL} \
    VITE_OBS_URL=${VITE_OBS_URL} \
    VITE_ITSM_URL=${VITE_ITSM_URL}
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY frontend/ ./
# 一次构建 6 个独立应用：dist/aam、dist/dev-release、dist/release-audit、dist/infra、dist/obs、dist/itsm。
RUN npm run build

# ---- Stage 2: build Python wheels (keeps compilers out of the runtime image) --------------
FROM python:3.11-slim-bookworm AS python-build
ENV PIP_NO_CACHE_DIR=1
WORKDIR /build
RUN apt-get update \
    && apt-get install -y --no-install-recommends gcc libffi-dev \
    && rm -rf /var/lib/apt/lists/*
COPY requirements.txt .
RUN pip wheel --wheel-dir /wheels -r requirements.txt

# ---- Stage 3: minimal non-root runtime ----------------------------------------------------
FROM python:3.11-slim-bookworm AS runtime
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1
WORKDIR /app

RUN apt-get update \
    && apt-get install -y --no-install-recommends curl ca-certificates gnupg \
    && install -d /usr/share/postgresql-common/pgdg \
    && curl -fsSL https://www.postgresql.org/media/keys/ACCC4CF8.asc -o /usr/share/postgresql-common/pgdg/accc4cf8.asc \
    && echo "deb [signed-by=/usr/share/postgresql-common/pgdg/accc4cf8.asc] http://apt.postgresql.org/pub/repos/apt bookworm-pgdg main" > /etc/apt/sources.list.d/pgdg.list \
    && apt-get update \
    && apt-get install -y --no-install-recommends postgresql-client-16 \
    && rm -rf /var/lib/apt/lists/* \
    && groupadd --gid 10001 aether \
    && useradd --uid 10001 --gid aether --create-home --shell /usr/sbin/nologin aether

COPY --from=python-build /wheels /wheels
COPY requirements.txt .
RUN pip install --no-cache-dir --no-index --find-links=/wheels -r requirements.txt \
    && rm -rf /wheels

COPY --chown=aether:aether backend ./backend
COPY --chown=aether:aether deploy/schedule_healthcheck.py ./deploy/schedule_healthcheck.py
COPY --chown=aether:aether deploy/prod/backup ./deploy/prod/backup
COPY --chown=aether:aether deploy/ci_verify_rendered.py ./deploy/ci_verify_rendered.py
# 运行镜像按子系统分别托管：/app/frontend/<app>/（compose 通过 OPS_FRONTEND_DIST 指定）。
COPY --from=frontend-build --chown=aether:aether /frontend/dist ./frontend
RUN mkdir -p /app/data && chown -R aether:aether /app

USER aether
EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health/ready', timeout=3)"

# Trust X-Forwarded-* only from explicitly configured proxies. Default: loopback only,
# so a directly exposed container port cannot spoof the audited client IP via X-Forwarded-For.
CMD ["sh", "-c", "exec uvicorn backend.main:app --host 0.0.0.0 --port 8000 --proxy-headers --forwarded-allow-ips \"${OPS_FORWARDED_ALLOW_IPS:-127.0.0.1}\""]
