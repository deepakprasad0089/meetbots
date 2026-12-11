
from dotenv import load_dotenv
load_dotenv()

import os
import asyncio
from google import genai
from google.genai import types

async def main():
    client = genai.Client(
        api_key=os.environ["GOOGLE_API_KEY"],
         http_options=types.HttpOptions(
        api_version="v1beta"
    )
    )

    config = types.LiveConnectConfig(
        response_modalities=["TEXT"],
        input_audio_transcription=types.AudioTranscriptionConfig()
    )

    print("Connecting to Gemini...")

    async with client.aio.live.connect(
        model="gemini-3.5-transcribe-live",
        config=config
    ) as session:
        print("Gemini Live connected successfully!")

asyncio.run(main())
