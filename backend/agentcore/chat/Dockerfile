FROM ghcr.io/astral-sh/uv:0.8.17@sha256:e4644cb5bd56fdc2c5ea3ee0525d9d21eed1603bccd6a21f887a938be7e85be1 AS uv
FROM cgr.dev/chainguard/wolfi-base:latest@sha256:0832f44406b8c9adac5783a829e2cae1daa7a7f32f56e61135f13151995385fc AS python

# Discard the linker's machine-specific auxiliary cache after installation.
RUN apk add --no-cache python-3.14=3.14.11_git20261216-r0 \
    && rm -f /var/cache/ldconfig/aux-cache

FROM python AS builder
COPY --from=uv /uv /usr/local/bin/uv
WORKDIR /app
COPY pyproject.toml uv.lock ./
RUN uv sync --locked --no-dev --no-install-project --no-cache --no-python-downloads

FROM python
# Normalize the locked runtime account's password-age field after adduser writes the current day.
RUN addgroup -g 10001 runtime \
    && adduser -D -H -u 10001 -G runtime runtime \
    && sed -i -E 's/^runtime:([^:]*):[0-9]+:/runtime:\1:0:/' /etc/shadow \
    && awk -F: '$1 == "runtime" && $2 ~ /^[!*]/ && $3 == "0" { found = 1 } END { exit !found }' /etc/shadow
WORKDIR /app
COPY --from=builder /app/.venv /app/.venv
COPY src/ ./src/
ENV PATH="/app/.venv/bin:$PATH" PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
USER 10001:10001
EXPOSE 8080
HEALTHCHECK --interval=30s --timeout=3s CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8080/ping', timeout=2).close()"]
CMD ["opentelemetry-instrument", "uvicorn", "main:app", "--app-dir", "src", "--host", "0.0.0.0", "--port", "8080", "--no-access-log"]
