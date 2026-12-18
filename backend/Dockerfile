FROM public.ecr.aws/docker/library/python:3.15-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

RUN apt-get update && apt-get install -y --no-install-recommends curl \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY requirements.txt .
RUN pip install -r requirements.txt

# CA bundle of Amazon RDS (https://truststore.pki.rds.amazonaws.com/global/global-bundle.pem, kept in the repo: the
# build may run behind a TLS-inspecting proxy). DATABASE_URL=...?sslmode=verify-full&sslrootcert=/app/certs/rds-global-bundle.pem
COPY certs ./certs

COPY app ./app
RUN useradd -m -s /bin/false -u 1000 tagrail && mkdir -p /app/data && chown -R tagrail:tagrail /app
USER tagrail
ENV HOME=/home/tagrail

EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=15s --retries=3 \
    CMD curl -fsS http://localhost:8000/health || exit 1

# One worker per pod; scale with replicas and set SCHEDULER_ENABLED=false on all but one.
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "1", "--proxy-headers"]
