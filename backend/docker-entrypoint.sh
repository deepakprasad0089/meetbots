#!/bin/sh
set -e

mkdir -p /data/google-profiles
rm -f /tmp/.X99-lock

mkdir -p /tmp/pulse
chown pulse:pulse /tmp/pulse
pulseaudio --system --daemonize=yes --exit-idle-time=-1 --disallow-exit \
  --load="module-native-protocol-unix auth-anonymous=1 socket=/tmp/pulse/native" \
  --load="module-null-sink sink_name=meetbot_speakers" \
  --load="module-null-sink sink_name=meetbot_tts" \
  --load="module-remap-source master=meetbot_tts.monitor source_name=meetbot_virtual_mic source_properties=device.description=MeetBots_Virtual_Microphone"
export PULSE_SERVER=unix:/tmp/pulse/native
for attempt in $(seq 1 30); do
  if pactl info >/dev/null 2>&1; then break; fi
  sleep 1
done
pactl set-default-sink meetbot_speakers
pactl set-default-source meetbot_virtual_mic

Xvfb :99 -screen 0 1280x800x24 &
x11vnc -display :99 -forever -shared -nopw -localhost -rfbport 5900 &
/usr/share/novnc/utils/novnc_proxy --listen 6080 --vnc localhost:5900 &

exec uvicorn app.main:app --host 0.0.0.0 --port 8000
