"""Optional encrypted sync of personal data between a person's own devices.

The server only ever stores CIPHERTEXT. Each device encrypts every record with
AES-256-GCM in the browser (WebCrypto) using a key that never reaches this
server; the server can't read notes, dates or even which table a record is in.
There is no registration: a "profile" is an anonymous random id, and each
device gets its own secret token (only a SHA-256 hash of it is stored).

Firestore:
  sync_profiles/{pid}                 -> {created_at, last_activity, rev, records}
  sync_profiles/{pid}/devices/{did}   -> {name, token_hash, created_at, last_seen, revoked_at}
  sync_profiles/{pid}/records/{rid}   -> {rev, iv, ct, size, device_id, updated_at}
  sync_pairings/{id}                  -> {code_hash, profile_id, device_id, status, expires_at, attempts,
                                          join_secret_hash, joiner_name, joiner_pub,
                                          approver_pub, wrapped_key, wrap_iv, new_device_id, new_token}

Pairing (adding a phone to an existing profile):
  A: POST pairings            -> short code (+ QR), valid 10 minutes, single use
  B: POST pair/join {code, device_name, pub}     B's ECDH public key
  A: GET  pairings/{id}       -> sees B's name + a fingerprint of B's key to compare on both screens
  A: POST pairings/{id}/approve {wrapped_key, wrap_iv, approver_pub}
         The profile key, encrypted with an ECDH(P-256) shared secret only A and B can derive.
  B: POST pair/claim {pairing_id, join_secret}  -> its own device token + the wrapped key (once)
The code itself is never a credential: it only lets B ask to join, and A must approve.

Conflicts: every write sends the server revision it was based on; if the record
changed on the server since, the write is refused and the current copy returned,
so the device can decide (it keeps the newer edit) and try again.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import re
import secrets
from datetime import datetime, timedelta, timezone

from google.cloud import firestore
from google.cloud.firestore_v1.base_query import FieldFilter

import db

PROFILES = "sync_profiles"
PAIRINGS = "sync_pairings"
DEVICES = "devices"
RECORDS = "records"

PAIRING_MINUTES = 10
MAX_PAIR_ATTEMPTS = 5            # wrong codes per pairing before it is cancelled
MAX_DEVICES = 10
MAX_RECORDS = 20_000
MAX_CT_CHARS = 900_000          # one encrypted record (base64) - Firestore caps a doc at 1 MiB
MAX_PUSH = 100                   # records per request
PULL_PAGE = 200
CODE_ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"  # no 0/O, 1/I/L
ID_RE = re.compile(r"^[A-Za-z0-9_-]{16,64}$")
RECORD_ID_RE = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")  # opaque: preferences use a hashed id too
B64_RE = re.compile(r"^[A-Za-z0-9+/_-]+={0,2}$")


class SyncError(Exception):
    def __init__(self, message: str, status: int = 400, code: str = "bad_request"):
        super().__init__(message)
        self.status = status
        self.code = code


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _hash(secret: str) -> str:
    return hashlib.sha256(secret.encode()).hexdigest()


def _new_id() -> str:
    return secrets.token_urlsafe(18)


def _iso(dt) -> str | None:
    return dt.isoformat() if dt else None


def _profile(pid: str):
    return db.client().collection(PROFILES).document(pid)


def _b64(value, field: str, max_len: int) -> str:
    if not isinstance(value, str) or not value or len(value) > max_len or not B64_RE.match(value):
        raise SyncError(f"{field} must be base64 (max {max_len} characters).")
    try:
        base64.urlsafe_b64decode(value.replace("+", "-").replace("/", "_") + "=" * (-len(value) % 4))
    except (binascii.Error, ValueError):
        raise SyncError(f"{field} isn't valid base64.")
    return value


def _name(value) -> str:
    name = re.sub(r"\s+", " ", str(value or "")).strip()[:60]
    return name or "Device"


# ---------------------------------------------------------------- devices + auth

def _new_device(pid: str, name: str, batch=None) -> tuple[str, str]:
    did, token = _new_id(), secrets.token_urlsafe(32)
    ref = _profile(pid).collection(DEVICES).document(did)
    data = {"name": _name(name), "token_hash": _hash(token), "created_at": _now(), "last_seen": _now(), "revoked_at": None}
    (batch.set(ref, data) if batch else ref.set(data))
    return did, token


def create_profile(device_name: str) -> dict:
    pid = _new_id()
    batch = db.client().batch()
    batch.set(_profile(pid), {"created_at": _now(), "last_activity": _now(), "rev": 0, "records": 0})
    did, token = _new_device(pid, device_name, batch)
    batch.commit()
    return {"profile_id": pid, "device_id": did, "token": token}


def authenticate(header: str | None) -> tuple[str, str]:
    """'Device <profile_id>.<device_id>.<token>' -> (profile_id, device_id)."""
    if not header or not header.startswith("Device "):
        raise SyncError("Sign-in for sync is missing.", 401, "unauthorized")
    try:
        pid, did, token = header[7:].strip().split(".", 2)
    except ValueError:
        raise SyncError("Sign-in for sync is malformed.", 401, "unauthorized")
    if not (ID_RE.match(pid) and ID_RE.match(did) and 20 <= len(token) <= 100):
        raise SyncError("Sign-in for sync is malformed.", 401, "unauthorized")
    ref = _profile(pid).collection(DEVICES).document(did)
    snap = ref.get()
    data = snap.to_dict() if snap.exists else None
    if not data or not hmac.compare_digest(data.get("token_hash", ""), _hash(token)):
        raise SyncError("This device isn't connected to sync any more.", 401, "unauthorized")
    if data.get("revoked_at"):
        raise SyncError("This device was disconnected from sync on another device.", 401, "revoked")
    if not data.get("last_seen") or _now() - data["last_seen"] > timedelta(minutes=5):
        ref.update({"last_seen": _now()})
    return pid, did


def list_devices(pid: str, me: str) -> list[dict]:
    out = []
    for d in _profile(pid).collection(DEVICES).stream():
        x = d.to_dict()
        if x.get("revoked_at"):
            continue
        out.append({"id": d.id, "name": x.get("name"), "created_at": _iso(x.get("created_at")),
                    "last_seen": _iso(x.get("last_seen")), "this_device": d.id == me})
    out.sort(key=lambda r: r["created_at"] or "")
    return out


def revoke_device(pid: str, did: str) -> None:
    ref = _profile(pid).collection(DEVICES).document(did)
    snap = ref.get()
    if not snap.exists:
        raise SyncError("No such device.", 404, "not_found")
    ref.update({"revoked_at": _now(), "token_hash": ""})


def _active_devices(pid: str) -> int:
    return sum(1 for d in _profile(pid).collection(DEVICES).stream() if not d.to_dict().get("revoked_at"))


def delete_profile(pid: str) -> None:
    """Removes everything stored for this profile (all devices are disconnected)."""
    prof = _profile(pid)
    for sub in (RECORDS, DEVICES):
        while True:
            docs = list(prof.collection(sub).limit(400).stream())
            if not docs:
                break
            batch = db.client().batch()
            for d in docs:
                batch.delete(d.reference)
            batch.commit()
    prof.delete()


# ---------------------------------------------------------------- records

def _clean_record(r) -> dict:
    if not isinstance(r, dict):
        raise SyncError("Each record must be an object.")
    rid = str(r.get("id") or "")
    if not RECORD_ID_RE.match(rid):
        raise SyncError("Record ids must be UUIDs.")
    base = r.get("base_rev", 0)
    if not isinstance(base, int) or base < 0:
        raise SyncError("base_rev must be a whole number.")
    extra = set(r) - {"id", "base_rev", "iv", "ct"}
    if extra:  # only opaque encrypted fields are accepted - never plaintext data
        raise SyncError("Unexpected fields: " + ", ".join(sorted(extra)))
    return {"id": rid, "base_rev": base, "iv": _b64(r.get("iv"), "iv", 24), "ct": _b64(r.get("ct"), "ct", MAX_CT_CHARS)}


@firestore.transactional
def _push_tx(tx, pid: str, did: str, records: list[dict]) -> dict:
    prof_ref = _profile(pid)
    prof = prof_ref.get(transaction=tx)
    if not prof.exists:
        raise SyncError("This sync profile no longer exists.", 410, "gone")
    p = prof.to_dict()
    rev, count = int(p.get("rev", 0)), int(p.get("records", 0))
    refs = [prof_ref.collection(RECORDS).document(r["id"]) for r in records]
    snaps = {s.id: s for s in tx.get_all(refs)} if refs else {}
    results, writes = [], []
    for r, ref in zip(records, refs):
        snap = snaps.get(r["id"])
        cur = snap.to_dict() if snap is not None and snap.exists else None
        cur_rev = int(cur["rev"]) if cur else 0
        if cur_rev != r["base_rev"]:
            results.append({"id": r["id"], "conflict": True, "rev": cur_rev, "iv": cur["iv"] if cur else None,
                            "ct": cur["ct"] if cur else None})
            continue
        if not cur:
            count += 1
        rev += 1
        writes.append((ref, {"rev": rev, "iv": r["iv"], "ct": r["ct"], "size": len(r["ct"]), "device_id": did, "updated_at": _now()}))
        results.append({"id": r["id"], "rev": rev})
    if count > MAX_RECORDS:
        raise SyncError(f"Sync holds at most {MAX_RECORDS:,} items.", 413, "too_many")
    for ref, data in writes:
        tx.set(ref, data)
    tx.update(prof_ref, {"rev": rev, "records": count, "last_activity": _now()})
    return {"results": results, "rev": rev}


def push(pid: str, did: str, records) -> dict:
    if not isinstance(records, list) or not records:
        raise SyncError("Send a list of records.")
    if len(records) > MAX_PUSH:
        raise SyncError(f"Send at most {MAX_PUSH} records at a time.")
    clean = [_clean_record(r) for r in records]
    if len({r["id"] for r in clean}) != len(clean):
        raise SyncError("A record id appears twice.")
    return _push_tx(db.client().transaction(), pid, did, clean)


def pull(pid: str, since: int) -> dict:
    prof = _profile(pid).get()
    if not prof.exists:
        raise SyncError("This sync profile no longer exists.", 410, "gone")
    q = (_profile(pid).collection(RECORDS).where(filter=FieldFilter("rev", ">", int(since)))
         .order_by("rev").limit(PULL_PAGE + 1))
    docs = list(q.stream())
    more = len(docs) > PULL_PAGE
    docs = docs[:PULL_PAGE]
    out = [{"id": d.id, "rev": d.get("rev"), "iv": d.get("iv"), "ct": d.get("ct")} for d in docs]
    rev = out[-1]["rev"] if more else int(prof.to_dict().get("rev", 0))
    return {"records": out, "rev": rev, "more": more}


# ---------------------------------------------------------------- pairing

def _code() -> str:
    raw = "".join(secrets.choice(CODE_ALPHABET) for _ in range(8))
    return raw[:4] + "-" + raw[4:]


def _norm_code(code: str) -> str:
    c = re.sub(r"[^A-Z0-9]", "", str(code or "").upper())
    return c[:4] + "-" + c[4:] if len(c) == 8 else ""


def _pairing(pairing_id: str):
    if not ID_RE.match(str(pairing_id or "")):
        raise SyncError("No such pairing.", 404, "not_found")
    ref = db.client().collection(PAIRINGS).document(pairing_id)
    snap = ref.get()
    if not snap.exists:
        raise SyncError("This pairing code has expired. Make a new one.", 404, "expired")
    data = snap.to_dict()
    if data["expires_at"] < _now() and data.get("status") != "approved":
        ref.delete()
        raise SyncError("This pairing code has expired. Make a new one.", 410, "expired")
    return ref, data


def start_pairing(pid: str, did: str) -> dict:
    if _active_devices(pid) >= MAX_DEVICES:
        raise SyncError(f"Up to {MAX_DEVICES} devices can share sync. Disconnect one first.", 409, "too_many")
    code = _code()
    pairing_id = _new_id()
    expires = _now() + timedelta(minutes=PAIRING_MINUTES)
    db.client().collection(PAIRINGS).document(pairing_id).set({
        "code_hash": _hash(code), "profile_id": pid, "device_id": did, "status": "waiting",
        "expires_at": expires, "attempts": 0, "created_at": _now(),
    })
    return {"pairing_id": pairing_id, "code": code, "expires_at": expires.isoformat()}


def pairing_status(pid: str, pairing_id: str) -> dict:
    _ref, p = _pairing(pairing_id)
    if p["profile_id"] != pid:
        raise SyncError("No such pairing.", 404, "not_found")
    out = {"status": p["status"], "expires_at": p["expires_at"].isoformat()}
    if p["status"] == "joined":
        out.update({"device_name": p.get("joiner_name"), "pub": p.get("joiner_pub")})
    return out


def join(code: str, device_name: str, pub: str) -> dict:
    norm = _norm_code(code)
    if not norm:
        raise SyncError("Enter the 8-character code shown on your other device.", 400, "bad_code")
    pub = _b64(pub, "pub", 200)
    found = list(db.client().collection(PAIRINGS).where(filter=FieldFilter("code_hash", "==", _hash(norm))).limit(1).stream())
    if not found:
        raise SyncError("That code isn't right, or it has expired.", 404, "bad_code")
    ref = found[0].reference
    p = found[0].to_dict()
    if p["expires_at"] < _now():
        ref.delete()
        raise SyncError("That code has expired. Make a new one on your other device.", 410, "expired")
    if p["status"] != "waiting":  # single use: a second device can't take over a code
        raise SyncError("That code was already used. Make a new one on your other device.", 409, "used")
    secret = secrets.token_urlsafe(32)
    ref.update({"status": "joined", "joiner_name": _name(device_name), "joiner_pub": pub,
                "join_secret_hash": _hash(secret), "code_hash": ""})
    return {"pairing_id": found[0].id, "join_secret": secret, "expires_at": p["expires_at"].isoformat()}


def approve(pid: str, pairing_id: str, wrapped_key: str, wrap_iv: str, approver_pub: str) -> dict:
    ref, p = _pairing(pairing_id)
    if p["profile_id"] != pid:
        raise SyncError("No such pairing.", 404, "not_found")
    if p["status"] != "joined":
        raise SyncError("No device has asked to join yet.", 409, "not_joined")
    if _active_devices(pid) >= MAX_DEVICES:
        raise SyncError(f"Up to {MAX_DEVICES} devices can share sync. Disconnect one first.", 409, "too_many")
    did, token = _new_device(pid, p.get("joiner_name") or "Device")
    ref.update({"status": "approved", "wrapped_key": _b64(wrapped_key, "wrapped_key", 200), "wrap_iv": _b64(wrap_iv, "wrap_iv", 24),
                "approver_pub": _b64(approver_pub, "approver_pub", 200), "new_device_id": did, "new_token": token,
                "expires_at": max(p["expires_at"], _now() + timedelta(minutes=5))})
    return {"ok": True, "device_id": did}


def cancel(pid: str, pairing_id: str) -> None:
    ref, p = _pairing(pairing_id)
    if p["profile_id"] == pid:
        ref.delete()


def claim(pairing_id: str, join_secret: str) -> dict:
    ref, p = _pairing(pairing_id)
    if not p.get("join_secret_hash") or not hmac.compare_digest(p["join_secret_hash"], _hash(str(join_secret or ""))):
        attempts = int(p.get("attempts", 0)) + 1
        if attempts >= MAX_PAIR_ATTEMPTS:
            ref.delete()
        else:
            ref.update({"attempts": attempts})
        raise SyncError("Pairing failed. Start again.", 403, "forbidden")
    if p["status"] == "joined":
        return {"status": "waiting"}
    if p["status"] != "approved":
        raise SyncError("Pairing was cancelled.", 410, "expired")
    ref.delete()  # delivered exactly once; the token now only exists on the new device
    return {"status": "approved", "profile_id": p["profile_id"], "device_id": p["new_device_id"], "token": p["new_token"],
            "wrapped_key": p["wrapped_key"], "wrap_iv": p["wrap_iv"], "approver_pub": p["approver_pub"]}


def purge_expired_pairings(limit: int = 200) -> int:
    docs = list(db.client().collection(PAIRINGS).where(filter=FieldFilter("expires_at", "<", _now())).limit(limit).stream())
    for d in docs:
        d.reference.delete()
    return len(docs)
