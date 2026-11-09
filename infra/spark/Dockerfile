# Spark for the BMTC pipeline (Phase 3 PRD D1): runs in Linux, so Windows needs no winutils.exe.
#
# Python 3.12 matches the host (the project code uses 3.11+ features), Java 17 is what PySpark 4 needs,
# and libgomp1 is needed by LightGBM. The project folder is mounted at /app when the container runs,
# so editing code does not need a rebuild. Rebuild only when infra/spark/requirements.txt changes:
#     docker compose build spark
FROM python:3.12-slim-bookworm

RUN apt-get update \
    && apt-get install -y --no-install-recommends openjdk-17-jre-headless libgomp1 procps \
    && rm -rf /var/lib/apt/lists/*

ENV JAVA_HOME=/usr/lib/jvm/java-17-openjdk-amd64 \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1

COPY requirements.txt /tmp/requirements.txt
RUN pip install --no-cache-dir --timeout 120 -r /tmp/requirements.txt

WORKDIR /app
