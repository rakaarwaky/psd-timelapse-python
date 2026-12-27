FROM docker.io/library/python:3.14-slim

RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg libegl1 libgl1 mesa-va-drivers \
    && rm -rf /var/lib/apt/lists/*
COPY --from=ghcr.io/astral-sh/uv:latest /uv /usr/local/bin/uv
WORKDIR /opt/psd-timelapse
COPY pyproject.toml uv.lock ./
COPY modules/ modules/
COPY assets/ assets/
RUN uv sync --locked --no-dev --no-editable \
    && cp -a assets /opt/psd-timelapse/.venv/lib/python3.14/site-packages/assets
ENV PATH="/opt/psd-timelapse/.venv/bin:$PATH" \
    PYTHONUNBUFFERED=1
ENTRYPOINT ["psd-timelapse"]
