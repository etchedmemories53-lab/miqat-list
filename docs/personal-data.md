# Personal data (on-device) - Phase 1

Personal features (My Calendar, My Notes, Amal Reminders, Ask My Miqats) keep their data
**only in the visitor's browser**, in IndexedDB. No login, no server storage.

**Rule: no API exposes personal data.** The server has no route that accepts, stores or
returns personal events, notes, reminders or chats. `tests/test_app.py::test_personal_pages_shell_only_and_no_personal_data_endpoints`
fails if a new write endpoint appears, so adding one (e.g. encrypted sync, Phase 6) is
always a deliberate, reviewed change. Encrypted sync must only ever carry ciphertext.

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
| `sync_queue` | `++seq, table, record_id` | written only when pref `sync_enabled === true` (Phase 6); never backed up |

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
