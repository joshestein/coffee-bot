# syntax=docker/dockerfile:1
FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 \
    UV_PROJECT_ENVIRONMENT=/opt/venv PATH=/opt/venv/bin:$PATH \
    DB_PATH=/data/coffee.db PORT=8001
WORKDIR /app

# Dependencies first, for layer caching. uv.lock pins every version.
COPY --from=ghcr.io/astral-sh/uv:0.5.11 /uv /usr/local/bin/uv
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project --no-cache

COPY coffee ./coffee
COPY main.py ./

RUN useradd -u 10001 -m app && mkdir -p /data && chown app /data
USER app
VOLUME ["/data"]
EXPOSE 8001

HEALTHCHECK --interval=30s --timeout=3s --start-period=20s \
  CMD python -c "import urllib.request,sys; sys.exit(urllib.request.urlopen('http://127.0.0.1:8001/healthz').status != 200)"

CMD ["python", "main.py"]
