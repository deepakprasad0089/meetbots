# MeetBots

## Run with Docker

Run these commands from this folder, the one containing `docker-compose.yml`. Create a local environment file and set a private signing secret:

```powershell
Copy-Item .env.example .env
$secret = python -c "import secrets; print(secrets.token_urlsafe(48))"
(Get-Content .env) -replace '^MR_SECRET=.*$', "MR_SECRET=$secret" | Set-Content .env
docker compose up --build -d
```

Open `http://localhost:5173` and create an app account. Google sign-in remains optional in the dashboard. If a user connects Google, meetings try that user's saved browser session first. If they have not connected Google, Docker joins meetings as a guest. Google passwords are not stored by the app; browser session data is persisted on the server in the `google-profiles` volume.

Useful commands:

```powershell
docker compose logs -f backend
docker compose logs -f frontend
docker compose down
```

The database is stored in the `meetbots-data` Docker volume. Google browser profiles, which contain session cookies, are stored separately in `google-profiles`. Keep those volumes private and include them in protected backups. `docker compose down` preserves them; removing Docker volumes deletes the app data and saved Google sessions.

## Hosted deployment

The Compose frontend is an Nginx static host and same-origin reverse proxy. Publish the frontend service over HTTPS. Keep the backend API and noVNC port private; Compose does not publish either port on the host. Nginx forwards API calls and routes the sign-in browser through a short-lived, HTTP-only ticket issued to the currently signed-in app user. Google sign-in is serialized because the container uses one virtual desktop. Each user's saved browser profile remains separate and is selected by that user's database ID.

If hosting the static frontend elsewhere, configure that host or an edge proxy to forward `/api` to the backend on the same origin, including WebSocket upgrades for `/api/google-meet-auth/desktop/websockify`. Do not expose backend port `8000` or noVNC port `6080` directly to the internet. Terminate TLS at the public proxy. Set `MR_COOKIE_SECURE=1` for HTTPS; for local non-HTTPS development only, use `MR_COOKIE_SECURE=0` if the browser does not accept the sign-in ticket cookie.

Use one backend replica with the current SQLite database and in-process scheduler. Google sessions can expire or require MFA again; reconnect the Google account from the dashboard when that happens. Configure the app from the project-root `.env` file beside `docker-compose.yml`. Set `GOOGLE_API_KEY` there for PDF embedding/indexing, Gemini agent answers and speech, live speech-to-text, and summaries. Configure model and browser settings in the project-root `.env`; `.env.example` documents each setting and its default. `MR_STT_MODEL` selects meeting audio transcription, while `MR_TTS_MODEL` and `MR_TTS_VOICE` select the bot's spoken replies. Business Assistant meetings require an uploaded PDF; Interviewer PDFs are optional and ground questions when attached.
