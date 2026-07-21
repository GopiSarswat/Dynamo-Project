FROM public.ecr.aws/docker/library/python:3.13-slim-bookworm@sha256:01f42367a0a94ad4bc17111776fd66e3500c1d87c15bbd6055b7371d39c124fb

RUN apt-get update && apt-get install -y --no-install-recommends \
    build-essential \
    python3-dev \
    && rm -rf /var/lib/apt/lists/*

RUN pip install --no-cache-dir --upgrade pip==25.2 setuptools==80.9.0 wheel==0.45.1

RUN pip install --no-cache-dir --prefer-binary \
    pandas==2.3.2 \
    numpy==2.3.2 \
    plotly==5.22.0 \
    pytest==8.4.1 \
    pytest-json-ctrf==0.3.5

RUN mkdir -p /app
COPY data /app/data
WORKDIR /app