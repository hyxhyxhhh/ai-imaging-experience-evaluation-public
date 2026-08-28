FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PATH=/app/.venv/bin:$PATH \
    PORT=8080

WORKDIR /app

RUN groupadd --system --gid 10001 imaging-ai \
    && useradd --system --uid 10001 --gid imaging-ai --home-dir /app imaging-ai \
    && pip install --no-cache-dir uv==0.11.32

COPY pyproject.toml uv.lock README.md ./
RUN uv sync --frozen --no-dev

COPY apps ./apps
COPY src ./src
COPY scripts ./scripts
COPY mysql_runtime ./mysql_runtime
COPY main.py ./main.py

RUN chown -R 10001:10001 /app
USER 10001:10001

EXPOSE 8080

HEALTHCHECK --interval=15s --timeout=3s --start-period=30s --retries=3 \
  CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8080/actuator/health/readiness', timeout=2).read()"]

CMD ["python", "main.py"]
