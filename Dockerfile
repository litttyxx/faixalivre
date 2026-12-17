FROM node:22-bookworm-slim
RUN apt-get update && apt-get install -y --no-install-recommends python3-venv ffmpeg ca-certificates && rm -rf /var/lib/apt/lists/*
RUN python3 -m venv /opt/onda && /opt/onda/bin/pip install --pre --no-cache-dir 'yt-dlp[default]'
ENV PATH="/opt/onda/bin:$PATH"
COPY server.py /srv/server.py
USER node
CMD ["python","/srv/server.py"]
