"""Routes behind the personal features (/my/...): the Misri month table, the
personal assistant, encrypted sync + device pairing, and push notifications.

None of these accept, return or store readable personal data:
  - /api/v1/misri/months is public calendar data (the device converts dates itself).
  - /api/v1/my/plan gets only the question; /api/v1/my/answer gets the few excerpts
    the person chose to let the AI read, for one reply - neither stores anything.
  - /api/v1/sync/* stores only ciphertext encrypted on the device.
  - /api/v1/push/* stores a push address and WHEN to wake the device, not what for.
Responses are never cached and never shared cross-site (no CORS).
"""

from __future__ import annotations

import hashlib
import logging
import os
from datetime import date

from flask import Blueprint, jsonify, request

import ai
import my_ai
import push
import ratelimit
import sync
import traffic
from hijri import MONTH_NAMES, HijriDate, days_in_month

log = logging.getLogger(__name__)

bp = Blueprint("papi", __name__)


PAIR_JOINS_PER_HOUR = int(os.environ.get("PAIR_JOINS_PER_HOUR", "10"))        # pairing-code guesses per visitor
SYNC_PROFILES_PER_HOUR = int(os.environ.get("SYNC_PROFILES_PER_HOUR", "5"))   # new sync profiles per visitor


@bp.after_request
def _private(resp):
    resp.headers.setdefault("Cache-Control", "no-store")  # the public Misri table sets its own
    return resp


def _json():
    return request.get_json(silent=True) or {}


def _err(message: str, status: int, code: str = "error"):
    return jsonify({"error": message, "code": code}), status


# ---------------------------------------------------------------- Misri month table (public)

def misri_months(first_year: int, last_year: int) -> list[dict]:
    out = []
    for y in range(first_year, last_year + 1):
        for m in range(12):
            n = days_in_month(y, m)
            start = HijriDate(y, m, 1).to_gregorian()
            end = HijriDate(y, m, n).to_gregorian()
            out.append({"hijri_year": y, "month": m, "month_number": m + 1, "name": MONTH_NAMES[m],
                        "start": start.isoformat(), "end": end.isoformat(), "days": n})
    return out


@bp.get("/api/v1/misri/months")
def api_misri_months():
    """Start/end Gregorian dates of every Misri month in a range of Hijri years (max 60),
    plus a version that changes if the calendar data ever changes."""
    this_year = HijriDate.from_gregorian(date.today()).year
    first = request.args.get("from", default=this_year - 2, type=int)
    last = request.args.get("to", default=this_year + 10, type=int)
    if not (1 <= first <= last <= 2000) or last - first > 60:
        return _err("from/to must be Hijri years, at most 60 apart.", 400)
    months = misri_months(first, last)
    version = hashlib.sha256(repr([(m["hijri_year"], m["month"], m["start"], m["days"]) for m in months]).encode()).hexdigest()[:16]
    resp = jsonify({"from": first, "to": last, "version": version, "months": months})
    resp.headers["Cache-Control"] = "public, max-age=86400"
    return resp


# ---------------------------------------------------------------- Ask My Planner

def _ai_guard(kind: str):
    if not ai.enabled():
        return _err("The AI assistant isn't set up yet - answers are worked out on your device instead.", 503, "ai_off")
    ok, msg = ratelimit.allow(kind, ratelimit.client_ip(request))
    if not ok:
        return _err(msg, 429, "limit")
    return None


@bp.post("/api/v1/my/plan")
def api_my_plan():
    body = _json()
    if (blocked := _ai_guard("my_ask")):
        return blocked
    traffic.event("chat_my")
    try:
        return jsonify(my_ai.plan(body.get("question"), body.get("history")))
    except ValueError as e:
        return _err(str(e), 400)
    except ai.ChatUnavailable as e:
        return _err(str(e), 503, "ai_busy")


@bp.post("/api/v1/my/answer")
def api_my_answer():
    body = _json()
    if (blocked := _ai_guard("my_ask")):
        return blocked
    try:
        return jsonify(my_ai.answer(body.get("question"), body.get("results")))
    except ValueError as e:
        return _err(str(e), 400)
    except ai.ChatUnavailable as e:
        return _err(str(e), 503, "ai_busy")


# ---------------------------------------------------------------- encrypted sync

def _device():
    return sync.authenticate(request.headers.get("Authorization"))


@bp.errorhandler(sync.SyncError)
def _sync_error(e: sync.SyncError):
    return _err(str(e), e.status, e.code)


@bp.errorhandler(push.PushError)
def _push_error(e: push.PushError):
    return _err(str(e), e.status)


@bp.post("/api/v1/sync/profiles")
def api_sync_create():
    ok, msg = ratelimit.allow("sync_profile", ratelimit.client_ip(request), SYNC_PROFILES_PER_HOUR)
    if not ok:
        return _err(msg, 429, "limit")
    return jsonify(sync.create_profile(_json().get("device_name"))), 201


@bp.delete("/api/v1/sync/profiles/me")
def api_sync_delete():
    pid, _did = _device()
    sync.delete_profile(pid)
    return jsonify({"ok": True})


@bp.get("/api/v1/sync/devices")
def api_sync_devices():
    pid, did = _device()
    return jsonify({"devices": sync.list_devices(pid, did)})


@bp.delete("/api/v1/sync/devices/<device_id>")
def api_sync_revoke(device_id: str):
    pid, _did = _device()
    sync.revoke_device(pid, device_id)
    return jsonify({"ok": True})


@bp.post("/api/v1/sync/push")
def api_sync_push():
    pid, did = _device()
    return jsonify(sync.push(pid, did, _json().get("records")))


@bp.get("/api/v1/sync/pull")
def api_sync_pull():
    pid, _did = _device()
    return jsonify(sync.pull(pid, max(0, request.args.get("since", default=0, type=int))))


@bp.post("/api/v1/sync/pairings")
def api_pair_start():
    pid, did = _device()
    return jsonify(sync.start_pairing(pid, did)), 201


@bp.get("/api/v1/sync/pairings/<pairing_id>")
def api_pair_status(pairing_id: str):
    pid, _did = _device()
    return jsonify(sync.pairing_status(pid, pairing_id))


@bp.post("/api/v1/sync/pairings/<pairing_id>/approve")
def api_pair_approve(pairing_id: str):
    pid, _did = _device()
    b = _json()
    return jsonify(sync.approve(pid, pairing_id, b.get("wrapped_key"), b.get("wrap_iv"), b.get("approver_pub")))


@bp.delete("/api/v1/sync/pairings/<pairing_id>")
def api_pair_cancel(pairing_id: str):
    pid, _did = _device()
    sync.cancel(pid, pairing_id)
    return jsonify({"ok": True})


@bp.post("/api/v1/sync/pair/join")
def api_pair_join():
    ok, msg = ratelimit.allow("pair_join", ratelimit.client_ip(request), PAIR_JOINS_PER_HOUR)
    if not ok:
        return _err("Too many pairing attempts. Please wait an hour and try again.", 429, "limit")
    b = _json()
    return jsonify(sync.join(b.get("code"), b.get("device_name"), b.get("pub")))


@bp.post("/api/v1/sync/pair/claim")
def api_pair_claim():
    b = _json()
    return jsonify(sync.claim(b.get("pairing_id"), b.get("join_secret")))


# ---------------------------------------------------------------- push notifications

@bp.get("/api/v1/push/config")
def api_push_config():
    return jsonify({"enabled": push.enabled(), "public_key": push.public_key() or None})


@bp.post("/api/v1/push/subscriptions")
def api_push_subscribe():
    b = _json()
    return jsonify(push.subscribe(b.get("subscription"), b.get("tz", "UTC"), b.get("topics"), b.get("wakes"),
                                  b.get("miqaat_hour", 19))), 201


@bp.put("/api/v1/push/subscriptions/<sid>")
def api_push_update(sid: str):
    b = _json()
    return jsonify(push.update(sid, b.get("token"), tz=b.get("tz"), topics=b.get("topics"), wakes=b.get("wakes"),
                               miqaat_hour=b.get("miqaat_hour")))


@bp.delete("/api/v1/push/subscriptions/<sid>")
def api_push_unsubscribe(sid: str):
    push.unsubscribe(sid, _json().get("token") or request.args.get("token"))
    return jsonify({"ok": True})


@bp.post("/tasks/notify")
def task_notify():
    """Centralized worker, called by Cloud Scheduler every 5 minutes with X-Task-Token."""
    if not push.task_token_ok(request.headers.get("X-Task-Token")):
        return _err("not found", 404)
    stats = push.run_due() if push.enabled() else {"sent": 0, "failed": 0, "removed": 0}
    stats["pairings_purged"] = sync.purge_expired_pairings()
    log.info("notify worker: %s", stats)
    return jsonify(stats)
