"""Admin pages (/admin): sponsors + their chat knowledge, leads, miqaat
corrections, priority names, and Gemini usage. ALLOWED_EMAILS only."""

from __future__ import annotations

import csv
import io
import secrets

from flask import Blueprint, Response, abort, flash, redirect, render_template, request, session, url_for

import ai
import auth
import db
import mailer
import media
import miqaats
import plugins
import push
import sponsors
from hijri import MONTH_NAMES

bp = Blueprint("admin", __name__, url_prefix="/admin")


@bp.before_request
@auth.admin_required
def _guard():
    if request.method == "POST":
        sent = request.form.get("csrf_token") or request.headers.get("X-CSRF-Token")
        if not sent or not secrets.compare_digest(sent, session.get("csrf_token", "")):
            abort(400, "Form expired - go back, refresh and try again.")
    return None


@bp.app_context_processor
def _csrf():
    if "csrf_token" not in session:
        session["csrf_token"] = secrets.token_urlsafe(24)
    return {"csrf_token": session["csrf_token"]}


def _user_email() -> str:
    return (auth.current_user() or {}).get("email", "")


# ---------------------------------------------------------------- dashboard

@bp.get("/")
def index():
    rows = sponsors.all_sponsors(include_inactive=True)
    for s in rows:
        k = sponsors.list_knowledge(s["id"])
        s["knowledge_count"] = len(k)
        s["knowledge_chars"] = sum(x.get("chars", 0) for x in k)
    return render_template("admin/index.html", sponsors=rows, new_leads=sponsors.count_new_leads(),
                           ai_enabled=ai.enabled(), mail_enabled=mailer.enabled(), model=ai.MODEL, miqaat_count=len(miqaats.all_rows()))


# ---------------------------------------------------------------- sponsors + knowledge

@bp.get("/sponsors/<sponsor_id>")
def sponsor(sponsor_id: str):
    s = sponsors.get(sponsor_id, include_inactive=True)
    if not s:
        abort(404)
    knowledge = sponsors.list_knowledge(sponsor_id)
    total = sum(k.get("chars", 0) for k in knowledge)
    return render_template("admin/sponsor.html", s=s, knowledge=knowledge, total_chars=total,
                           warn_chars=sponsors.WARN_TOTAL_CHARS, edit_id=request.args.get("edit"),
                           suggestions=plugins.for_sponsor(s), suggestion_topics=plugins.TOPICS,
                           suggestions_default=plugins.uses_defaults(s))


@bp.post("/sponsors/<sponsor_id>")
def sponsor_save(sponsor_id: str):
    if not sponsors.get(sponsor_id, include_inactive=True):
        abort(404)
    fields = {k: request.form.get(k, "") for k in sponsors.EDITABLE_FIELDS}
    fields["active"] = request.form.get("active") == "on"
    fields["chat_enabled"] = request.form.get("chat_enabled") == "on"
    fields["order"] = request.form.get("order") or 0
    sponsors.update(sponsor_id, fields)
    flash("Saved.")
    return redirect(url_for("admin.sponsor", sponsor_id=sponsor_id))


@bp.post("/sponsors/<sponsor_id>/knowledge")
def knowledge_add(sponsor_id: str):
    if not sponsors.get(sponsor_id, include_inactive=True):
        abort(404)
    title = (request.form.get("title") or "").strip()
    upload = request.files.get("pdf")
    try:
        if upload and upload.filename:
            data = upload.read()
            if not data.startswith(b"%PDF"):
                raise ValueError("That file isn't a PDF.")
            text = sponsors.pdf_to_text(data)
            how = "text layer"
            if len(text) < 200:  # scanned PDF - let Gemini read it
                if not ai.enabled():
                    raise ValueError("This PDF has no selectable text, and Gemini isn't configured to read scans.")
                text = ai.pdf_text_via_gemini(data)
                how = "Gemini (scanned PDF)"
            ids = sponsors.add_knowledge(sponsor_id, title or upload.filename, text, "pdf", _user_email(), upload.filename)
            flash(f"Added {upload.filename}: {len(text):,} characters via {how}" + (f", split into {len(ids)} parts." if len(ids) > 1 else ". Review the text below."))
        else:
            sponsors.add_knowledge(sponsor_id, title or "Notes", request.form.get("text", ""), "text", _user_email())
            flash("Knowledge added.")
    except ValueError as e:
        flash(str(e), "error")
    except Exception as e:  # pypdf/Gemini failures
        flash(f"Couldn't read that PDF: {e}", "error")
    return redirect(url_for("admin.sponsor", sponsor_id=sponsor_id))


@bp.post("/sponsors/<sponsor_id>/knowledge/<knowledge_id>")
def knowledge_update(sponsor_id: str, knowledge_id: str):
    try:
        sponsors.update_knowledge(sponsor_id, knowledge_id, request.form.get("title", "").strip() or "Notes",
                                  request.form.get("text", ""))
        flash("Knowledge updated.")
    except ValueError as e:
        flash(str(e), "error")
    return redirect(url_for("admin.sponsor", sponsor_id=sponsor_id))


@bp.post("/sponsors/<sponsor_id>/knowledge/<knowledge_id>/delete")
def knowledge_delete(sponsor_id: str, knowledge_id: str):
    sponsors.delete_knowledge(sponsor_id, knowledge_id)
    flash("Removed.")
    return redirect(url_for("admin.sponsor", sponsor_id=sponsor_id))


def _with_photo(sponsor_id: str) -> dict:
    """The product form, with image_url pointing at an uploaded photo when one was chosen."""
    fields = request.form.to_dict()
    photo = request.files.get("photo")
    if photo and photo.filename:
        fields["image_url"] = media.save_product_image(sponsor_id, photo.read())
    return fields


@bp.post("/sponsors/<sponsor_id>/products")
def product_add(sponsor_id: str):
    if not sponsors.get(sponsor_id, include_inactive=True):
        abort(404)
    try:
        sponsors.add_product(sponsor_id, _with_photo(sponsor_id))
        flash("Product added.")
    except ValueError as e:
        flash(str(e), "error")
    return redirect(url_for("admin.sponsor", sponsor_id=sponsor_id) + "#products")


@bp.post("/sponsors/<sponsor_id>/products/<product_id>")
def product_update(sponsor_id: str, product_id: str):
    action = request.form.get("action", "save")
    try:
        if action == "delete":
            sponsors.delete_product(sponsor_id, product_id)
            flash("Product removed.")
        elif action in ("up", "down"):
            sponsors.move_product(sponsor_id, product_id, -1 if action == "up" else 1)
        else:
            sponsors.update_product(sponsor_id, product_id, _with_photo(sponsor_id))
            flash("Product saved.")
    except ValueError as e:
        flash(str(e), "error")
    return redirect(url_for("admin.sponsor", sponsor_id=sponsor_id) + "#products")


@bp.post("/sponsors/<sponsor_id>/suggestions")
def suggestion_save(sponsor_id: str):
    """Chat suggestion cards ("plugins"): add / save / remove one, or go back to the built-in set."""
    if not sponsors.get(sponsor_id, include_inactive=True):
        abort(404)
    action = request.form.get("action", "save")
    try:
        if action == "delete":
            plugins.remove(sponsor_id, request.form.get("id", ""))
            flash("Suggestion removed.")
        elif action == "reset":
            plugins.reset(sponsor_id)
            flash("Back to the built-in suggestions.")
        else:
            fields = request.form.to_dict()
            fields["topics"] = request.form.getlist("topics")
            fields["active"] = request.form.get("active") == "on"
            plugins.upsert(sponsor_id, fields)
            flash("Suggestion saved.")
    except ValueError as e:
        flash(str(e), "error")
    return redirect(url_for("admin.sponsor", sponsor_id=sponsor_id) + "#suggestions")


# ---------------------------------------------------------------- leads

@bp.get("/leads")
def leads():
    sponsor_id = request.args.get("sponsor") or None
    status = request.args.get("status") or None
    rows = sponsors.list_leads(sponsor_id, status)
    names = {s["id"]: s["name"] for s in sponsors.all_sponsors(include_inactive=True)}
    if request.args.get("format") == "csv":
        buf = io.StringIO()
        w = csv.writer(buf)
        w.writerow(["Date", "Business", "Name", "Contact", "Interest", "Notes", "Source", "Status"])
        for r in rows:
            w.writerow([r.get("created_at").strftime("%Y-%m-%d %H:%M") if r.get("created_at") else "",
                        names.get(r["sponsor_id"], r["sponsor_id"]), r.get("name"), r.get("contact"),
                        r.get("interest"), r.get("notes"), r.get("source"), r.get("status")])
        return Response(buf.getvalue(), mimetype="text/csv",
                        headers={"Content-Disposition": "attachment; filename=leads.csv"})
    return render_template("admin/leads.html", leads=rows, names=names, sponsor_id=sponsor_id, status=status,
                           statuses=sponsors.LEAD_STATUSES)


@bp.post("/leads/<lead_id>")
def lead_update(lead_id: str):
    if request.form.get("delete"):
        sponsors.delete_lead(lead_id)
    else:
        sponsors.set_lead_status(lead_id, request.form.get("status", "new"))
    return redirect(request.form.get("back") or url_for("admin.leads"))


# ---------------------------------------------------------------- miqaats

@bp.get("/miqaats")
def miqaat_list():
    q = request.args.get("q", "").strip()
    rows = miqaats.search(q, limit=200) if q else miqaats.all_rows()
    rows = sorted(rows, key=lambda r: (r["hijri_month"], r["hijri_day"], r["priority_id"], r["title"]))
    return render_template("admin/miqaats.html", rows=rows, q=q, month_names=MONTH_NAMES,
                           priority_names=miqaats.priority_names())


@bp.get("/miqaats/new")
@bp.get("/miqaats/<miqaat_id>/edit")
def miqaat_form(miqaat_id: str | None = None):
    row = miqaats.get(miqaat_id) if miqaat_id else {"title": "", "description": "", "phase": "day", "year": None,
                                                     "priority_id": "1", "hijri_month": 0, "hijri_day": 1}
    if row is None:
        abort(404)
    return render_template("admin/miqaat_form.html", row=row, miqaat_id=miqaat_id, month_names=MONTH_NAMES,
                           priority_names=miqaats.priority_names())


@bp.post("/miqaats/new")
@bp.post("/miqaats/<miqaat_id>/edit")
def miqaat_save(miqaat_id: str | None = None):
    f = request.form
    if f.get("delete") and miqaat_id:
        miqaats.delete(miqaat_id)
        flash("Deleted.")
        return redirect(url_for("admin.miqaat_list"))
    try:
        month, day = int(f["hijri_month"]), int(f["hijri_day"])
        if not (0 <= month <= 11 and 1 <= day <= 30) or (month % 2 == 1 and month != 11 and day > 29):
            raise ValueError("That Hijri date doesn't exist.")
        title = f.get("title", "").strip()
        if not title:
            raise ValueError("Title is required.")
        fields = {
            "title": title,
            "description": f.get("description", "").strip() or None,
            "phase": "night" if f.get("phase") == "night" else "day",
            "year": int(f["year"]) if f.get("year") else None,
            "priority_id": f.get("priority_id", "3"),
            "hijri_month": month,
            "hijri_day": day,
        }
        miqaats.save(miqaat_id, fields)
    except (ValueError, KeyError, db.ForeignKeyError) as e:
        flash(str(e), "error")
        return redirect(request.full_path)
    flash("Saved.")
    return redirect(url_for("admin.miqaat_list", q=fields["title"]))


@bp.get("/notifications")
def notifications():
    """Push notifications: subscriber counts, recent announcements, send a new one."""
    return render_template("admin/notifications.html", enabled=push.enabled(), counts=push.subscriber_counts() if push.enabled() else {},
                           recent=push.recent_announcements() if push.enabled() else [])


@bp.post("/notifications/run")
def notifications_run():
    """Run the reminder worker once now (what Cloud Scheduler does every few minutes)."""
    import sync

    stats = push.run_due() if push.enabled() else {"sent": 0, "failed": 0, "removed": 0}
    purged = sync.purge_expired_pairings()
    flash(f"Worker ran: {stats['sent']} sent, {stats['failed']} failed, {stats['removed']} expired removed, {purged} old pairing codes cleared.")
    return redirect(url_for("admin.notifications"))


@bp.post("/notifications")
def notifications_send():
    if not push.enabled():
        flash("Push notifications aren't configured (VAPID keys).", "error")
        return redirect(url_for("admin.notifications"))
    try:
        stats = push.announce(request.form.get("title", ""), request.form.get("body", ""), request.form.get("url", "/") or "/")
        flash(f"Sent to {stats['sent']} device(s)" + (f", {stats['failed']} failed" if stats["failed"] else "")
              + (f", {stats['removed']} expired removed" if stats["removed"] else "") + ".")
    except push.PushError as e:
        flash(str(e), "error")
    return redirect(url_for("admin.notifications"))


@bp.post("/priorities")
def priorities_save():
    col = db.client().collection(db.PRIORITIES)
    for pid in ("1", "2", "3"):
        name = request.form.get(f"name_{pid}", "").strip()
        if name:
            col.document(pid).set({"name": name})
    miqaats.invalidate()
    flash("Priority names saved.")
    return redirect(url_for("admin.miqaat_list"))


# ---------------------------------------------------------------- AI usage

@bp.get("/usage")
def usage():
    days = request.args.get("days", default=30, type=int)
    return render_template("admin/usage.html", summary=ai.usage_summary(max(1, min(days, 365))), model=ai.MODEL)


# ---------------------------------------------------------------- traffic

@bp.get("/traffic")
def traffic_page():
    import traffic

    days = request.args.get("days", default=30, type=int)
    days = days if days in (7, 30, 90, 365) else 30
    names = {s["id"]: s["name"] for s in sponsors.all_sponsors(include_inactive=True)}
    return render_template("admin/traffic.html", t=traffic.summary(days, names))
