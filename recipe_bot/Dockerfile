FROM python:3.11-slim@sha256:db3ff2e1800a8581e2c48a27c3995339d47bdf046da21c7627accd3d51053a93

ENV PYTHONDONTWRITEBYTECODE=1
ENV PYTHONUNBUFFERED=1

WORKDIR /app

RUN apt-get update \
    && apt-get install -y --no-install-recommends tesseract-ocr tesseract-ocr-rus poppler-utils \
    && groupadd --gid 10001 foodbot \
    && useradd --no-create-home --shell /usr/sbin/nologin --uid 10001 --gid 10001 foodbot \
    && rm -rf /var/lib/apt/lists/*

COPY requirements-runtime.lock .
RUN pip install --no-cache-dir --require-hashes -r requirements-runtime.lock

RUN mkdir -p /app/data /app/uploads /app/backups \
    && chown -R 10001:10001 /app/data /app/uploads /app/backups

COPY --chown=10001:10001 . .

USER 10001:10001

CMD ["python", "-m", "app.main"]
