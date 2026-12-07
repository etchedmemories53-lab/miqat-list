"""Firestore client and collection names.

Locally (docker-compose), FIRESTORE_EMULATOR_HOST points this at the emulator
with no real credentials. On Cloud Run that env var is unset, so the client
authenticates as the container's attached service account (Application
Default Credentials) - no key either way.
"""

from __future__ import annotations

import os

from google.cloud import firestore

PRIORITIES = "priorities"
MIQAATS = "miqaats"
SPONSORS = "sponsors"
KNOWLEDGE = "knowledge"  # subcollection: sponsors/{id}/knowledge/{doc}
LEADS = "leads"
AI_USAGE = "ai_usage"
RATE_LIMITS = "rate_limits"
TRAFFIC_DAYS = "traffic_days"
TRAFFIC_VISITORS = "traffic_visitors"

_client: firestore.Client | None = None


class ForeignKeyError(ValueError):
    """A write referenced a priorities/{id} document that doesn't exist."""


def client() -> firestore.Client:
    """FIRESTORE_DATABASE picks a named database: in production this app has
    its own database ("mumineen-miqats") inside the etched-memories-app
    project, so it never shares data with the Chicago miqat-list app, which
    uses that project's (default) database."""
    global _client
    if _client is None:
        project = os.environ.get("GOOGLE_CLOUD_PROJECT") or os.environ.get("GCLOUD_PROJECT")
        database = os.environ.get("FIRESTORE_DATABASE") or None
        kwargs = {k: v for k, v in (("project", project), ("database", database)) if v}
        _client = firestore.Client(**kwargs)
    return _client


def all_priorities() -> dict[str, dict]:
    """priority_id -> {"id": ..., "name": ...} for every priority."""
    return {doc.id: {**doc.to_dict(), "id": doc.id} for doc in client().collection(PRIORITIES).stream()}


def require_priority(priority_id: str) -> None:
    if not client().collection(PRIORITIES).document(priority_id).get().exists:
        raise ForeignKeyError(f"priority {priority_id!r} does not exist")
