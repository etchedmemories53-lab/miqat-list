"""Browser tests for the on-device personal store (static/personal/db.js) and the /my/ page.

Runs real Chromium against a running app (default http://localhost:8081 - a secure
origin, needed for service workers and crypto.randomUUID):

    docker run --rm --network host -v "$PWD:/w" -w /w mcr.microsoft.com/playwright/python:v1.49.0-noble \
      sh -c "pip install -q pytest playwright==1.49.0 && python -m pytest -q tests_browser"

Each test gets a fresh browser context, i.e. an empty IndexedDB.
"""

import json
import os

import pytest

sync_api = pytest.importorskip("playwright.sync_api")

BASE = os.environ.get("BASE_URL", "http://localhost:8081")
MARKER = "secret-marker-7f3a9c"  # must never appear in any request to the server


@pytest.fixture()
def ctx(browser):
    c = browser.new_context(accept_downloads=True)
    yield c
    c.close()


@pytest.fixture()
def page(ctx):
    pg = ctx.new_page()
    pg.goto(BASE + "/my/")
    pg.wait_for_function("window.MMPersonal && document.querySelector('[data-state]').textContent !== 'Checking…'")
    return pg


def js(page, body, arg=None):
    """Run an async snippet with `S` = the store and `P` = MMPersonal."""
    return page.evaluate("async (arg) => { const P = window.MMPersonal; const S = P.store(); " + body + " }", arg)


def test_crud_metadata_and_soft_delete(page):
    rec = js(page, "return await S.create('personal_notes', {title: 'Ashara 1448H', body: 'x', tags: ['ashara'], id: 'hijack', version: 99});")
    assert len(rec["id"]) == 36 and rec["id"] != "hijack" and rec["version"] == 1 and rec["deleted_at"] is None
    assert rec["created_at"] == rec["updated_at"]

    upd = js(page, "return await S.update('personal_notes', arg, {body: 'reflections', version: 1000});", rec["id"])
    assert upd["version"] == 2 and upd["body"] == "reflections" and upd["updated_at"] >= rec["updated_at"] and upd["title"] == "Ashara 1448H"

    js(page, "await S.remove('personal_notes', arg);", rec["id"])
    assert js(page, "return await S.get('personal_notes', arg);", rec["id"]) is None
    assert js(page, "return (await S.list('personal_notes')).length;") == 0
    deleted = js(page, "return await S.get('personal_notes', arg, {includeDeleted: true});", rec["id"])
    assert deleted["deleted_at"] and deleted["version"] == 3

    js(page, "await S.restore('personal_notes', arg);", rec["id"])
    assert js(page, "return (await S.list('personal_notes')).length;") == 1

    with pytest.raises(Exception, match="Unknown table"):
        js(page, "await S.create('sync_queue', {});")
    with pytest.raises(Exception, match="setPref"):
        js(page, "await S.create('user_preferences', {});")
    with pytest.raises(Exception, match="too large"):
        js(page, "await S.create('personal_notes', {body: 'x'.repeat(1100000)});")


def test_every_table_and_preferences(page):
    before = js(page, "return await S.counts();")  # reminders starts with the built-in Amal reminders
    for t in ("personal_events", "personal_notes", "reminders", "chat_sessions", "chat_messages"):
        js(page, "await S.create(arg, {title: 't'});", t)
    js(page, "await S.setPref('theme', 'dark'); await S.setPref('theme', 'light');")
    assert js(page, "return await S.getPref('theme');") == "light"
    assert js(page, "return await S.getPref('missing', 'fallback');") == "fallback"
    counts = js(page, "return await S.counts();")
    assert all(counts[t]["active"] == before[t]["active"] + 1 for t in counts)


def test_data_survives_reload_and_new_tab(ctx, page):
    js(page, "await S.create('personal_events', {title: 'Anniversary', calendar_type: 'gregorian'});")
    page.reload()
    page.wait_for_function("document.querySelector('[data-count=personal_events]')")
    assert page.locator("[data-count=personal_events]").inner_text().startswith("1")
    other = ctx.new_page()
    other.goto(BASE + "/my/")
    other.wait_for_function("document.querySelector('[data-count=personal_events]')")
    assert other.locator("[data-count=personal_events]").inner_text().startswith("1")


def test_backup_restore_merge_replace_and_validation(page):
    a = js(page, "return await S.create('personal_notes', {title: 'A'});")
    backup = js(page, "return await S.exportBackup();")
    extra = sum(len(v) for k, v in backup["tables"].items() if k != "personal_notes")  # e.g. the built-in reminders
    assert backup["format"] == "mumineen-miqats-personal-backup" and backup["schema_version"] == js(page, "return MMPersonal.SCHEMA_VERSION;")
    assert "sync_queue" not in backup["tables"] and backup["tables"]["personal_notes"][0]["title"] == "A"

    # merge: local newer copy is kept, missing records are added
    js(page, "await S.update('personal_notes', arg, {title: 'A2'});", a["id"])
    js(page, "await S.create('personal_notes', {title: 'B'});")
    stats = js(page, "return await S.importBackup(arg);", backup)
    assert stats == {"added": 0, "updated": 0, "kept": 1 + extra}
    assert js(page, "return (await S.get('personal_notes', arg)).title;", a["id"]) == "A2"

    # replace: device becomes exactly the backup
    stats = js(page, "return await S.importBackup(arg, {mode: 'replace'});", backup)
    titles = js(page, "return (await S.list('personal_notes')).map(n => n.title);")
    assert titles == ["A"] and stats["added"] == 1 + extra

    # merge after clearing brings everything back
    js(page, "await S.clearAll();")
    assert js(page, "return (await S.importBackup(arg)).added;", backup) == 1 + extra

    for broken, why in [({"format": "nope"}, "unknown file format"),
                        ({**backup, "schema_version": 99}, "newer version"),
                        ({**backup, "tables": {"evil": []}}, "unexpected section"),
                        ({**backup, "tables": {"personal_notes": [{"id": "x", "version": 1}]}}, "bad id")]:
        with pytest.raises(Exception, match=why):
            js(page, "await S.importBackup(arg);", broken)


def test_ui_backup_download_restore_and_clear(page, tmp_path):
    js(page, "await S.create('personal_notes', {title: 'From UI'});")
    page.reload()
    with page.expect_download() as dl:
        page.click("[data-backup]")
    path = tmp_path / "b.json"
    dl.value.save_as(path)
    data = json.loads(path.read_text())
    assert data["tables"]["personal_notes"][0]["title"] == "From UI"

    page.once("dialog", lambda d: d.accept())
    page.click("[data-clear]")
    page.wait_for_function("document.querySelector('[data-count=personal_notes]') && document.querySelector('[data-count=personal_notes]').textContent.startsWith('0')")

    page.set_input_files("[data-restore] input[type=file]", str(path))
    page.click("[data-restore] button[type=submit]")
    page.wait_for_function("document.querySelector('[data-ok]').textContent.startsWith('Restored')")
    assert page.locator("[data-count=personal_notes]").inner_text().startswith("1")

    bad = tmp_path / "bad.json"
    bad.write_text("not json")
    page.set_input_files("[data-restore] input[type=file]", str(bad))
    page.click("[data-restore] button[type=submit]")
    page.wait_for_function("!document.querySelector('[data-error]').hidden")
    assert "isn't JSON" in page.locator("[data-error]").inner_text()


def test_schema_migration_keeps_and_upgrades_data(page):
    out = page.evaluate("""async () => {
      const P = window.MMPersonal, name = 'mm-migration-test-' + Date.now();
      const v1 = P.openStore(name, P.SCHEMA);
      const n = await v1.create('personal_notes', {title: 'old'});
      v1.db.close();
      const last = P.SCHEMA[P.SCHEMA.length - 1];
      const v2schema = P.SCHEMA.concat([{version: last.version + 1,
        stores: Object.assign({}, last.stores, {personal_notes: 'id, *tags, updated_at, pinned'}),
        upgrade: tx => tx.table('personal_notes').toCollection().modify(r => { r.pinned = 0; })}]);
      const v2 = P.openStore(name, v2schema);
      const got = await v2.get('personal_notes', n.id);
      const viaIndex = await v2.db.personal_notes.where('pinned').equals(0).count();
      const ver = v2.db.verno;
      await v2.db.delete();
      return {title: got.title, pinned: got.pinned, viaIndex, ver: ver - P.SCHEMA_VERSION + 1};
    }""")
    assert out == {"title": "old", "pinned": 0, "viaIndex": 1, "ver": 2}


def test_sync_queue_only_used_when_sync_is_on(page):
    js(page, "await S.create('personal_notes', {title: 'q'});")
    assert js(page, "return await S.db.sync_queue.count();") == 0
    js(page, "await S.setPref('sync_enabled', true); await S.create('personal_notes', {title: 'q2'});")
    assert js(page, "return await S.db.sync_queue.count();") >= 1


def test_storage_unavailable_shows_friendly_message(browser):
    c = browser.new_context()
    c.add_init_script("Object.defineProperty(window, 'indexedDB', {value: undefined, configurable: true});")
    pg = c.new_page()
    pg.goto(BASE + "/my/")
    pg.wait_for_function("!document.querySelector('[data-error]').hidden")
    assert "doesn't support saving data" in pg.locator("[data-error]").inner_text()
    assert pg.locator("[data-backup]").is_disabled()
    c.close()


def test_works_offline_after_first_visit(ctx, page):
    page.evaluate("navigator.serviceWorker.ready.then(() => true)")
    page.reload()  # now controlled by the worker
    page.wait_for_function("navigator.serviceWorker.controller !== null")
    js(page, "await S.create('personal_notes', {title: 'offline note'});")
    ctx.set_offline(True)
    page.reload()
    page.wait_for_function("document.querySelector('[data-count=personal_notes]')")
    assert page.locator("[data-count=personal_notes]").inner_text().startswith("1")
    assert js(page, "return (await S.list('personal_notes'))[0].title;") == "offline note"
    ctx.set_offline(False)


def test_personal_data_never_sent_to_server(ctx, page):
    sent = []
    ctx.on("request", lambda r: sent.append((r.method, r.url, r.post_data or "")))
    js(page, "const n = await S.create('personal_notes', {title: arg, body: arg}); await S.update('personal_notes', n.id, {body: arg + '!'});"
             "await S.setPref('name', arg); const b = await S.exportBackup(); await S.clearAll(); await S.importBackup(b);", MARKER)
    page.reload()
    page.wait_for_function("document.querySelector('[data-count=personal_notes]')")
    assert any(s[1].endswith("/my/") for s in sent)  # the recorder really saw the traffic
    leaks = [s for s in sent if MARKER in s[1] or MARKER in s[2]]
    assert not leaks, leaks
    assert not [s for s in sent if s[0] != "GET"], sent  # the personal page only ever reads from the server
