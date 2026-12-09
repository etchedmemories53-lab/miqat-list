"""Tests run against the Firestore emulator (docker compose run --rm test),
seeded fresh for the session in its own project id."""

import os
import time
import sys
from pathlib import Path

import pytest
import requests

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

os.environ.setdefault("SECRET_KEY", "test")
os.environ.setdefault("AI_USAGE_DISABLED", "1")
os.environ.setdefault("RATE_LIMIT_PER_MIN", "1000000")  # the suite makes many requests a minute; one test lowers it
os.environ["ALLOWED_EMAILS"] = "admin@example.com"
os.environ["DEV_LOGIN_EMAIL"] = "admin@example.com"
os.environ.pop("GEMINI_API_KEY", None)
os.environ.pop("GOOGLE_CLIENT_ID", None)


@pytest.fixture(scope="session", autouse=True)
def seeded():
    host = os.environ["FIRESTORE_EMULATOR_HOST"]
    project = os.environ["GOOGLE_CLOUD_PROJECT"]
    url = f"http://{host}/emulator/v1/projects/{project}/databases/(default)/documents"
    for _ in range(60):  # the emulator takes a while to boot
        try:
            requests.delete(url, timeout=5)
            break
        except requests.ConnectionError:
            time.sleep(1)
    import seed_firestore

    seed_firestore.seed_priorities()
    seed_firestore.seed_miqaats()
    seed_firestore.seed_sponsors(reset=True)
    import miqaats
    import sponsors

    miqaats.invalidate()
    sponsors.invalidate()
    yield


@pytest.fixture()
def client():
    from app import app

    app.config["TESTING"] = True
    return app.test_client()
