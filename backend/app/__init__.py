"""Application package setup."""

from pathlib import Path

from dotenv import load_dotenv


# Load the shared project-root configuration for local runs. Docker Compose
# injects the same values into the container environment.
load_dotenv(Path(__file__).resolve().parents[2] / ".env", override=False)
