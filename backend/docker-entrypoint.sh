#!/bin/sh
set -e

mkdir -p /data/google-profiles
rm -f /tmp/.X99-lock

Xvfb :99 -screen 0 1280x800x24 &
x11vnc -display :99 -forever -shared -nopw -localhost -rfbport 5900 &
/usr/share/novnc/utils/novnc_proxy --listen 6080 --vnc localhost:5900 &

exec uvicorn app.main:app --host 0.0.0.0 --port 8000
