FROM python:3.12-slim

WORKDIR /app
# libatomic1 is needed by Playwright's Node driver (used even for CDP-only mode).
RUN apt-get update && apt-get install -y --no-install-recommends libatomic1 ffmpeg \
    && rm -rf /var/lib/apt/lists/*
COPY setup.py ./
RUN pip install --no-cache-dir . playwright
COPY . .

# JS-page rendering is delegated to a Lightpanda CDP sidecar (see compose), so no
# browser is bundled here — only the Playwright client to drive it over CDP.
ENV ENABLE_BROWSER=1
ENV LIGHTPANDA_CDP=ws://lightpanda:9222

# Memory DB lives here; mount a volume to persist across container restarts.
ENV MEMORY_DB_PATH=/data/unmei_memory.db
VOLUME ["/data"]

CMD ["python", "main.py"]
