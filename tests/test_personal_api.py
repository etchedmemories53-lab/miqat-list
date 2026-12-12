"""Server side of the personal features and the sponsor chat cards:
plugins, the Misri month table, encrypted sync + pairing, push, and the assistant."""

import base64
import json
import os
import random
from datetime import datetime, timedelta, timezone

import pytest

import ai
import db
import my_ai
import plugins
import push
import ratelimit
import sponsors
import sync
from hijri import HijriDate


def b64(n: int) -> str:
    return base64.b64encode(os.urandom(n)).decode()


def csrf(client):
    client.get("/login")
    client.get("/admin/")
    with client.session_transaction() as s:
        return s["csrf_token"]


@pytest.fixture()
def no_limits(monkeypatch):
    monkeypatch.setattr(ratelimit, "allow", lambda *a, **k: (True, ""))


# ---------------------------------------------------------------- sponsor plugins

def test_topics_match_whole_words_and_phrases():
    assert plugins.topics_in("We have a nikah next month") == {"wedding"}
    assert plugins.topics_in("When is Eid al-Adha?") == {"eid"}
    assert plugins.topics_in("Lailat al-Qadr this year") == {"ramadan"}
    assert "eid" not in plugins.topics_in("I decided to stay")  # 'eid' inside a word doesn't count
    assert plugins.topics_in("What is today's Hijri date?") == set()


def test_pick_gives_one_card_from_a_matching_sponsor_only():
    rng = random.Random(1)
    seen = set()
    for _ in range(30):
        card = plugins.pick("Planning the walima and wedding cards", lambda s: None, lambda s: f"/sponsors/{s['id']}", rng)
        assert card and card["label"] == "Sponsored" and card["message"] and card["url"]
        seen.add(card["sponsor_id"])
    with_wedding = {s["id"] for s in sponsors.all_sponsors() if any("wedding" in r["topics"] for r in plugins.for_sponsor(s))}
    assert seen <= with_wedding and len(seen) >= min(2, len(with_wedding))  # sponsors take turns
    assert plugins.pick("What is today's Hijri date?", lambda s: None, lambda s: "/") is None


def test_ask_answer_carries_a_sponsored_card(client, monkeypatch, no_limits):
    monkeypatch.setattr(ai, "enabled", lambda: True)
    monkeypatch.setattr(ai, "ask_miqat", lambda messages, city_id=None: {"reply": "Eid al-Fitr is on Saturday.", "tools_used": []})
    r = client.post("/api/v1/ask", json={"messages": [{"role": "user", "text": "When is Eid this year?"}]})
    body = r.get_json()
    assert r.status_code == 200 and body["reply"].startswith("Eid")
    card = body["suggestion"]
    assert card and card["label"] == "Sponsored" and card["sponsor_id"] in {s["id"] for s in sponsors.all_sponsors()}
    assert card["url"].startswith("http")
    monkeypatch.setattr(ai, "ask_miqat", lambda messages, city_id=None: {"reply": "It is 5 Rajab 1448H.", "tools_used": []})
    r = client.post("/api/v1/ask", json={"messages": [{"role": "user", "text": "What is today's Hijri date?"}]})
    assert r.get_json()["suggestion"] is None


def test_plugin_catalog_is_public_and_counts(client):
    data = client.get("/api/v1/plugins").get_json()
    assert data["topics"]["wedding"] and data["suggestions"]
    s = data["suggestions"][0]
    assert {"sponsor_id", "message", "cta", "url", "words", "label"} <= set(s) and s["words"]
    assert client.post("/api/v1/t", data=f"plugin_{s['sponsor_id']}").status_code == 204
    assert client.post("/api/v1/t", data=f"click_plugin_{s['sponsor_id']}").status_code == 204


def test_admin_edits_suggestions_and_can_reset(client):
    sid = "colorful-smiles"
    token = csrf(client)
    html = client.get(f"/admin/sponsors/{sid}").get_data(as_text=True)
    assert "Chat suggestions" in html and "built-in suggestions" in html
    r = client.post(f"/admin/sponsors/{sid}/suggestions", data={"csrf_token": token, "message": "Henna for Milad",
                                                                 "topics": ["milad"], "keywords": "mehfil", "active": "on"})
    assert r.status_code == 302
    rows = plugins.for_sponsor(sponsors.get(sid))
    assert any(x["message"] == "Henna for Milad" and x["topics"] == ["milad"] for x in rows)
    assert not plugins.uses_defaults(sponsors.get(sid))
    assert plugins.pick("a mehfil at home", lambda s: None, lambda s: "/") is not None  # extra keyword works
    # a suggestion without topics or words is refused
    client.post(f"/admin/sponsors/{sid}/suggestions", data={"csrf_token": token, "message": "Nothing"})
    assert not any(x["message"] == "Nothing" for x in plugins.for_sponsor(sponsors.get(sid)))
    client.post(f"/admin/sponsors/{sid}/suggestions", data={"csrf_token": token, "action": "reset"})
    assert plugins.uses_defaults(sponsors.get(sid))


# ---------------------------------------------------------------- Misri months

def test_misri_month_table_is_continuous_and_matches_the_calendar(client):
    r = client.get("/api/v1/misri/months?from=1447&to=1449")
    data = r.get_json()
    assert r.status_code == 200 and "public" in r.headers["Cache-Control"] and len(data["months"]) == 36
    months = data["months"]
    for a, b in zip(months, months[1:]):
        assert (datetime.fromisoformat(b["start"]) - datetime.fromisoformat(a["end"])).days == 1
    for m in months:
        assert m["days"] in (29, 30)
        assert HijriDate(m["hijri_year"], m["month"], 1).to_gregorian().isoformat() == m["start"]
    assert client.get("/api/v1/misri/months?from=1447&to=1449").get_json()["version"] == data["version"]
    assert client.get("/api/v1/misri/months?from=1400&to=1500").status_code == 400


# ---------------------------------------------------------------- encrypted sync

def auth(c):
    return {"Authorization": f"Device {c['profile_id']}.{c['device_id']}.{c['token']}"}


def new_profile(client):
    r = client.post("/api/v1/sync/profiles", json={"device_name": "Test phone"})
    assert r.status_code == 201
    return r.get_json()


def rec(rid=None, base=0):
    return {"id": rid or "11111111-2222-4333-8444-" + os.urandom(6).hex(), "base_rev": base, "iv": b64(12), "ct": b64(64)}


def test_sync_needs_a_device_token(client, no_limits):
    assert client.get("/api/v1/sync/pull").status_code == 401
    c = new_profile(client)
    bad = {"Authorization": f"Device {c['profile_id']}.{c['device_id']}.{'x' * 40}"}
    assert client.get("/api/v1/sync/pull", headers=bad).status_code == 401
    r = client.get("/api/v1/sync/pull", headers=auth(c))
    assert r.status_code == 200 and r.get_json() == {"records": [], "rev": 0, "more": False}
    assert r.headers["Cache-Control"] == "no-store" and "Access-Control-Allow-Origin" not in r.headers


def test_sync_stores_only_ciphertext(client, no_limits):
    c = new_profile(client)
    plain = dict(rec(), title="My daughter's birthday")
    r = client.post("/api/v1/sync/push", json={"records": [plain]}, headers=auth(c))
    assert r.status_code == 400 and "Unexpected fields" in r.get_json()["error"]
    r = client.post("/api/v1/sync/push", json={"records": [{**rec(), "ct": "not base64!"}]}, headers=auth(c))
    assert r.status_code == 400
    r = client.post("/api/v1/sync/push", json={"records": [{**rec(), "id": "pref:name"}]}, headers=auth(c))
    assert r.status_code == 400  # ids are opaque UUIDs, even for preferences


def test_sync_push_pull_incremental_and_conflicts(client, no_limits):
    c = new_profile(client)
    a, b = rec(), rec()
    r = client.post("/api/v1/sync/push", json={"records": [a, b]}, headers=auth(c)).get_json()
    assert [x["rev"] for x in r["results"]] == [1, 2] and r["rev"] == 2
    pulled = client.get("/api/v1/sync/pull?since=0", headers=auth(c)).get_json()
    assert [x["id"] for x in pulled["records"]] == [a["id"], b["id"]] and pulled["records"][0]["ct"] == a["ct"]
    assert client.get("/api/v1/sync/pull?since=2", headers=auth(c)).get_json()["records"] == []
    # an edit based on rev 1 is accepted...
    a2 = {**rec(a["id"], base=1)}
    assert client.post("/api/v1/sync/push", json={"records": [a2]}, headers=auth(c)).get_json()["results"][0]["rev"] == 3
    # ...but another edit still based on rev 1 is a conflict, and gets the server copy back
    stale = rec(a["id"], base=1)
    res = client.post("/api/v1/sync/push", json={"records": [stale]}, headers=auth(c)).get_json()["results"][0]
    assert res["conflict"] and res["rev"] == 3 and res["ct"] == a2["ct"]
    assert [x["id"] for x in client.get("/api/v1/sync/pull?since=2", headers=auth(c)).get_json()["records"]] == [a["id"]]
    # a brand-new record claiming a base revision is a conflict too
    assert client.post("/api/v1/sync/push", json={"records": [rec(base=5)]}, headers=auth(c)).get_json()["results"][0]["conflict"]


def pair(client, c, name="Laptop"):
    start = client.post("/api/v1/sync/pairings", headers=auth(c)).get_json()
    joined = client.post("/api/v1/sync/pair/join", json={"code": start["code"].lower().replace("-", " "), "device_name": name, "pub": b64(65)})
    assert joined.status_code == 200, joined.get_json()
    j = joined.get_json()
    st = client.get(f"/api/v1/sync/pairings/{start['pairing_id']}", headers=auth(c)).get_json()
    assert st["status"] == "joined" and st["device_name"] == name and st["pub"]
    assert client.post("/api/v1/sync/pair/claim", json=j).get_json() == {"status": "waiting"}
    ok = client.post(f"/api/v1/sync/pairings/{start['pairing_id']}/approve", headers=auth(c),
                     json={"wrapped_key": b64(48), "wrap_iv": b64(12), "approver_pub": b64(65)})
    assert ok.status_code == 200
    got = client.post("/api/v1/sync/pair/claim", json=j).get_json()
    assert got["status"] == "approved" and got["profile_id"] == c["profile_id"] and got["wrapped_key"]
    return start, j, got


def test_pairing_is_single_use_and_gives_the_new_device_its_own_token(client, no_limits):
    c = new_profile(client)
    start, j, got = pair(client, c)
    other = {"profile_id": got["profile_id"], "device_id": got["device_id"], "token": got["token"]}
    assert got["device_id"] != c["device_id"] and got["token"] != c["token"]
    assert client.get("/api/v1/sync/pull", headers=auth(other)).status_code == 200
    # the code can't be used again, and the key was handed over once only
    assert client.post("/api/v1/sync/pair/join", json={"code": start["code"], "device_name": "x", "pub": b64(65)}).status_code == 404
    assert client.post("/api/v1/sync/pair/claim", json=j).status_code in (404, 410)
    names = [d["name"] for d in client.get("/api/v1/sync/devices", headers=auth(c)).get_json()["devices"]]
    assert names == ["Test phone", "Laptop"]


def test_pairing_code_already_joined_cannot_be_taken_over(client, no_limits):
    c = new_profile(client)
    start = client.post("/api/v1/sync/pairings", headers=auth(c)).get_json()
    assert client.post("/api/v1/sync/pair/join", json={"code": start["code"], "device_name": "Mine", "pub": b64(65)}).status_code == 200
    r = client.post("/api/v1/sync/pair/join", json={"code": start["code"], "device_name": "Attacker", "pub": b64(65)})
    assert r.status_code == 404  # the code was cleared on first use


def test_pairing_expires_after_ten_minutes(client, no_limits):
    c = new_profile(client)
    start = client.post("/api/v1/sync/pairings", headers=auth(c)).get_json()
    exp = datetime.fromisoformat(start["expires_at"])
    assert timedelta(minutes=9) < exp - datetime.now(timezone.utc) <= timedelta(minutes=10)
    db.client().collection(sync.PAIRINGS).document(start["pairing_id"]).update({"expires_at": datetime.now(timezone.utc) - timedelta(seconds=1)})
    r = client.post("/api/v1/sync/pair/join", json={"code": start["code"], "device_name": "Late", "pub": b64(65)})
    assert r.status_code == 410
    assert client.get(f"/api/v1/sync/pairings/{start['pairing_id']}", headers=auth(c)).status_code == 404


def test_wrong_pairing_codes_are_rate_limited(client):
    for _ in range(12):
        last = client.post("/api/v1/sync/pair/join", json={"code": "AAAA-BBBB", "device_name": "x", "pub": b64(65)}, environ_base={"REMOTE_ADDR": "10.9.9.9"})
    assert last.status_code == 429


def test_claim_with_wrong_secret_fails_and_is_limited(client, no_limits):
    c = new_profile(client)
    start = client.post("/api/v1/sync/pairings", headers=auth(c)).get_json()
    j = client.post("/api/v1/sync/pair/join", json={"code": start["code"], "device_name": "B", "pub": b64(65)}).get_json()
    for _ in range(sync.MAX_PAIR_ATTEMPTS - 1):
        assert client.post("/api/v1/sync/pair/claim", json={"pairing_id": j["pairing_id"], "join_secret": "nope"}).status_code == 403
    client.post("/api/v1/sync/pair/claim", json={"pairing_id": j["pairing_id"], "join_secret": "nope"})
    assert client.post("/api/v1/sync/pair/claim", json=j).status_code in (404, 410)  # cancelled after too many tries


def test_revoked_device_is_locked_out(client, no_limits):
    c = new_profile(client)
    _s, _j, got = pair(client, c, "Old phone")
    old = {"profile_id": got["profile_id"], "device_id": got["device_id"], "token": got["token"]}
    assert client.delete(f"/api/v1/sync/devices/{old['device_id']}", headers=auth(c)).status_code == 200
    r = client.get("/api/v1/sync/pull", headers=auth(old))
    assert r.status_code == 401 and r.get_json()["code"] in ("revoked", "unauthorized")
    assert [d["name"] for d in client.get("/api/v1/sync/devices", headers=auth(c)).get_json()["devices"]] == ["Test phone"]


def test_delete_profile_removes_everything(client, no_limits):
    c = new_profile(client)
    client.post("/api/v1/sync/push", json={"records": [rec()]}, headers=auth(c))
    assert client.delete("/api/v1/sync/profiles/me", headers=auth(c)).status_code == 200
    assert client.get("/api/v1/sync/pull", headers=auth(c)).status_code == 401
    assert not db.client().collection(sync.PROFILES).document(c["profile_id"]).get().exists


# ---------------------------------------------------------------- push

def test_push_reports_unavailable_without_keys(client, monkeypatch):
    monkeypatch.delenv("VAPID_PUBLIC_KEY", raising=False)
    assert client.get("/api/v1/push/config").get_json() == {"enabled": False, "public_key": None}
    r = client.post("/api/v1/push/subscriptions", json={"subscription": {}})
    assert r.status_code == 503
    assert client.post("/tasks/notify").status_code == 404  # no TASK_TOKEN: the worker doesn't exist


@pytest.fixture()
def vapid(monkeypatch):
    monkeypatch.setenv("VAPID_PUBLIC_KEY", "BPublicKeyForTests_" + "A" * 60)
    monkeypatch.setenv("VAPID_PRIVATE_KEY", "private-for-tests")
    monkeypatch.setenv("TASK_TOKEN", "task-secret")


def subscription():
    return {"endpoint": "https://push.example.com/send/" + os.urandom(8).hex(),
            "keys": {"p256dh": base64.urlsafe_b64encode(os.urandom(65)).decode().rstrip("="),
                     "auth": base64.urlsafe_b64encode(os.urandom(16)).decode().rstrip("=")}}


def test_push_wakes_carry_no_text_and_each_fires_once(client, vapid):
    now = datetime.now(timezone.utc)
    wake = int((now + timedelta(minutes=3)).timestamp())
    r = client.post("/api/v1/push/subscriptions", json={"subscription": subscription(), "tz": "Asia/Kolkata", "wakes": [wake, wake, 1],
                                                        "topics": {"miqaat": False}})
    assert r.status_code == 201
    sid, token = r.get_json()["id"], r.get_json()["token"]
    doc = db.client().collection(push.SUBS).document(sid).get().to_dict()
    assert len(doc["wakes"]) == 1 and doc["tz"] == "Asia/Kolkata" and "title" not in doc  # past/duplicate times dropped
    sent = []
    push.run_due(now=now + timedelta(minutes=1), send=lambda sub, payload, ttl: sent.append(payload) or "ok")
    assert sent == []  # not due yet
    push.run_due(now=now + timedelta(minutes=5), send=lambda sub, payload, ttl: sent.append(payload) or "ok")
    assert sent == [{"t": "wake"}]
    push.run_due(now=now + timedelta(minutes=6), send=lambda sub, payload, ttl: sent.append(payload) or "ok")
    assert sent == [{"t": "wake"}]  # not sent twice
    assert client.put(f"/api/v1/push/subscriptions/{sid}", json={"token": "wrong", "wakes": []}).status_code == 404
    assert client.delete(f"/api/v1/push/subscriptions/{sid}", json={"token": token}).status_code == 200


def test_push_reminders_go_out_high_priority(vapid, monkeypatch):
    """Idle Android phones (Doze) hold back normal-priority pushes - wake-ups must be 'high'."""
    import pywebpush
    calls = []
    monkeypatch.setattr(pywebpush, "webpush", lambda **kw: calls.append(kw))
    sub = {"endpoint": "https://push.example.com/x", "p256dh": "k" * 20, "auth": "a" * 20}
    assert push._send(sub, {"t": "wake"}, 60) == "ok"
    assert push._send(sub, {"t": "miqaat", "title": "Tomorrow: x"}, 60) == "ok"
    assert push._send(sub, {"t": "announcement", "title": "Hi"}, 60) == "ok"
    assert [c["headers"]["Urgency"] for c in calls] == ["high", "high", "normal"]
    assert json.loads(calls[0]["data"]) == {"t": "wake"}  # still no text in a wake-up


def test_push_miqaat_notice_and_expired_subscriptions(client, vapid):
    r = client.post("/api/v1/push/subscriptions", json={"subscription": subscription(), "tz": "America/Chicago",
                                                        "topics": {"miqaat": True, "announcements": True}})
    sid = r.get_json()["id"]
    nxt = db.client().collection(push.SUBS).document(sid).get().to_dict()["miqaat_next"]
    assert nxt is not None
    sent = []
    push.run_due(now=nxt + timedelta(minutes=1), send=lambda sub, payload, ttl: sent.append(payload) or "ok")
    assert sent and sent[0]["t"] == "miqaat" and sent[0]["title"].startswith("Tomorrow:")
    later = db.client().collection(push.SUBS).document(sid).get().to_dict()["miqaat_next"]
    assert later > nxt
    stats = push.announce("Ashara timings", "Now on the site", "/", send=lambda sub, payload, ttl: "gone")
    assert stats["removed"] >= 1
    assert not db.client().collection(push.SUBS).document(sid).get().exists  # gone subscriptions are removed


def test_notify_worker_needs_the_task_token(client, vapid):
    assert client.post("/tasks/notify").status_code == 404
    assert client.post("/tasks/notify", headers={"X-Task-Token": "wrong"}).status_code == 404
    r = client.post("/tasks/notify", headers={"X-Task-Token": "task-secret"})
    assert r.status_code == 200 and "pairings_purged" in r.get_json()


# ---------------------------------------------------------------- Ask My Planner

def test_assistant_endpoints_say_ai_off_without_a_key(client):
    r = client.post("/api/v1/my/plan", json={"question": "When is my anniversary?"})
    assert r.status_code == 503 and r.get_json()["code"] == "ai_off"
    assert r.headers["Cache-Control"] == "no-store" and "Access-Control-Allow-Origin" not in r.headers


def test_plan_only_sees_the_question_and_is_cleaned():
    seen = {}

    def fake(feature, system, turns, schema, max_tokens):
        seen.update(turns=turns, schema=schema)
        return ('{"kind": "lookup", "tools": [{"name": "search_personal_events", "category": "anniversary", "evil": "x"},'
                ' {"name": "drop_database"}], "action": {"type": "add_event"}}')

    plan = my_ai.plan("When is my next anniversary?", history=[{"role": "user", "text": "hi"}], generate=fake)
    assert plan == {"kind": "lookup", "tools": [{"name": "search_personal_events", "category": "anniversary"}], "action": None, "reply": ""}
    assert seen["turns"][-1]["text"] == "When is my next anniversary?" and seen["schema"]["required"] == ["kind"]


def test_plan_actions_are_whitelisted():
    raw = {"kind": "action", "action": {"type": "add_event", "title": "Anniversary", "month": 3, "day": 15, "recurrence": "yearly",
                                        "sql": "DROP TABLE x"}}
    p = my_ai.clean_plan(raw)
    assert p["kind"] == "action" and p["action"] == {"type": "add_event", "title": "Anniversary", "month": 3, "day": 15, "recurrence": "yearly"}
    assert my_ai.clean_plan({"kind": "action", "action": {"type": "run_query"}})["kind"] == "other"


def test_answer_uses_only_given_results_and_returns_refs():
    got = {}

    def fake(feature, system, turns, schema, max_tokens):
        got["text"] = turns[0]["text"]
        return "Your anniversary is on Mon, Mar 15 [1]."

    out = my_ai.answer("When is my anniversary?", [{"tool": "search_personal_events", "result": {"events": [{"ref": 1, "title": "Anniversary"}]}}], generate=fake)
    assert out == {"reply": "Your anniversary is on Mon, Mar 15 [1].", "refs": [1]}
    assert "RESULTS (JSON)" in got["text"]
    with pytest.raises(ValueError):
        my_ai.answer("q", [{"x": "y" * 20000}], generate=fake)


def test_personal_pages_render_with_nav(client):
    for path in ("/my/", "/my/calendar", "/my/notes", "/my/reminders", "/my/ask", "/my/settings"):
        r = client.get(path)
        html = r.get_data(as_text=True)
        assert r.status_code == 200 and r.headers["X-Robots-Tag"] == "noindex, nofollow", path
        assert "personal/common.js" in html and 'class="my-tabs"' in html, path
    assert 'href="/my/"' in client.get("/").get_data(as_text=True)  # "My Planner" in the main menu
    robots = client.get("/robots.txt").get_data(as_text=True)
    assert "Disallow: /api/v1/sync/" in robots and "Disallow: /tasks/" in robots
