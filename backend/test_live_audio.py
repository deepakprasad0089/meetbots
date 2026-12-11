
import time

from app.audio_recorder import WindowsAudioRecorder
from app.transcription.gemini_live import GeminiLiveTranscriber
from dotenv import load_dotenv

load_dotenv()

def on_transcript(event):
    event_type = event.get("type")
    message = event.get("text", "")

    if event_type == "final":
        print(f"\n[FINAL TRANSCRIPT] {message}")

    elif event_type == "interim":
        print(f"\r[LISTENING] {message}", end="", flush=True)

    elif event_type == "status":
        print(f"\n[STATUS] {message}")

    elif event_type == "error":
        print(f"\n[ERROR] {message}")

    elif event_type == "warning":
        print(f"\n[WARNING] {message}")


def on_audio(audio_bytes, error):
    if error:
        print(f"\n[AUDIO ERROR] {error}")
        return

    if audio_bytes:
        transcriber.submit_audio(audio_bytes)


transcriber = GeminiLiveTranscriber(
    on_transcript=on_transcript
)

recorder = WindowsAudioRecorder(
    on_audio=on_audio,
    sample_rate=16000,
    chunk_duration=0.5
)

try:
    print("Connecting to Gemini Live...")

    transcriber.start()

    print("Starting Windows audio capture...")
    recorder.start()

    print("\nSpeak into your computer's speakers.")
    input("Press ENTER to stop the test...\n")

finally:
    print("Stopping audio capture...")
    recorder.stop()

    print("Closing Gemini connection...")
    transcriber.stop()

    print("Test completed.")
