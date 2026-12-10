# Personal data (on-device)

Personal features (My Calendar, My Notes, Amal Reminders, Ask My Planner) keep their data
**only in the visitor's browser**, in IndexedDB. No login, no server storage of readable data.

**Rule: no API exposes personal data.** The only server routes that take personal records are
the optional sync routes, and they accept **ciphertext only** (`id`, `base_rev`, `iv`, `ct` -
any other field is rejected). The key never leaves the visitor's devices.
`tests/test_app.py::test_personal_pages_shell_only_and_no_personal_data_endpoints` pins the
complete list of write endpoints, so adding one is always a deliberate, reviewed change.
Personal routes (`/api/v1/my/`, `/api/v1/sync/`, `/api/v1/push/`) get no CORS headers,
`Cache-Control: no-store`, are `Disallow`ed in robots.txt and are left out of the public OpenAPI.

## Pieces

| File | What |
|---|---|
| `static/vendor/dexie-4.4.7.min.js` | Dexie 4.4.7 (Apache-2.0, `dexie-LICENSE.txt`), vendored - no CDN. npm sha512 verified. |
| `static/personal/db.js` | The store: `window.MMPersonal` |
| `static/personal/my.js` | The `/my/` page (status, counts, backup, restore, delete) |
| `static/personal/sw.js` | Service worker served at `/my/sw.js`, scope `/my/` only: offline for personal pages |
| `templates/my/index.html` | `/my/` page (noindex; `Disallow: /my/` in robots.txt) |
| `tests_browser/test_personal_store.py` | Chromium tests (see below) |

## Database

IndexedDB database **`mumineen-miqats-personal`**, separate from everything else.

| Table | Indexes | Notes |
|---|---|---|
| `personal_events` | `id, category, calendar_type, updated_at` | |
| `personal_notes` | `id, *tags, updated_at` | multi-entry tag index |
| `reminders` | `id, rule_type, updated_at` | |
| `chat_sessions` | `id, updated_at` | |
| `chat_messages` | `id, session_id, created_at` | |
| `user_preferences` | `id, updated_at` | `id` is the preference key; use `getPref`/`setPref` |
| `sync_queue` | `++seq, table, record_id` | written only when pref `sync_enabled === true`; never backed up |
| `calendar_cache` (v2) | `id` | device copy of the Misri month table (`id: "misri"`), refreshed weekly; not synced or backed up |
| `notification_log` (v2) | `id, sent_at` | one row per notification shown (key `reminder-id\|date` or `ev\|id\|occurrence\|n`) - stops duplicates across tabs and the service worker |
| `sync_meta` (v2) | `id` | sync state (`state`: key + device pass only as `sealed`), the non-extractable `device_key`, per-record server revisions (`rev:<id>`), `last_off`; never synced or backed up |

Every record: `id` (UUID v4), `created_at`, `updated_at` (ISO UTC), `deleted_at` (null or ISO -
soft delete), `version` (starts at 1, +1 on every change). Callers can't set these.
Max 1 MB per record.

### Schema changes (migrations)

Append a step to `SCHEMA` in `db.js` - never edit an old one:

```js
{ version: 2,
  stores: { ...full table list..., personal_notes: "id, *tags, updated_at, pinned" },
  upgrade: tx => tx.table("personal_notes").toCollection().modify(r => { r.pinned = 0; }) }
```

Bump `CACHE` in `sw.js` when the personal pages' files change shape.

## `MMPersonal` API (browser only)

`const S = MMPersonal.store();` then (all return promises):

- `create(table, fields)`, `get(table, id, {includeDeleted})`, `list(table, {includeDeleted, onlyDeleted})`
- `update(table, id, patch)`, `remove(table, id)` (soft), `restore(table, id)`, `purgeDeleted(days=30)`
- `getPref(key, fallback)`, `setPref(key, value)`
- `counts()`, `exportBackup()`, `importBackup(obj, {mode: "merge"|"replace"})`, `importBackupFile(file, opts)`
- `clearAll()`
- `MMPersonal.storageInfo()`, `MMPersonal.requestPersistence()`, `MMPersonal.validateBackup(obj)`, `MMPersonal.openStore(name, schema)`

Errors are `PersonalStoreError` with `code`: `quota`, `unavailable`, `version`, `closed`,
`not_found`, `too_large`, `invalid`, `invalid_backup`, `table`, `unknown` and a message
fit to show people.

### Backup format

```json
{"format": "mumineen-miqats-personal-backup", "schema_version": 1, "exported_at": "...",
 "tables": {"personal_events": [...], "personal_notes": [...], ...}}
```

Includes soft-deleted records (exact restore). **Not encrypted** - the page says so.
Merge: newer copy wins (higher `version`, then later `updated_at`). Replace: device = backup.
Validated before anything is written (format, version not newer than this app, known
tables, UUIDs, dates, size).

## Tests

```sh
# server (in the normal suite)
docker compose -p mumineen-miqats run --rm test
# browser - needs the app running on :8081 (secure origin for service workers)
docker run --rm --network host -v "$PWD:/w" -w /w mcr.microsoft.com/playwright/python:v1.49.0-noble \
  sh -c "pip install -q pytest playwright==1.49.0 && python -m pytest -q tests_browser"
```

Browser tests cover CRUD + metadata, every table, reload / second tab persistence, backup
merge/replace/validation, UI download/restore/clear, a v1 -> v2 migration, sync queue
staying empty while sync is off, blocked storage, offline after first visit, and that no
request to the server ever contains personal data.

## Security notes

- Data at rest on the device is not encrypted by the app (same as other web apps' storage);
  it relies on the device lock. "Delete all my personal data" is there for shared phones.
- Anyone who can run script on this origin could read it, so personal values must always be
  rendered with `textContent`, never `innerHTML`; the site loads no third-party scripts.
- Backups are plain JSON; the page warns people to keep them private.
- Browsers may clear site data under storage pressure; the page offers "Protect my data"
  (`navigator.storage.persist()`) and backups.


---

# Phases 2-9

## Pages

`/my/` (overview), `/my/calendar`, `/my/notes`, `/my/reminders`, `/my/ask`, `/my/settings` -
all `noindex`, all rendered as empty shells; the page scripts fill them from IndexedDB.
Base nav gets a "My" tab. The service worker (`mm-personal-v2`) precaches every page and
script, so they all work offline after one visit.

| Script | What |
|---|---|
| `static/personal/cal.js` (`MMCal`) | Dates, time zones (Intl), Misri table (`/api/v1/misri/months`, cached on the device), Gregorian + Misri recurrence |
| `static/personal/reminders.js` (`MMReminders`) | Reminder rules, five-Tuesday Sadaqa, event reminders, due/dedupe, push wake times |
| `static/personal/sync.js` (`MMSync`) | Encryption, sync, devices, QR pairing |
| `static/personal/assistant.js` (`MMAssistant`) | Ask My Planner planner, whitelisted tools, action proposals |
| `static/personal/common.js` (`MMMy`, `MMPush`) | Shared page helpers, reminder checks every 60 s, background sync, push |
| `calendar.js`, `notes.js`, `reminders-ui.js`, `ask.js`, `settings.js` | One per page |
| `static/plugins.js` (`MMPlugins`) | Sponsored suggestion cards (public Ask chat and My Ask) |
| `static/vendor/qrcode-generator-2.0.4.js` | MIT, vendored, npm sha512 verified |

## Calendar and recurrence

Events: `{title, category, calendar_type: "gregorian"|"misri", date, misri: {year, month, day},
recurrence: {freq: none|yearly|monthly|weekly|daily|custom, interval, unit, until}, reminder:
{enabled, days_before: [n...], time}, notes}`. Gregorian: Feb 29 falls on Feb 28 in non-leap
years; the 31st falls on the month's last day. Misri events repeat on the Misri date (day 30 ->
29 in a 29-day month) using **this site's own Misri table** - never an outside calendar.

## Amal reminders

Rules live in `MMReminders.RULES` (adding a type = one entry): `friday_nails`,
`five_tuesday_sadaqa`, `weekly`, `daily`, `misri_monthly`. The two built-ins exist on every
device with fixed ids (`00000000-0000-4000-8000-00000000000{1,2}`) so sync merges them, and
start **off**.

**Five-Tuesday Sadaqa:** counts Tuesdays inside each *Misri* month from the app's table. Exactly
five -> a reminder on **all five** Tuesdays; four -> none. A table correction (version change)
recalculates everything. Time is the reminder's time in its zone (device zone by default).

Duplicates: every notification has a key; `claimNotification` records it in
`notification_log` atomically, so pages, tabs and the service worker never show one twice.
Missed reminders are caught up for 6 hours.

## Ask My Planner

- AI is **off by default** (pref `ai_personal`). Off: a keyword planner on the device; answers are
  built on the device; nothing is sent.
- On (opt-in with a warning): `POST /api/v1/my/plan` gets **only the question** (+ recent chat
  text) and returns which tools to run; tools run on the device; `POST /api/v1/my/answer` gets the
  question plus **only the matching excerpts** (max 12k chars). Nothing is stored server-side.
- Tools are whitelisted (`get_upcoming_events`, `search_personal_notes`, `get_reminders`, ...);
  unknown tools return "not allowed".
- Changes (`add_event`, `update_event`, `delete_event`, `set_event_reminder`, `update_reminder`,
  `add_note`) are only ever **proposed**: a confirm card shows exactly what will change; nothing is
  written until the person presses Confirm.
- Public/official questions go to the public Ask chat.

## Sponsored suggestions (plugins)

`plugins.py`: each sponsor has suggestions `{id, topics, message, cta}` (defaults for Etched
Memories, Colorful Smiles, Minuteman Press until an admin saves their own at Admin -> Sponsors ->
Chat suggestions). After a public Ask answer, **code** (not the AI) matches topics in the question
+ answer and attaches at most one card, labelled "Sponsored". In My Ask the matching runs on the
device against `GET /api/v1/plugins`, so personal text never leaves it; only an anonymous
"card shown"/"clicked" counter is sent. Admin Traffic shows "Chat cards shown" / "Chat card clicks".

## Encrypted sync (optional)

- Turning it on creates a random AES-256-GCM key on the device. At rest it is never plain text: the key and the
  device pass are sealed (AES-GCM) with a per-device **non-extractable** WebCrypto key (`sync_meta/device_key`), which
  the browser lets the page use but never export. In use the sync key is a non-extractable CryptoKey; only approving
  a new device unseals the raw bytes, to seal them for that device. Older plain records are sealed on first read.
  Turning sync off deletes both. This stops copying the key out of storage, dev tools or profile dumps; it can't stop
  code running live on the page, which could use the key (and read the notes) anyway.
- Each record is encrypted with
  the record id as additional data (a ciphertext can't be moved to another id). Preference ids are
  hashed to UUIDs. Local-only prefs (`sync_enabled`, `ai_personal`, push choices) are never synced - AI consent is given per device.
- Server: Firestore `sync_profiles/{pid}` (`rev`, `records`, `last_activity`),
  `.../devices/{did}` (`name`, `token_hash`, `revoked_at`), `.../records/{id}` (`rev`, `iv`, `ct`,
  `size`, `device_id`). Device tokens are stored hashed. Limits: 10 devices, 20,000 records, 900k
  chars per record, 100 per push.
- Conflicts: a push carries the `base_rev` it was edited from; a mismatch returns the server copy;
  the device keeps the newer edit (higher `version`, then later `updated_at`) and resends if it won.
- Revoking a device makes its next call fail with 401 `revoked`; that device turns sync off and
  says so. Its own copy of the data stays on it.
- "Turn off everywhere" deletes the profile and all its records.

### QR pairing

The new device scans a QR (`/my/settings#pair=XXXX-XXXX`) or types the code. Key handover:
ECDH P-256 -> HKDF-SHA-256 (salt = pairing id, info `mumineen-miqats-pair-v1`) -> AES-GCM wraps
the sync key. Both screens show the same 6-digit number; the person approves on the old device.
Codes are 8 characters, single use, expire in 10 minutes; joins are rate-limited
(`PAIR_JOINS_PER_HOUR`, default 10/IP); 5 wrong claim secrets cancel a pairing. Firestore
`sync_pairings/{id}` holds only hashes, public keys, the wrapped key and expiry, and is deleted
when claimed or by the 5-minute task.

## Push notifications (optional)

- Firestore `push_subs/{hash of endpoint}`: endpoint, keys, token hash, time zone, topics
  (`miqaat`, `announcements`), miqaat hour, **wake times only** (max 60, 35 days), failure count.
- A personal reminder push is a **"wake" with no text**. The service worker reads the reminders
  on the device, shows what is due, and logs it (no duplicates with open pages).
- Miqaat and announcement pushes carry public text only. `push_log`, `push_announcements` record sends.
- Admin -> Notifications: subscriber counts, send an announcement, run the worker now.
- `POST /tasks/notify` (header `X-Task-Token`) sends due pushes and purges expired pairings;
  dead subscriptions (404/410) are removed.

## New APIs

| Route | Auth | Purpose |
|---|---|---|
| `GET /api/v1/misri/months?from&to` | public | Misri month table (max 60 years, `version` hash), cached 1 day |
| `GET /api/v1/plugins` | public | Sponsor suggestion catalogue (public text) |
| `POST /api/v1/my/plan`, `/api/v1/my/answer` | none, rate-limited | AI planner / answer (503 `ai_off` without a key) |
| `POST /api/v1/sync/profiles`, `DELETE /api/v1/sync/profiles/me` | device token | create / delete a sync profile |
| `GET /api/v1/sync/devices`, `DELETE /api/v1/sync/devices/<id>` | device token | list / revoke |
| `POST /api/v1/sync/push`, `GET /api/v1/sync/pull?since=` | device token | ciphertext up / down |
| `POST /api/v1/sync/pairings`, `GET|DELETE /api/v1/sync/pairings/<id>`, `POST .../approve` | device token | old device's side of pairing |
| `POST /api/v1/sync/pair/join`, `/api/v1/sync/pair/claim` | code + secret | new device's side |
| `GET /api/v1/push/config`, `POST /api/v1/push/subscriptions`, `PUT|DELETE .../<sid>` | sub token | push |
| `POST /tasks/notify` | `X-Task-Token` | scheduler |
| `POST /admin/sponsors/<id>/suggestions`, `GET|POST /admin/notifications`, `POST /admin/notifications/run` | admin | admin |

## Production setup (done 2026-12-10, project etched-memories-app)

1. VAPID key pair (P-256). Private half: Secret Manager `mumineen-vapid-private-key`; public half:
   `VAPID_PUBLIC_KEY` in `deploy.yml`. Task token: secret `mumineen-task-token`. Both secrets are
   readable only by `mumineen-miqats-runtime@`. Changing the VAPID pair breaks every existing push
   subscription (people must turn notifications on again) - don't rotate it casually.
2. `deploy.yml` maps them to `VAPID_PUBLIC_KEY`, `VAPID_PRIVATE_KEY`, `TASK_TOKEN`.
3. Cloud Scheduler job `mumineen-miqats-notify` (us-central1, `*/5 * * * *` UTC): `POST
   https://mumineen-miqats-3857401997.us-central1.run.app/tasks/notify` with header `X-Task-Token`.
   Created **paused**; resume it after the first deploy that includes `/tasks/notify`:
   `gcloud scheduler jobs resume mumineen-miqats-notify --location=us-central1 --project=etched-memories-app`
   To rotate the token: add a new secret version, redeploy, then
   `gcloud scheduler jobs update http mumineen-miqats-notify --location=us-central1 --update-headers=X-Task-Token=<new>`.
4. Optional: Firestore TTL policy on `sync_pairings.expires_at` (the task already purges them).
5. No migration: new collections are created on first use.

## Tests

`tests/test_personal_api.py` (server, 25 tests) and `tests_browser/test_personal_features.py`
(Chromium, 22 tests): every five-Tuesday case (4 vs 5, first/last day Tuesday, crossing Gregorian
months, only-the-fifth window, correction, Kolkata vs Chicago, duplicates), Gregorian and Misri
recurrence, event reminders, calendar/notes/reminders UI, assistant whitelisting and
confirm-before-save, no personal data in any request, encryption tamper checks, pairing + sync +
conflict + revocation, the pairing UI end to end, and offline use. The browser suite makes many
requests from one IP, so run the app with `RATE_LIMIT_PER_MIN=100000` for it.

## Security notes (Phases 2-9)

- A revoked device keeps the data and key it already had; revoking only stops future sync.
- Push wake times reveal *when* someone has reminders (not what). Endpoints are hashed ids.
- With AI on, the question and matching excerpts go to Google Gemini (free tier) - opt-in, with
  a warning; off by default.
- The pairing code is the only thing an attacker could race; it is single use, short-lived,
  rate-limited, and the person compares the 6-digit number before approving.
- Losing every device means losing the key: the server can't recover data (by design).
