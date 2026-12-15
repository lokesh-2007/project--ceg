# Pi Vaani application image.
# Build:  docker build -t pivaan:<version> .
# Run:    see docs/DEPLOYMENT.md. Configuration comes from the environment; no secrets are baked in.

FROM python:3.12-slim-bookworm AS build
ENV PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1
WORKDIR /build
COPY requirements.lock .
RUN pip install --prefix=/install -r requirements.lock

FROM python:3.12-slim-bookworm
LABEL org.opencontainers.image.title="pivaan" \
      org.opencontainers.image.description="Pi Vaani resolution and compliance layer" \
      org.opencontainers.image.source="https://example.invalid/pivaan"

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIVAAN_ENV=production \
    PIVAAN_SIMULATOR=0 \
    PIVAAN_CLOCK=system \
    PIVAAN_SWEEP_SECONDS=30 \
    PIVAAN_LOG_LEVEL=INFO
COPY --from=build /install /usr/local
WORKDIR /app
COPY pivaan ./pivaan
COPY scripts ./scripts
COPY ops ./ops
COPY docs ./docs

RUN useradd --system --uid 10001 --no-create-home app && chown -R root:root /app && chmod -R a+rX /app
USER 10001:10001
EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=3s --start-period=20s --retries=3 \
  CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/api/ready', timeout=2).status == 200 else 1)"

# One worker: the sweeper runs in-process. Replicas are safe (leases) but run one until staging proves it.
CMD ["uvicorn", "pivaan.api:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "1", \
     "--proxy-headers", "--forwarded-allow-ips", "*", "--no-server-header"]
