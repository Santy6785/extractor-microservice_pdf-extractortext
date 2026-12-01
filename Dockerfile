# Base fijada por distribución. Para reproducibilidad completa, fijar también el digest:
#   docker buildx imagetools inspect python:3.11-slim-bookworm
#   FROM python:3.11-slim-bookworm@sha256:<digest>
FROM python:3.11-slim-bookworm AS base

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app

# uv fijado por versión (antes :latest, no reproducible)
COPY --from=ghcr.io/astral-sh/uv:0.13.10 /uv /bin/uv

# Usuario sin privilegios, con UID/GID fijos
RUN groupadd --system --gid 10001 app \
 && useradd --system --uid 10001 --gid app --no-create-home --home-dir /nonexistent --shell /usr/sbin/nologin app

# Parches de seguridad del SO (Debian bookworm) y del Python global de la imagen base.
# Corrige CVE-2025-6020 (libpam) y elimina GHSA de pip, setuptools, wheel y jaraco.context.
# Versiones fijadas: al actualizar la base, revisar si estos pins siguen siendo necesarios.
RUN apt-get update \
 && apt-get upgrade -y --no-install-recommends \
 && apt-get install -y --no-install-recommends curl \
 && rm -rf /var/lib/apt/lists/* \
 && uv pip install --system --no-cache \
      pip==26.2.0 setuptools==84.1.0 wheel==0.46.2 jaraco.context==6.1.0

# Copy only lock files first for caching
COPY pyproject.toml uv.lock ./

# Install dependencies in a venv without installing the project itself, sin caché de uv en la imagen
RUN uv sync --frozen --no-dev --no-install-project --no-cache

# Código de la aplicación: propiedad de root, legible pero no modificable por el usuario app
COPY app/ ./app

COPY entrypoint-consul.sh /entrypoint-consul.sh

RUN chmod 755 /entrypoint-consul.sh

# Ensure the venv is on the PATH; HOME y caché en /tmp (escribibles por el usuario app)
ENV PATH="/app/.venv/bin:$PATH" \
    HOME=/tmp \
    UV_CACHE_DIR=/tmp/uv-cache

# Señal de parada ordenada: SIGTERM permite al manejador de señales drenar
# extracciones activas antes de terminar el proceso.
STOPSIGNAL SIGTERM

USER 10001:10001

# Puerto 80 requiere CAP_NET_BIND_SERVICE para un usuario no root (ver cap_add en compose).
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "80", "--no-access-log", "--timeout-graceful-shutdown", "25"]
