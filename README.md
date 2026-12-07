# MumineenMiqats

> This is the **`public` branch**. `master` is the separate Chicago Jamaat
> miqat-list (Niyaz management) app. The two never merge, and each branch's
> `deploy.yml` deploys only itself: a separate Cloud Run service and Firestore
> database in the same GCP project (`etched-memories-app`).

A public, no-sign-in Dawoodi Bohra miqaat calendar:

- **Home**: today's Hijri date, sunrise/sunset for your city, today's miqaats,
  what's coming up, and the full Hijri year filtered by priority.
- **Calendar**: a Gregorian month grid with Hijri dates, miqaats and
  sunrise/sunset. On phones it becomes a day list.
- **Ask about Miqat**: a Gemini assistant ("When was Urs Syedna Taher
  Saifuddin in 1440H?"). Every date it gives comes from the app's own
  Hijri code, through tool calls. The model never works out dates itself.
- **Sponsors**: Etched Memories ("Powered by") and Colorful Smiles
  ("Sponsored by"). Each has a **Visit website** button and an **Ask us
  anything** chat based on knowledge an admin loads (pasted text or PDFs).
  The chat collects **leads** (name and phone or email), and the sponsor
  page also has a "Contact me" form.
- **Admin** (`/admin`, Google sign-in, `ALLOWED_EMAILS` only): load sponsor
  knowledge, work through leads (and export them as CSV), correct miqaats,
  rename priorities, and see Gemini usage.

The city is chosen by search or **📍 Near me** (browser location → nearest
city) and remembered in a cookie. City search (`geonamescache`) and
sunrise/sunset (`astral`) run fully offline.

## Mobile apps (planned)

Everything the pages show is also available from `/api/v1`, so the
Android/iOS apps need no backend work:

| Endpoint | |
|---|---|
| `GET /api/v1/today?city_id=` | today + next 3 miqaat days |
| `GET /api/v1/days/YYYY-MM-DD?priority=&city_id=` | one day |
| `GET /api/v1/years/<hijri year>?priority=&city_id=` | days with miqaats in a Hijri year |
| `GET /api/v1/months/<year>/<month>?priority=&city_id=` | every day of a Gregorian month |
| `GET /api/v1/miqaats/search?q=` · `/priorities` · `/hijri/months` | |
| `GET /api/v1/cities?q=` · `/cities/nearest?lat=&lon=` | |
| `GET /api/v1/sponsors` | |
| `POST /api/v1/ask` `{messages:[{role,text}], city_id?}` | → `{reply}` |
| `POST /api/v1/sponsors/<id>/chat` `{messages}` | → `{reply, lead_saved}` |
| `POST /api/v1/sponsors/<id>/leads` `{name, contact, interest, messages?}` | |

Chats are stateless: the client sends the conversation so far each time.
The design is defined in **`design/tokens.json`** (colours for light and
dark, type, spacing, radii, tab bar). `static/tokens.css` mirrors it, and the
apps should read the same file. The menu is the same everywhere:
**Home · Calendar · Ask**.

## Data (Firestore)

| Collection | |
|---|---|
| `priorities/{1,2,3}` | names (editable in admin) |
| `miqaats/{id}` | title, description, phase (`day`/`night`), hijri_month (0-based), hijri_day, year, priority_id |
| `sponsors/{slug}` + `knowledge/{id}` | details; chat knowledge as text (PDFs are converted to text at upload) |
| `leads/{id}` | sponsor_id, name, contact, interest, notes, source (`chat`/`form`), transcript, status |
| `ai_usage/{id}` | one record per Gemini call (feature, model, tokens) |
| `rate_limits/{id}` | chat rate-limit counters (TTL on `expires_at`) |

A **night** miqaat is listed on the day whose evening it falls on.
Lailat al-Qadr, for example, is listed on 22 Ramadaan because it is the
23rd night.

Miqaats are read through a 5-minute in-memory cache, because the data
rarely changes and the site is public.

## Gemini

- The app uses its **own** key (`GEMINI_API_KEY`, stored in Secret Manager
  as `mumineen-gemini-api-key`), never the Etched Memories keys. In the
  Cloud Console, restrict the key to the Generative Language API and set a
  budget alert.
- The key is kept on the **free tier on purpose** (no billing account), so a
  leaked key can never run up a bill - Google just refuses calls over quota.
- The model is set by `GEMINI_MODEL` (default `gemini-3.5-flash-lite`, which has
  the biggest free quota). When it
  is busy or out of quota, the app falls back to `GEMINI_FALLBACK_MODELS`
  (default `gemini-flash-latest,gemini-3.5-flash`).
- Abuse limits: `CHAT_LIMIT_PER_HOUR` per visitor per chat (default 30) and
  `CHAT_LIMIT_PER_DAY` for everyone combined (default 3000). Messages are
  capped at 1,500 characters, and only the last 16 are sent.
- Sponsor knowledge is sent with every sponsor-chat message. Admin shows its
  size, so keep it concise.

## Run locally

Windows has no Python, so run Docker from WSL. The app listens on
**http://localhost:8081**, so it can run beside the Chicago app on 8080.

```bash
DEV_LOGIN_EMAIL=admin@local.test ALLOWED_EMAILS=admin@local.test GOOGLE_CLIENT_ID= \
  docker compose -p mumineen-miqats up -d --build app
docker compose -p mumineen-miqats run --rm seed      # miqaats, priorities, sponsors
docker compose -p mumineen-miqats run --rm test      # test suite against the emulator
```

- `DEV_LOGIN_EMAIL` signs you into `/admin` without Google. It only works
  when the Firestore emulator is in use.
- Add `GEMINI_API_KEY=...` to switch on the chats.
- `GOOGLE_CLIENT_ID=` is blank on purpose: an existing `.env` belongs to the
  Chicago app, so its value is overridden here.

## Deploy

Live at https://mumineen-miqats-3857401997.us-central1.run.app (Cloud Run
service `mumineen-miqats`, us-central1, project `etched-memories-app`).
Pushing the `public` branch runs `.github/workflows/deploy.yml`. It reuses
master's repo-level GitHub variables for Workload Identity, region and
Artifact Registry, and pins everything that keeps this app separate:

- **Firestore:** the named database `mumineen-miqats` (env
  `FIRESTORE_DATABASE`). The Chicago app uses `(default)`.
- **Runtime service account:** `mumineen-miqats-runtime@` with
  `roles/datastore.user`, limited by an IAM condition to that database only.
- **Secrets (Secret Manager):** `mumineen-app-secret-key`,
  `mumineen-gemini-api-key`, `mumineen-google-client-secret`.
- **OAuth:** the Chicago app's OAuth client. Add
  `<service-url>/auth/callback` to its redirect URIs.
- **`ALLOWED_EMAILS`** is set on the service, not in the workflow:
  `gcloud run services update mumineen-miqats --region us-central1 --update-env-vars "^|^ALLOWED_EMAILS=a@x.com,b@y.com"`

Seed once with your own gcloud ADC. Re-running is safe: sponsors an admin has
edited are left alone.

```bash
docker run --rm -v $HOME/.config/gcloud:/root/.config/gcloud:ro \
  -e GOOGLE_CLOUD_PROJECT=etched-memories-app -e FIRESTORE_DATABASE=mumineen-miqats \
  <image> python scripts/seed_firestore.py
```

## Credits

Hijri conversion and miqaat data are ported from
[mumineen_calendar_js](https://github.com/mygulamali/mumineen_calendar_js) (MIT).
