"""Google sign-in - for admins only. Visitors never need an account.

Admins are the emails in ALLOWED_EMAILS. Anyone else who signs in is told
there's nothing for them there (the public pages need no sign-in).

For local testing without a Google OAuth client, DEV_LOGIN_EMAIL signs in as
that email directly - only honoured when FIRESTORE_EMULATOR_HOST is set, so
it can never work on Cloud Run.
"""

from __future__ import annotations

import os
from functools import wraps

from authlib.integrations.base_client.errors import OAuthError
from authlib.integrations.flask_client import OAuth
from flask import Blueprint, abort, redirect, render_template, request, session, url_for

oauth = OAuth()
bp = Blueprint("auth", __name__)


def _dev_login_email() -> str | None:
    if os.environ.get("FIRESTORE_EMULATOR_HOST"):
        return (os.environ.get("DEV_LOGIN_EMAIL") or "").strip().lower() or None
    return None


def init_app(app) -> None:
    oauth.init_app(app)
    if os.environ.get("GOOGLE_CLIENT_ID"):
        oauth.register(
            name="google",
            client_id=os.environ["GOOGLE_CLIENT_ID"],
            client_secret=os.environ.get("GOOGLE_CLIENT_SECRET"),
            server_metadata_url="https://accounts.google.com/.well-known/openid-configuration",
            client_kwargs={"scope": "openid email profile"},
        )
    app.register_blueprint(bp)


def admin_emails() -> set[str]:
    raw = os.environ.get("ALLOWED_EMAILS", "")
    return {e.strip().lower() for e in raw.split(",") if e.strip()}


def _finish_login(email: str, name: str, picture: str | None):
    if email not in admin_emails():
        session.clear()
        return render_template("not_admin.html", email=email), 403
    session["user"] = {"email": email, "name": name, "picture": picture, "is_admin": True}
    return redirect(session.pop("post_login_redirect", None) or url_for("admin.index"))


@bp.get("/login")
def login():
    next_url = request.args.get("next")
    if next_url and next_url.startswith("/"):
        session["post_login_redirect"] = next_url
    dev = _dev_login_email()
    if dev:
        return _finish_login(dev, dev.split("@")[0], None)
    if "google" not in oauth._registry:
        abort(503, "Sign-in isn't configured (GOOGLE_CLIENT_ID).")
    return oauth.google.authorize_redirect(url_for("auth.callback", _external=True))


@bp.get("/auth/callback")
def callback():
    try:
        token = oauth.google.authorize_access_token()
    except OAuthError:
        session.clear()
        return redirect(url_for("auth.login"))
    info = token.get("userinfo") or {}
    email = (info.get("email") or "").lower()
    if not email or not info.get("email_verified", True):
        abort(403)
    return _finish_login(email, info.get("name") or email, info.get("picture"))


@bp.get("/logout")
def logout():
    session.clear()
    return redirect(url_for("index"))


def current_user() -> dict | None:
    return session.get("user")


def admin_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        user = session.get("user")
        if not user:
            return redirect(url_for("auth.login", next=request.full_path))
        if not user.get("is_admin") or user.get("email") not in admin_emails():
            abort(403)
        return view(*args, **kwargs)

    return wrapped
