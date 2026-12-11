# MeetBots

**Your meetings, covered when you can't be there.**

MeetBots lets you schedule an AI agent to join a Google Meet, take notes, and bring back a transcript and summary.

## Run with Docker

You need Docker Desktop with Docker Compose. Run these commands in the folder containing `docker-compose.yml`.

1. Copy the example settings file:

   ```powershell
   Copy-Item .env.example .env
   ```

2. Set a private signing secret and add your Gemini API key to `.env`:

   ```powershell
   $secret = python -c "import secrets; print(secrets.token_urlsafe(48))"
   (Get-Content .env) -replace '^MR_SECRET=.*$', "MR_SECRET=$secret" | Set-Content .env
   ```

   Set `GOOGLE_API_KEY` in `.env` for AI answers, PDF processing, speech, and meeting summaries. For local HTTP use, set `MR_COOKIE_SECURE=0` in `.env`.

3. Build and start the app:

   ```powershell
   docker compose up --build -d
   ```

4. Open [http://localhost:5173](http://localhost:5173) and create an individual account.

To stop the app, run `docker compose down`. To follow service output, run `docker compose logs -f backend` or `docker compose logs -f frontend`.

## Architecture

MeetBots runs as Docker Compose services:

- **Frontend:** A React web app served by Nginx. Nginx also forwards app requests to the backend.
- **Backend:** A FastAPI service that manages accounts, agents, meetings, reports, and the meeting schedule. It runs the meeting browser and connects to Google Meet.
- **Knowledge service:** A private service that indexes and searches uploaded agent documents for relevant context.
- **Data storage:** SQLite stores app data. Separate Docker volumes keep the database and saved Google browser profiles between restarts.
- **AI services:** Gemini powers agent responses, document processing, transcription, speech, and meeting summaries.

The frontend is available on port `5173` by default. The backend and browser desktop are kept inside the Docker network.

## Screenshots

Add screenshots of the running app in `docs/images/` and update these paths:

<!-- Add screenshots here, for example:
![MeetBots dashboard](docs/images/dashboard.png)
![Meeting status and report](docs/images/meeting-report.png)
-->

## Features

- Create individual accounts and configure interviewer or business assistant agents.
- Schedule agents to join Google Meet calls.
- Choose whether an agent listens quietly or can speak during a meeting.
- Connect a Google account for saved browser sessions, or let the bot join as a guest when the meeting allows it.
- Upload reference PDFs for agents to use as context.
- View meeting status, transcripts, summaries, decisions, action items, and interview feedback.

## Note

- Google Meet access depends on the meeting host and admission settings. Guest access may not be allowed for every meeting.
- Google sign-in is must. Saved browser sessions can expire and may need to be reconnected.
- The database and Google browser profiles live in Docker volumes. `docker compose down` preserves them; deleting those volumes removes the stored data and sessions.
- Keep `.env` and the `google-profiles` volume private. Do not publish the backend or browser desktop ports directly to the internet.
- Run one backend replica with the current SQLite database and in-process meeting scheduler.

## License

MeetBots is licensed under the [MIT License](LICENSE).
