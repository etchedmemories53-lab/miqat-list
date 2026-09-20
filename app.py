import calendar as pycal
import csv
import io
import os
from datetime import date, datetime, timedelta

from flask import Flask, Response, jsonify, redirect, render_template, request, session, url_for
from werkzeug.middleware.proxy_fix import ProxyFix

import access_requests
import auth
import caterers
import cities
import db
import export_settings
import invoice_pdf
import mailer
import miqaats
import niyaz
import org_info
import personal_functions
import settings
import sun
from hijri import MONTH_NAMES, HijriDate, days_in_month

app = Flask(__name__)
app.secret_key = os.environ["SECRET_KEY"]

# Cloud Run terminates TLS at its own load balancer and forwards plain HTTP
# to the container, setting X-Forwarded-Proto/Host instead - without this,
# url_for(_external=True) (used to build the OAuth redirect_uri) sees the
# request as http:// and builds a redirect_uri that no longer matches the
# https:// one registered with Google, failing with redirect_uri_mismatch.
app.wsgi_app = ProxyFix(app.wsgi_app, x_proto=1, x_host=1)

auth.init_app(app)
app.register_blueprint(settings.bp)

# Only present locally (docker-compose sets it); never set on Cloud Run, where
# auth goes through the attached service account instead. Gating the admin
# blueprint's registration on it means those routes don't exist at all in
# production, regardless of what code gets deployed.
ADMIN_ENABLED = bool(os.environ.get("FIRESTORE_EMULATOR_HOST"))
if ADMIN_ENABLED:
    import admin
    app.register_blueprint(admin.bp)

DEFAULT_PRIORITY = miqaats.HOSTED_PRIORITY_ID  # ASChicago Hosted, so the jamaat's own list is what loads by default


@app.context_processor
def inject_globals():
    user = auth.current_user()
    return {
        "current_user": user,
        "admin_enabled": ADMIN_ENABLED,
        "pending_count": access_requests.count_pending() if user and user.get("is_admin") else None,
    }


@app.errorhandler(403)
def forbidden(_exc):
    return "You don't have permission to view this page.", 403


def _parse_priority(raw: str | None) -> str | None:
    return raw or None


def _hijri_label(iso_date: str) -> str:
    hijri = HijriDate.from_gregorian(datetime.strptime(iso_date, "%Y-%m-%d").date())
    return f"{hijri.day} {hijri.month_name} {hijri.year}H"


def _invoice_menu_items(record: dict) -> list[dict]:
    """Menu rows worth showing on the invoice - drops blank rows left over
    from the pre-filled defaults that a host never touched."""
    return [item for item in (record.get("menu_items") or []) if item.get("label") or item.get("details")]


def _hijri_payload(hijri: HijriDate) -> dict:
    return {
        "year": hijri.year,
        "month": hijri.month,
        "month_name": hijri.month_name,
        "month_name_short": hijri.month_name_short,
        "day": hijri.day,
    }


_RECURRENCE_PRIORITY = {"hijri": 0, "hijri_range": 1, "weekly": 2}


def _merge_weekly_duplicates(entries: list[dict]) -> list[dict]:
    """Fold whichever entries are least specific into the most specific one
    present that day, instead of listing both - a jamaat only hosts one
    Niyaz per day, so "Thursday Majalis" (weekly) coinciding with, say, a
    Ramadaan daily-Niyaz range or a specific-date miqaat isn't a second
    event, it's the same one. Ranking (most to least specific): a specific
    Hijri date, then a date range, then weekly. Entries tied at the same
    rank (e.g. two specific miqaats on the same day) are genuinely distinct
    and stay separate.
    """
    if len(entries) <= 1:
        return entries

    priorities = [_RECURRENCE_PRIORITY.get(e.get("recurrence_type"), 0) for e in entries]
    best = min(priorities)
    winners = [e for e, p in zip(entries, priorities) if p == best]
    losers = [e for e, p in zip(entries, priorities) if p != best]
    if not losers:
        return entries

    merged = [dict(e) for e in winners]
    merged[0]["combined_with"] = ", ".join(e["title"] for e in losers)
    return merged


def _day_payload(gregorian: date, priority: str | None, city: dict | None) -> dict:
    hijri = HijriDate.from_gregorian(gregorian)
    entries = _merge_weekly_duplicates(
        miqaats.for_hijri_date(hijri, priority=priority)
        + miqaats.for_hijri_range(hijri, priority=priority)
        + miqaats.for_weekday(gregorian.weekday(), priority=priority)
    ) + personal_functions.for_date(gregorian.isoformat())
    payload = {
        "gregorian_date": gregorian.isoformat(),
        "hijri_date": _hijri_payload(hijri),
        "miqaats": entries,
    }
    if city:
        payload["sun"] = sun.sun_times(city["latitude"], city["longitude"], city["timezone"], gregorian)
    return payload


def _year_payload(hijri_year: int, priority: str | None, city: dict | None) -> list[dict]:
    """One entry per Gregorian day within the given Hijri year that has matching miqaats."""
    index = miqaats.load_year_index(hijri_year, priority=priority)
    range_index = miqaats.load_hijri_range_index(hijri_year, priority=priority)
    weekly_index = miqaats.load_weekly_index(priority=priority)
    day = HijriDate(hijri_year, 0, 1).to_gregorian()
    end = HijriDate(hijri_year, 11, days_in_month(hijri_year, 11)).to_gregorian()
    personal_index = personal_functions.load_for_range(day.isoformat(), end.isoformat())
    results = []
    while day <= end:
        hijri = HijriDate.from_gregorian(day)
        entries = _merge_weekly_duplicates(
            index.get((hijri.month, hijri.day), [])
            + range_index.get((hijri.month, hijri.day), [])
            + weekly_index.get(day.weekday(), [])
        ) + personal_index.get(day.isoformat(), [])
        if entries:
            entry = {
                "gregorian_date": day.isoformat(),
                "day_name": day.strftime("%A"),
                "hijri_date": _hijri_payload(hijri),
                "miqaats": entries,
            }
            if city:
                entry["sun"] = sun.sun_times(city["latitude"], city["longitude"], city["timezone"], day)
            results.append(entry)
        day += timedelta(days=1)
    return results


def _month_payload(year: int, month: int) -> dict[str, list[dict]]:
    """iso date -> merged entries for every day in this Gregorian month -
    ASChicago Hosted miqaats and personal functions only, for the Calendar
    view (which is scoped narrower than the main list on purpose)."""
    days_in_month = pycal.monthrange(year, month)[1]
    weekly_index = miqaats.load_weekly_index(priority=miqaats.HOSTED_PRIORITY_ID)
    start = date(year, month, 1)
    end = date(year, month, days_in_month)
    personal_index = personal_functions.load_for_range(start.isoformat(), end.isoformat())

    result = {}
    for day_num in range(1, days_in_month + 1):
        day = date(year, month, day_num)
        hijri = HijriDate.from_gregorian(day)
        entries = _merge_weekly_duplicates(
            miqaats.for_hijri_date(hijri, priority=miqaats.HOSTED_PRIORITY_ID)
            + miqaats.for_hijri_range(hijri, priority=miqaats.HOSTED_PRIORITY_ID)
            + weekly_index.get(day.weekday(), [])
        ) + personal_index.get(day.isoformat(), [])
        if entries:
            result[day.isoformat()] = entries
    return result


def _resolve_city() -> dict | None:
    raw_city_id = request.args.get("city_id")
    if raw_city_id is None:
        return cities.get_city(cities.DEFAULT_CITY_ID)
    return cities.get_city(raw_city_id)


def _resolve_year_view_args() -> tuple[int, str | None, dict | None]:
    """(hijri_year, priority, city) from the current request's query params."""
    today_hijri_year = HijriDate.from_gregorian(date.today()).year
    hijri_year = request.args.get("year", type=int) or today_hijri_year

    raw_priority = request.args.get("priority")
    priority = DEFAULT_PRIORITY if raw_priority is None else _parse_priority(raw_priority)

    return hijri_year, priority, _resolve_city()


def _thals_for_entry(m: dict, gregorian_date: str, niyaz_summaries: dict) -> int:
    """The thals count this row would show in the Niyaz column - a real
    Niyaz record's thals if one exists for this exact date, otherwise a
    weekly miqaat's default_thals fallback, otherwise 0."""
    summary = niyaz_summaries.get(f"{m['id']}__{gregorian_date}")
    if summary:
        return summary.get("thals") or 0
    if m.get("recurrence_type") == "weekly":
        return m.get("default_thals") or 0
    return 0


def _filter_by_min_thals(entries: list[dict], min_thals: int | None, niyaz_summaries: dict) -> list[dict]:
    """Keeps only miqaats whose Niyaz (or, for weekly entries with no Niyaz
    of their own, default_thals) has at least min_thals, dropping a whole
    day if nothing on it still qualifies. Personal functions never have
    Niyaz, so they're dropped whenever this filter is active."""
    if min_thals is None:
        return entries
    filtered = []
    for entry in entries:
        kept = [
            m for m in entry["miqaats"]
            if m.get("kind") != "personal"
            and _thals_for_entry(m, entry["gregorian_date"], niyaz_summaries) >= min_thals
        ]
        if kept:
            filtered.append({**entry, "miqaats": kept})
    return filtered


@app.get("/")
@auth.login_required
def index():
    today_iso = date.today().isoformat()
    hijri_year, priority, city = _resolve_year_view_args()
    min_thals = request.args.get("min_thals", type=int)

    priority_names = {pid: p["name"] for pid, p in db.all_priorities().items()}
    copied_ids = miqaats.copied_source_ids()
    niyaz_summaries = niyaz.summary_index()

    entries = _year_payload(hijri_year, priority, city)
    entries = _filter_by_min_thals(entries, min_thals, niyaz_summaries)
    past_entries = [e for e in entries if e["gregorian_date"] < today_iso]
    upcoming_entries = [e for e in entries if e["gregorian_date"] >= today_iso]

    return render_template(
        "index.html",
        hijri_year=hijri_year,
        priority=priority,
        min_thals=min_thals,
        past_entries=past_entries,
        upcoming_entries=upcoming_entries,
        today_iso=today_iso,
        city=city,
        default_city_id=cities.DEFAULT_CITY_ID,
        priority_names=priority_names,
        hosted_priority_id=miqaats.HOSTED_PRIORITY_ID,
        copied_ids=copied_ids,
        niyaz_summaries=niyaz_summaries,
    )


@app.get("/miqaats/new")
@auth.login_required
def new_miqaat_form():
    return render_template(
        "miqaat_form.html",
        month_names=MONTH_NAMES,
        weekday_names=miqaats.WEEKDAY_NAMES,
        error=None,
        form={},
        personal_error=None,
        personal_form={},
        personal_types=personal_functions.TYPE_LABELS,
        active_tab="miqaat",
    )


def _parse_recurrence_form(form) -> tuple[str, dict, list[str]]:
    """Shared by create_miqaat and update_miqaat - parses and validates
    whichever recurrence-type fields apply, returning
    (recurrence_type, {hijri_month, hijri_day, weekday, end_hijri_month, end_hijri_day}, errors)."""
    recurrence_type = form.get("recurrence_type", "hijri")
    errors = []
    fields = {"hijri_month": None, "hijri_day": None, "weekday": None, "end_hijri_month": None, "end_hijri_day": None}

    if recurrence_type == "hijri":
        fields["hijri_month"] = form.get("hijri_month", type=int)
        fields["hijri_day"] = form.get("hijri_day", type=int)
        if fields["hijri_month"] is None or not (0 <= fields["hijri_month"] <= 11):
            errors.append("Pick a valid Hijri month.")
        else:
            max_day = days_in_month(2, fields["hijri_month"])  # year=2 is a Kabisa year, so Zilhaj allows 30
            if fields["hijri_day"] is None or not (1 <= fields["hijri_day"] <= max_day):
                errors.append(f"Hijri day must be between 1 and {max_day} for {MONTH_NAMES[fields['hijri_month']]}.")
    elif recurrence_type == "weekly":
        fields["weekday"] = form.get("weekday", type=int)
        if fields["weekday"] is None or not (0 <= fields["weekday"] <= 6):
            errors.append("Pick a valid day of week.")
    elif recurrence_type == "hijri_range":
        fields["hijri_month"] = form.get("range_start_month", type=int)
        fields["hijri_day"] = form.get("range_start_day", type=int)
        fields["end_hijri_month"] = form.get("range_end_month", type=int)
        fields["end_hijri_day"] = form.get("range_end_day", type=int)

        if fields["hijri_month"] is None or not (0 <= fields["hijri_month"] <= 11):
            errors.append("Pick a valid start Hijri month.")
        if fields["end_hijri_month"] is None or not (0 <= fields["end_hijri_month"] <= 11):
            errors.append("Pick a valid end Hijri month.")

        if not errors:
            start_max_day = days_in_month(2, fields["hijri_month"])
            end_max_day = days_in_month(2, fields["end_hijri_month"])
            if fields["hijri_day"] is None or not (1 <= fields["hijri_day"] <= start_max_day):
                errors.append(f"Start day must be between 1 and {start_max_day} for {MONTH_NAMES[fields['hijri_month']]}.")
            if fields["end_hijri_day"] is None or not (1 <= fields["end_hijri_day"] <= end_max_day):
                errors.append(f"End day must be between 1 and {end_max_day} for {MONTH_NAMES[fields['end_hijri_month']]}.")

        if not errors:
            start_doy = HijriDate(2, fields["hijri_month"], fields["hijri_day"]).day_of_year()
            end_doy = HijriDate(2, fields["end_hijri_month"], fields["end_hijri_day"]).day_of_year()
            if end_doy < start_doy:
                errors.append("End date must be on or after the start date within the same Hijri year.")
    else:
        errors.append("Invalid recurrence type.")

    return recurrence_type, fields, errors


@app.post("/miqaats/new")
@auth.login_required
def create_miqaat():
    form = request.form
    title = form.get("title", "").strip()
    description = form.get("description", "").strip()
    phase = form.get("phase", "day")

    errors = []
    if not title:
        errors.append("Title is required.")
    if phase not in ("day", "night"):
        errors.append("Phase must be day or night.")

    recurrence_type, fields, recurrence_errors = _parse_recurrence_form(form)
    errors += recurrence_errors

    if errors:
        return render_template(
            "miqaat_form.html",
            month_names=MONTH_NAMES,
            weekday_names=miqaats.WEEKDAY_NAMES,
            error=" ".join(errors),
            form=form,
        ), 400

    miqaats.create_hosted(
        title=title,
        description=description or None,
        phase=phase,
        recurrence_type=recurrence_type,
        hijri_month=fields["hijri_month"],
        hijri_day=fields["hijri_day"],
        weekday=fields["weekday"],
        end_hijri_month=fields["end_hijri_month"],
        end_hijri_day=fields["end_hijri_day"],
    )
    return redirect(url_for("index", priority=miqaats.HOSTED_PRIORITY_ID))


@app.post("/personal-functions/new")
@auth.login_required
def create_personal_function():
    form = request.form
    type_ = form.get("type", "")
    custom_type = form.get("custom_type", "").strip()
    details = form.get("details", "").strip()
    date_str = form.get("date", "")

    errors = []
    if type_ not in personal_functions.TYPE_LABELS:
        errors.append("Pick a valid function type.")
    if type_ == "other" and not custom_type:
        errors.append("Enter a custom type name.")

    gregorian = None
    if not date_str:
        errors.append("Date is required.")
    else:
        try:
            gregorian = datetime.strptime(date_str, "%Y-%m-%d").date()
        except ValueError:
            errors.append("Date must be a valid date.")

    if errors:
        return render_template(
            "miqaat_form.html",
            month_names=MONTH_NAMES,
            weekday_names=miqaats.WEEKDAY_NAMES,
            error=None,
            form={},
            personal_error=" ".join(errors),
            personal_form=form,
            personal_types=personal_functions.TYPE_LABELS,
            active_tab="personal",
        ), 400

    personal_functions.create(type_, custom_type or None, details or None, gregorian)
    return redirect(url_for("index", year=HijriDate.from_gregorian(gregorian).year))


@app.post("/personal-functions/<function_id>/remove")
@auth.login_required
def remove_personal_function(function_id: str):
    try:
        personal_functions.remove(function_id)
    except ValueError as exc:
        return str(exc), 400

    year = request.form.get("year", type=int)
    raw_priority = request.form.get("priority", "")
    city_id = request.form.get("city_id", "")
    return redirect(url_for("index", year=year, priority=raw_priority, city_id=city_id))


@app.post("/miqaats/<doc_id>/copy-to-hosted")
@auth.login_required
def copy_miqaat_to_hosted(doc_id: str):
    try:
        miqaats.copy_to_hosted(doc_id)
    except (ValueError, db.ForeignKeyError) as exc:
        return str(exc), 400

    year = request.form.get("year", type=int)
    raw_priority = request.form.get("priority", "")
    city_id = request.form.get("city_id", "")
    return redirect(url_for("index", year=year, priority=raw_priority, city_id=city_id))


@app.post("/miqaats/<doc_id>/remove")
@auth.login_required
def remove_hosted_miqaat(doc_id: str):
    try:
        miqaats.remove_hosted(doc_id)
    except ValueError as exc:
        return str(exc), 400

    year = request.form.get("year", type=int)
    raw_priority = request.form.get("priority", "")
    city_id = request.form.get("city_id", "")
    return redirect(url_for("index", year=year, priority=raw_priority, city_id=city_id))


def _edit_miqaat_form_dict(data: dict) -> dict:
    recurrence_type = data.get("recurrence_type", "hijri")
    form = {
        "title": data.get("title", ""),
        "description": data.get("description") or "",
        "phase": data.get("phase", "day"),
        "recurrence_type": recurrence_type,
    }
    if recurrence_type == "hijri":
        form["hijri_month"] = str(data.get("hijri_month"))
        form["hijri_day"] = data.get("hijri_day")
    elif recurrence_type == "weekly":
        form["weekday"] = str(data.get("weekday"))
    elif recurrence_type == "hijri_range":
        form["range_start_month"] = str(data.get("hijri_month"))
        form["range_start_day"] = data.get("hijri_day")
        form["range_end_month"] = str(data.get("end_hijri_month"))
        form["range_end_day"] = data.get("end_hijri_day")
    return form


@app.get("/miqaats/<miqaat_id>/edit")
@auth.login_required
def edit_miqaat_form(miqaat_id: str):
    snap = db.client().collection(db.MIQAATS).document(miqaat_id).get()
    if not snap.exists:
        return "miqaat not found", 404
    data = snap.to_dict()
    if data.get("priority_id") != miqaats.HOSTED_PRIORITY_ID:
        return "only hosted miqaats can be edited", 400

    return render_template(
        "edit_miqaat_form.html",
        miqaat_id=miqaat_id,
        month_names=MONTH_NAMES,
        weekday_names=miqaats.WEEKDAY_NAMES,
        error=None,
        form=_edit_miqaat_form_dict(data),
        year=request.args.get("year", type=int),
        priority=request.args.get("priority", ""),
        city_id=request.args.get("city_id", ""),
    )


@app.post("/miqaats/<miqaat_id>/edit")
@auth.login_required
def update_miqaat(miqaat_id: str):
    snap = db.client().collection(db.MIQAATS).document(miqaat_id).get()
    if not snap.exists:
        return "miqaat not found", 404
    if snap.to_dict().get("priority_id") != miqaats.HOSTED_PRIORITY_ID:
        return "only hosted miqaats can be edited", 400

    form = request.form
    title = form.get("title", "").strip()
    description = form.get("description", "").strip()
    phase = form.get("phase", "day")

    errors = []
    if not title:
        errors.append("Title is required.")
    if phase not in ("day", "night"):
        errors.append("Phase must be day or night.")

    recurrence_type, fields, recurrence_errors = _parse_recurrence_form(form)
    errors += recurrence_errors

    if errors:
        return render_template(
            "edit_miqaat_form.html",
            miqaat_id=miqaat_id,
            month_names=MONTH_NAMES,
            weekday_names=miqaats.WEEKDAY_NAMES,
            error=" ".join(errors),
            form=form,
            year=form.get("year", type=int),
            priority=form.get("priority", ""),
            city_id=form.get("city_id", ""),
        ), 400

    miqaats.update_hosted(
        miqaat_id,
        title=title,
        description=description or None,
        phase=phase,
        recurrence_type=recurrence_type,
        hijri_month=fields["hijri_month"],
        hijri_day=fields["hijri_day"],
        weekday=fields["weekday"],
        end_hijri_month=fields["end_hijri_month"],
        end_hijri_day=fields["end_hijri_day"],
    )

    return redirect(url_for(
        "index",
        year=form.get("year", type=int),
        priority=form.get("priority", ""),
        city_id=form.get("city_id", ""),
    ))


def _bulk_edit_rows_with_thals(hijri_year: int) -> list[dict]:
    rows = miqaats.list_hosted(hijri_year)
    niyaz_by_key = niyaz.all_records()
    for row in rows:
        if row["occurrence_date"]:
            record = niyaz_by_key.get(f"{row['id']}__{row['occurrence_date']}")
            row["thals"] = record.get("thals") if record else None
            row["thals_is_default"] = False
        else:
            row["thals"] = row["default_thals"]
            row["thals_is_default"] = True
    return rows


@app.get("/miqaats/bulk-edit")
@auth.login_required
def bulk_edit_miqaats_form():
    hijri_year = request.args.get("year", type=int) or HijriDate.from_gregorian(date.today()).year
    return render_template(
        "bulk_edit_miqaats.html",
        rows=_bulk_edit_rows_with_thals(hijri_year),
        error=None,
        hosted_priority_id=miqaats.HOSTED_PRIORITY_ID,
        hijri_year=hijri_year,
    )


@app.post("/miqaats/bulk-edit")
@auth.login_required
def save_bulk_edit_miqaats():
    form = request.form
    hijri_year = form.get("year", type=int) or HijriDate.from_gregorian(date.today()).year
    ids = form.getlist("id")
    titles = form.getlist("title")
    descriptions = form.getlist("description")
    phases = form.getlist("phase")
    occurrence_dates = form.getlist("occurrence_date")
    thals_list = form.getlist("thals")
    recurrence_texts = form.getlist("recurrence_text")

    updates = []
    errors = []
    for miqaat_id, title, description, phase, occurrence_date, thals_raw, recurrence_text in zip(
        ids, titles, descriptions, phases, occurrence_dates, thals_list, recurrence_texts
    ):
        title = title.strip()
        description = description.strip()
        thals_raw = thals_raw.strip()
        recurrence_text = recurrence_text.strip()
        if not title:
            errors.append("Title is required for every row.")
        if phase not in ("day", "night"):
            errors.append("Phase must be day or night for every row.")
        if thals_raw and not thals_raw.isdigit():
            errors.append("Thals must be a whole number.")

        recurrence = miqaats.parse_recurrence_text(recurrence_text)
        if recurrence is None:
            errors.append(f"Couldn't understand the recurrence \"{recurrence_text}\" for {title or miqaat_id}.")

        updates.append({
            "id": miqaat_id, "title": title, "description": description or None, "phase": phase,
            "occurrence_date": occurrence_date, "thals_raw": thals_raw,
            "recurrence_text": recurrence_text, "recurrence": recurrence,
        })

    errors = list(dict.fromkeys(errors))

    if errors:
        rows = [
            {
                "id": u["id"], "title": u["title"], "description": u["description"] or "", "phase": u["phase"],
                "recurrence_summary": u["recurrence_text"],
                "occurrence_date": miqaats.occurrence_date_for_year(u["recurrence"], hijri_year) if u["recurrence"] else u["occurrence_date"],
                "thals": int(u["thals_raw"]) if u["thals_raw"] else None,
            }
            for u in updates
        ]
        for row in rows:
            if isinstance(row["occurrence_date"], date):
                row["occurrence_date"] = row["occurrence_date"].isoformat()
            row["thals_is_default"] = not row["occurrence_date"]
        return render_template(
            "bulk_edit_miqaats.html", rows=rows, error=" ".join(errors),
            hosted_priority_id=miqaats.HOSTED_PRIORITY_ID, hijri_year=hijri_year,
        ), 400

    miqaats.bulk_update_hosted([
        {
            "id": u["id"], "title": u["title"], "description": u["description"], "phase": u["phase"], "recurrence": u["recurrence"],
            **({"default_thals": int(u["thals_raw"]) if u["thals_raw"] else None} if u["recurrence"]["recurrence_type"] == "weekly" else {}),
        }
        for u in updates
    ])
    for u in updates:
        # Recompute from the just-parsed recurrence (not the hidden field captured
        # at page-load) so a date change and a thals change in the same save land
        # on the correct occurrence.
        occurrence_date = miqaats.occurrence_date_for_year(u["recurrence"], hijri_year)
        if occurrence_date:
            niyaz.set_thals(u["id"], occurrence_date.isoformat(), int(u["thals_raw"]) if u["thals_raw"] else None)

    return redirect(url_for("bulk_edit_miqaats_form", year=hijri_year))


def _move_date_context(miqaat_id: str, hijri_year: int, data: dict, *, current_month=None, current_day=None, error=None) -> dict:
    override = (data.get("date_overrides") or {}).get(str(hijri_year))
    return {
        "miqaat_id": miqaat_id,
        "title": data.get("title", ""),
        "hijri_year": hijri_year,
        "original_month": data["hijri_month"],
        "original_day": data["hijri_day"],
        "current_month": current_month if current_month is not None else (override["hijri_month"] if override else data["hijri_month"]),
        "current_day": current_day if current_day is not None else (override["hijri_day"] if override else data["hijri_day"]),
        "has_override": override is not None,
        "month_names": MONTH_NAMES,
        "error": error,
    }


@app.get("/miqaats/<miqaat_id>/move/<int:hijri_year>")
@auth.login_required
def move_miqaat_date_form(miqaat_id: str, hijri_year: int):
    snap = db.client().collection(db.MIQAATS).document(miqaat_id).get()
    if not snap.exists:
        return "miqaat not found", 404
    data = snap.to_dict()
    if data.get("priority_id") != miqaats.HOSTED_PRIORITY_ID:
        return "only hosted miqaats can have their date moved", 400
    if data.get("recurrence_type", "hijri") != "hijri":
        return "only a specific-date miqaat can be moved", 400

    return render_template(
        "move_miqaat_date.html",
        **_move_date_context(miqaat_id, hijri_year, data),
        priority=request.args.get("priority", ""),
        city_id=request.args.get("city_id", ""),
    )


@app.post("/miqaats/<miqaat_id>/move/<int:hijri_year>")
@auth.login_required
def save_moved_miqaat_date(miqaat_id: str, hijri_year: int):
    snap = db.client().collection(db.MIQAATS).document(miqaat_id).get()
    if not snap.exists:
        return "miqaat not found", 404
    data = snap.to_dict()
    if data.get("priority_id") != miqaats.HOSTED_PRIORITY_ID:
        return "only hosted miqaats can have their date moved", 400

    form = request.form
    new_month = form.get("hijri_month", type=int)
    new_day = form.get("hijri_day", type=int)

    errors = []
    if new_month is None or not (0 <= new_month <= 11):
        errors.append("Pick a valid Hijri month.")
    else:
        max_day = days_in_month(2, new_month)
        if new_day is None or not (1 <= new_day <= max_day):
            errors.append(f"Hijri day must be between 1 and {max_day} for {MONTH_NAMES[new_month]}.")

    if errors:
        return render_template(
            "move_miqaat_date.html",
            **_move_date_context(miqaat_id, hijri_year, data, current_month=new_month, current_day=new_day, error=" ".join(errors)),
            priority=form.get("priority", ""),
            city_id=form.get("city_id", ""),
        ), 400

    miqaats.set_date_override(miqaat_id, hijri_year, new_month, new_day)

    return redirect(url_for(
        "index",
        year=hijri_year,
        priority=form.get("priority", ""),
        city_id=form.get("city_id", ""),
    ))


@app.post("/miqaats/<miqaat_id>/move/<int:hijri_year>/reset")
@auth.login_required
def reset_moved_miqaat_date(miqaat_id: str, hijri_year: int):
    try:
        miqaats.clear_date_override(miqaat_id, hijri_year)
    except ValueError as exc:
        return str(exc), 400

    return redirect(url_for(
        "index",
        year=hijri_year,
        priority=request.form.get("priority", ""),
        city_id=request.form.get("city_id", ""),
    ))


@app.get("/miqaats/<miqaat_id>/niyaz/<gregorian_date>")
@auth.login_required
def niyaz_form(miqaat_id: str, gregorian_date: str):
    try:
        datetime.strptime(gregorian_date, "%Y-%m-%d")
    except ValueError:
        return "date must be in YYYY-MM-DD format", 400

    snap = db.client().collection(db.MIQAATS).document(miqaat_id).get()
    if not snap.exists:
        return "miqaat not found", 404

    record = niyaz.get(miqaat_id, gregorian_date)
    line_items = (record or {}).get("line_items") or [{"label": name, "amount": None} for name in niyaz.get_default_line_item_labels()]
    menu_items = (record or {}).get("menu_items") or [{"label": name, "details": "", "caterer_id": None} for name in niyaz.get_default_menu_item_labels()]
    caterer_expenses = (record or {}).get("caterer_expenses") or []

    return render_template(
        "niyaz_form.html",
        miqaat_id=miqaat_id,
        miqaat_title=snap.to_dict().get("title", ""),
        gregorian_date=gregorian_date,
        record=record,
        line_items=line_items,
        menu_items=menu_items,
        caterer_expenses=caterer_expenses,
        caterers=caterers.list_all(),
        error=None,
        active_tab=request.args.get("tab", "finance"),
        year=request.args.get("year", type=int),
        priority=request.args.get("priority", ""),
        city_id=request.args.get("city_id", ""),
    )


@app.post("/miqaats/<miqaat_id>/niyaz/<gregorian_date>")
@auth.login_required
def save_niyaz(miqaat_id: str, gregorian_date: str):
    try:
        datetime.strptime(gregorian_date, "%Y-%m-%d")
    except ValueError:
        return "date must be in YYYY-MM-DD format", 400

    snap = db.client().collection(db.MIQAATS).document(miqaat_id).get()
    if not snap.exists:
        return "miqaat not found", 404
    miqaat_title = snap.to_dict().get("title", "")

    form = request.form
    host_name = form.get("host_name", "").strip()
    host_its = form.get("host_its", "").strip()
    host_email = form.get("host_email", "").strip()
    host_phone = form.get("host_phone", "").strip()
    thals = form.get("thals", type=int)

    line_items = []
    for label, amount in zip(form.getlist("item_label"), form.getlist("item_amount")):
        label = label.strip()
        if not label:
            continue
        try:
            amount_val = float(amount) if amount.strip() else 0.0
        except ValueError:
            amount_val = 0.0
        line_items.append({"label": label, "amount": amount_val})

    caterer_expenses = []
    for caterer_id, amount in zip(form.getlist("caterer_expense_caterer_id"), form.getlist("caterer_expense_amount")):
        caterer_id = caterer_id.strip()
        if not caterer_id:
            continue
        try:
            amount_val = float(amount) if amount.strip() else 0.0
        except ValueError:
            amount_val = 0.0
        caterer = caterers.get(caterer_id)
        caterer_expenses.append({
            "caterer_id": caterer_id,
            "caterer_name": caterer.get("name") if caterer else "",
            "amount": amount_val,
        })

    errors = niyaz.validate(host_name, host_its, host_email, host_phone, thals, line_items)
    if errors:
        existing = niyaz.get(miqaat_id, gregorian_date)
        menu_items = (existing or {}).get("menu_items") or [{"label": name, "details": "", "caterer_id": None} for name in niyaz.get_default_menu_item_labels()]
        return render_template(
            "niyaz_form.html",
            miqaat_id=miqaat_id,
            miqaat_title=miqaat_title,
            gregorian_date=gregorian_date,
            record={"host_name": host_name, "host_its": host_its, "host_email": host_email, "host_phone": host_phone, "thals": thals},
            line_items=line_items or [{"label": name, "amount": None} for name in niyaz.get_default_line_item_labels()],
            menu_items=menu_items,
            caterer_expenses=caterer_expenses,
            caterers=caterers.list_all(),
            error=" ".join(errors),
            active_tab="finance",
            year=form.get("year", type=int),
            priority=form.get("priority", ""),
            city_id=form.get("city_id", ""),
        ), 400

    niyaz.save(
        miqaat_id,
        gregorian_date,
        thals=thals,
        host_name=host_name,
        host_its=host_its,
        host_email=host_email,
        host_phone=host_phone,
        line_items=line_items,
        caterer_expenses=caterer_expenses,
    )

    return redirect(url_for(
        "niyaz_form",
        miqaat_id=miqaat_id,
        gregorian_date=gregorian_date,
        tab="menu",
        year=form.get("year", type=int),
        priority=form.get("priority", ""),
        city_id=form.get("city_id", ""),
    ))


@app.post("/miqaats/<miqaat_id>/niyaz/<gregorian_date>/menu")
@auth.login_required
def save_niyaz_menu(miqaat_id: str, gregorian_date: str):
    try:
        datetime.strptime(gregorian_date, "%Y-%m-%d")
    except ValueError:
        return "date must be in YYYY-MM-DD format", 400

    snap = db.client().collection(db.MIQAATS).document(miqaat_id).get()
    if not snap.exists:
        return "miqaat not found", 404

    form = request.form
    menu_items = []
    for label, details, caterer_id in zip(
        form.getlist("menu_item_label"), form.getlist("menu_item_details"), form.getlist("menu_item_caterer_id")
    ):
        label = label.strip()
        details = details.strip()
        caterer_id = caterer_id.strip()
        if not label and not details:
            continue
        caterer = caterers.get(caterer_id) if caterer_id else None
        menu_items.append({
            "label": label,
            "details": details,
            "caterer_id": caterer_id or None,
            "caterer_name": caterer.get("name") if caterer else None,
        })

    niyaz.save_menu(miqaat_id, gregorian_date, menu_items)

    return redirect(url_for(
        "index",
        year=form.get("year", type=int),
        priority=form.get("priority", ""),
        city_id=form.get("city_id", ""),
    ))


@app.post("/miqaats/<miqaat_id>/niyaz/<gregorian_date>/delete")
@auth.login_required
def delete_niyaz(miqaat_id: str, gregorian_date: str):
    niyaz.delete(miqaat_id, gregorian_date)
    return redirect(url_for(
        "index",
        year=request.form.get("year", type=int),
        priority=request.form.get("priority", ""),
        city_id=request.form.get("city_id", ""),
    ))


@app.get("/miqaats/<miqaat_id>/niyaz/<gregorian_date>/invoice")
@auth.login_required
def niyaz_invoice(miqaat_id: str, gregorian_date: str):
    snap = db.client().collection(db.MIQAATS).document(miqaat_id).get()
    if not snap.exists:
        return "miqaat not found", 404
    record = niyaz.get(miqaat_id, gregorian_date)
    if not record:
        return redirect(url_for("niyaz_form", miqaat_id=miqaat_id, gregorian_date=gregorian_date))

    return render_template(
        "niyaz_invoice.html",
        miqaat_id=miqaat_id,
        miqaat_title=snap.to_dict().get("title", ""),
        gregorian_date=gregorian_date,
        hijri_date=_hijri_label(gregorian_date),
        record=record,
        cost_rows=niyaz.combined_cost_rows(record.get("line_items") or [], record.get("caterer_expenses") or []),
        total_cost=niyaz.grand_total(record.get("line_items") or [], record.get("caterer_expenses") or []),
        cost_per_thal=niyaz.cost_per_thal(record.get("line_items") or [], record.get("thals"), record.get("caterer_expenses") or []),
        menu_items=_invoice_menu_items(record),
        org_name=org_info.NAME,
        org_address_lines=org_info.ADDRESS_LINES,
        share_link=None,
        share_password=None,
        mail_error=request.args.get("mail_error"),
        mail_sent=request.args.get("mail_sent"),
        year=request.args.get("year", type=int),
        priority=request.args.get("priority", ""),
        city_id=request.args.get("city_id", ""),
    )


@app.get("/miqaats/<miqaat_id>/niyaz/<gregorian_date>/invoice.pdf")
@auth.login_required
def niyaz_invoice_pdf(miqaat_id: str, gregorian_date: str):
    snap = db.client().collection(db.MIQAATS).document(miqaat_id).get()
    if not snap.exists:
        return "miqaat not found", 404
    record = niyaz.get(miqaat_id, gregorian_date)
    if not record:
        return "no Niyaz record for this date", 404

    pdf_bytes = invoice_pdf.build(snap.to_dict().get("title", ""), gregorian_date, record)
    filename = f"niyaz-invoice-{gregorian_date}.pdf"
    return Response(pdf_bytes, mimetype="application/pdf", headers={"Content-Disposition": f"attachment; filename={filename}"})


@app.post("/miqaats/<miqaat_id>/niyaz/<gregorian_date>/email")
@auth.login_required
def niyaz_invoice_email(miqaat_id: str, gregorian_date: str):
    snap = db.client().collection(db.MIQAATS).document(miqaat_id).get()
    if not snap.exists:
        return "miqaat not found", 404
    record = niyaz.get(miqaat_id, gregorian_date)
    if not record:
        return "no Niyaz record for this date", 404
    if not record.get("host_email"):
        return redirect(url_for(
            "niyaz_invoice", miqaat_id=miqaat_id, gregorian_date=gregorian_date,
            mail_error="Add a host email under Finance before sending.",
        ))

    miqaat_title = snap.to_dict().get("title", "")
    try:
        mailer.send_invoice(record["host_email"], miqaat_title, gregorian_date, _hijri_label(gregorian_date), record)
    except mailer.NotConfigured as exc:
        return redirect(url_for("niyaz_invoice", miqaat_id=miqaat_id, gregorian_date=gregorian_date, mail_error=str(exc)))
    except Exception as exc:
        return redirect(url_for("niyaz_invoice", miqaat_id=miqaat_id, gregorian_date=gregorian_date, mail_error=f"Failed to send: {exc}"))

    return redirect(url_for("niyaz_invoice", miqaat_id=miqaat_id, gregorian_date=gregorian_date, mail_sent="1"))


@app.post("/miqaats/<miqaat_id>/niyaz/<gregorian_date>/share")
@auth.login_required
def niyaz_invoice_share(miqaat_id: str, gregorian_date: str):
    snap = db.client().collection(db.MIQAATS).document(miqaat_id).get()
    if not snap.exists:
        return "miqaat not found", 404
    if not niyaz.get(miqaat_id, gregorian_date):
        return "no Niyaz record for this date", 404

    token, password = niyaz.create_share(miqaat_id, gregorian_date)
    record = niyaz.get(miqaat_id, gregorian_date)

    return render_template(
        "niyaz_invoice.html",
        miqaat_id=miqaat_id,
        miqaat_title=snap.to_dict().get("title", ""),
        gregorian_date=gregorian_date,
        hijri_date=_hijri_label(gregorian_date),
        record=record,
        cost_rows=niyaz.combined_cost_rows(record.get("line_items") or [], record.get("caterer_expenses") or []),
        total_cost=niyaz.grand_total(record.get("line_items") or [], record.get("caterer_expenses") or []),
        cost_per_thal=niyaz.cost_per_thal(record.get("line_items") or [], record.get("thals"), record.get("caterer_expenses") or []),
        menu_items=_invoice_menu_items(record),
        org_name=org_info.NAME,
        org_address_lines=org_info.ADDRESS_LINES,
        share_link=url_for("public_invoice", token=token, _external=True),
        share_password=password,
        mail_error=None,
        mail_sent=None,
        year=request.form.get("year", type=int),
        priority=request.form.get("priority", ""),
        city_id=request.form.get("city_id", ""),
    )


def _public_invoice_context(record: dict) -> dict:
    snap = db.client().collection(db.MIQAATS).document(record["miqaat_id"]).get()
    return {
        "miqaat_title": snap.to_dict().get("title", "") if snap.exists else "",
        "gregorian_date": record["gregorian_date"],
        "hijri_date": _hijri_label(record["gregorian_date"]),
        "record": record,
        "cost_rows": niyaz.combined_cost_rows(record.get("line_items") or [], record.get("caterer_expenses") or []),
        "total_cost": niyaz.grand_total(record.get("line_items") or [], record.get("caterer_expenses") or []),
        "cost_per_thal": niyaz.cost_per_thal(record.get("line_items") or [], record.get("thals"), record.get("caterer_expenses") or []),
        "menu_items": _invoice_menu_items(record),
        "org_name": org_info.NAME,
        "org_address_lines": org_info.ADDRESS_LINES,
    }


@app.get("/invoice/<token>")
def public_invoice(token: str):
    record = niyaz.get_by_token(token)
    if not record:
        return "This link is no longer valid.", 404
    if not session.get(f"invoice_access_{token}"):
        return render_template("public_invoice_login.html", token=token, error=None)
    return render_template("public_invoice.html", token=token, **_public_invoice_context(record))


@app.post("/invoice/<token>")
def public_invoice_login(token: str):
    record = niyaz.get_by_token(token)
    if not record:
        return "This link is no longer valid.", 404
    if not niyaz.verify_share_password(record, request.form.get("password", "")):
        return render_template("public_invoice_login.html", token=token, error="Incorrect password."), 400

    session[f"invoice_access_{token}"] = True
    return render_template("public_invoice.html", token=token, **_public_invoice_context(record))


@app.get("/invoice/<token>/pdf")
def public_invoice_pdf(token: str):
    record = niyaz.get_by_token(token)
    if not record or not session.get(f"invoice_access_{token}"):
        return "Not authorized.", 403

    context = _public_invoice_context(record)
    pdf_bytes = invoice_pdf.build(context["miqaat_title"], context["gregorian_date"], record)
    filename = f"niyaz-invoice-{context['gregorian_date']}.pdf"
    return Response(pdf_bytes, mimetype="application/pdf", headers={"Content-Disposition": f"attachment; filename={filename}"})


@app.get("/calendar")
@auth.login_required
def calendar_view():
    today = date.today()
    year = request.args.get("year", type=int) or today.year
    month = request.args.get("month", type=int) or today.month
    month = max(1, min(12, month))

    entries_by_date = _month_payload(year, month)
    weeks = []
    for week in pycal.Calendar(firstweekday=6).monthdayscalendar(year, month):
        row = []
        for day_num in week:
            if day_num == 0:
                row.append(None)
            else:
                day = date(year, month, day_num)
                iso = day.isoformat()
                hijri = HijriDate.from_gregorian(day)
                row.append({
                    "day": day_num,
                    "iso": iso,
                    "weekday_short": day.strftime("%a"),
                    "entries": entries_by_date.get(iso, []),
                    "hijri_year": hijri.year,
                    "hijri_label": f"{hijri.day} {hijri.month_name_short}",
                })
        weeks.append(row)

    prev_month, prev_year = (12, year - 1) if month == 1 else (month - 1, year)
    next_month, next_year = (1, year + 1) if month == 12 else (month + 1, year)

    return render_template(
        "calendar.html",
        year=year,
        month=month,
        month_name=date(year, month, 1).strftime("%B"),
        prev_year=prev_year, prev_month=prev_month, prev_month_name=date(prev_year, prev_month, 1).strftime("%B"),
        next_year=next_year, next_month=next_month, next_month_name=date(next_year, next_month, 1).strftime("%B"),
        weeks=weeks,
        weekday_headers=["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"],
        today_iso=today.isoformat(),
    )


CSV_COLUMNS = [
    ("date", "Gregorian Date"),
    ("day", "Day"),
    ("hijri_date", "Hijri Date"),
    ("sunrise", "Sunrise"),
    ("sunset", "Sunset"),
    ("miqaat", "Miqaat"),
    ("description", "Description"),
    ("phase", "Phase"),
    ("priority", "Priority"),
    ("priority_name", "Priority Name"),
    ("niyaz_host_name", "Niyaz Host Name"),
    ("niyaz_host_its", "Niyaz Host ITS"),
    ("niyaz_host_email", "Niyaz Host Email"),
    ("niyaz_host_phone", "Niyaz Host Phone"),
    ("niyaz_thals", "Niyaz Thals"),
    ("niyaz_total_cost", "Niyaz Total Cost"),
    ("niyaz_cost_per_thal", "Niyaz Cost per Thal"),
]
_DEFAULT_CSV_COLUMNS = [key for key, _ in CSV_COLUMNS]


def _csv_row_value(key: str, entry: dict, hijri_str: str, sun_times: dict, m: dict, priority_names: dict, niyaz_record: dict | None):
    if key == "date":
        return entry["gregorian_date"]
    if key == "day":
        return entry["day_name"]
    if key == "hijri_date":
        return hijri_str
    if key == "sunrise":
        return sun_times.get("sunrise") or ""
    if key == "sunset":
        return sun_times.get("sunset") or ""
    if key == "miqaat":
        return m["title"]
    if key == "description":
        return m["description"] or ""
    if key == "phase":
        return m["phase"]
    if key == "priority":
        return m["priority_id"]
    if key == "priority_name":
        return priority_names.get(m["priority_id"], "")
    if not niyaz_record:
        return ""
    if key == "niyaz_host_name":
        return niyaz_record.get("host_name", "")
    if key == "niyaz_host_its":
        return niyaz_record.get("host_its", "")
    if key == "niyaz_host_email":
        return niyaz_record.get("host_email", "")
    if key == "niyaz_host_phone":
        return niyaz_record.get("host_phone", "")
    if key == "niyaz_thals":
        return niyaz_record.get("thals", "")
    if key == "niyaz_total_cost":
        return f"{niyaz.grand_total(niyaz_record.get('line_items') or [], niyaz_record.get('caterer_expenses') or []):.2f}"
    if key == "niyaz_cost_per_thal":
        value = niyaz.cost_per_thal(
            niyaz_record.get("line_items") or [], niyaz_record.get("thals"), niyaz_record.get("caterer_expenses") or []
        )
        return f"{value:.2f}" if value is not None else ""
    return ""


@app.get("/settings/export")
@auth.admin_required
def export_csv_page():
    saved = export_settings.get()
    selected = saved.get("columns") or _DEFAULT_CSV_COLUMNS
    return render_template(
        "export.html",
        columns=CSV_COLUMNS,
        selected_columns=set(selected),
        min_thals=saved.get("min_thals"),
    )


@app.post("/settings/export")
@auth.admin_required
def save_export_settings():
    selected_columns = [key for key in request.form.getlist("columns") if key in dict(CSV_COLUMNS)] or _DEFAULT_CSV_COLUMNS
    min_thals = request.form.get("min_thals", type=int)
    export_settings.save(selected_columns, min_thals)
    return redirect(url_for("settings.index"))


@app.get("/download.csv")
@auth.admin_required
def download_csv():
    hijri_year, priority, city = _resolve_year_view_args()
    entries = _year_payload(hijri_year, priority, city)
    priority_names = {pid: p["name"] for pid, p in db.all_priorities().items()}
    niyaz_by_key = niyaz.all_records()

    saved = export_settings.get()
    selected_columns = [key for key in (saved.get("columns") or _DEFAULT_CSV_COLUMNS) if key in dict(CSV_COLUMNS)] or _DEFAULT_CSV_COLUMNS
    min_thals = saved.get("min_thals")
    column_labels = dict(CSV_COLUMNS)

    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow([column_labels[key] for key in selected_columns])
    for entry in entries:
        hijri = entry["hijri_date"]
        hijri_str = f"{hijri['day']} {hijri['month_name']} {hijri['year']}H"
        sun_times = entry.get("sun") or {}
        for m in entry["miqaats"]:
            niyaz_record = niyaz_by_key.get(f"{m['id']}__{entry['gregorian_date']}") if m.get("id") else None
            if min_thals is not None:
                if not niyaz_record or (niyaz_record.get("thals") or 0) < min_thals:
                    continue
            writer.writerow([
                _csv_row_value(key, entry, hijri_str, sun_times, m, priority_names, niyaz_record)
                for key in selected_columns
            ])

    filename = f"miqat-list-{hijri_year}H.csv"
    return Response(
        output.getvalue(),
        mimetype="text/csv",
        headers={"Content-Disposition": f"attachment; filename={filename}"},
    )


@app.get("/api/cities")
@auth.login_required
def api_cities():
    query = request.args.get("q", "")
    return jsonify(cities.search_cities(query))


@app.get("/api/miqats/today")
@auth.login_required
def api_today():
    priority = _parse_priority(request.args.get("priority"))
    city = _resolve_city() if "city_id" in request.args else None
    return jsonify(_day_payload(date.today(), priority, city))


@app.get("/api/miqats/year/<int:year>")
@auth.login_required
def api_by_year(year: int):
    priority = _parse_priority(request.args.get("priority"))
    city = _resolve_city() if "city_id" in request.args else None
    return jsonify(_year_payload(year, priority, city))


@app.get("/api/miqats/<iso_date>")
@auth.login_required
def api_by_date(iso_date: str):
    priority = _parse_priority(request.args.get("priority"))
    city = _resolve_city() if "city_id" in request.args else None
    try:
        gregorian = datetime.strptime(iso_date, "%Y-%m-%d").date()
    except ValueError:
        return jsonify({"error": "date must be in YYYY-MM-DD format"}), 400
    return jsonify(_day_payload(gregorian, priority, city))


if __name__ == "__main__":
    port = int(os.environ.get("PORT", 8080))
    app.run(host="0.0.0.0", port=port, debug=True)
