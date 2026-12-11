FROM mcr.microsoft.com/playwright/python:v1.64.0-noble

RUN apt-get update && apt-get install -y --no-install-recommends \
    python3-venv xvfb x11vnc novnc websockify pulseaudio pulseaudio-utils \
    ca-certificates curl gnupg \
    && curl -fsSL https://dl.google.com/linux/linux_signing_key.pub -o /tmp/google-linux-signing-key.pub \
    && gpg --dearmor --batch --yes -o /usr/share/keyrings/google-chrome.gpg /tmp/google-linux-signing-key.pub \
    && echo "deb [arch=amd64 signed-by=/usr/share/keyrings/google-chrome.gpg] https://dl.google.com/linux/chrome/deb/ stable main" > /etc/apt/sources.list.d/google-chrome.list \
    && apt-get update && apt-get install -y --no-install-recommends google-chrome-stable \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app/backend

RUN python3 -m venv /opt/venv
ENV PATH="/opt/venv/bin:$PATH"

COPY requirements.txt .
RUN python -m pip install --no-cache-dir -r requirements.txt

COPY app ./app

ENV PYTHONUNBUFFERED=1 \
    MR_BOT_PROFILES_DIR=/data/google-profiles \
    MR_BROWSER_CHANNEL=chrome \
    MR_HEADLESS=0 \
    DISPLAY=:99

COPY docker-entrypoint.sh /usr/local/bin/backend-entrypoint.sh
RUN chmod +x /usr/local/bin/backend-entrypoint.sh

EXPOSE 8000 6080

CMD ["backend-entrypoint.sh"]
