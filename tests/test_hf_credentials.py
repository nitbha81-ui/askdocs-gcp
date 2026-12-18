"""
NEW: the Hugging Face path - a service account key arriving as the secret GCP_SA_KEY_JSON
becomes a private key file that Application Default Credentials can use.
"""

import json
import os
import stat

import pytest

from app import config

FAKE_KEY = {"type": "service_account", "project_id": "demo-project", "client_email": "askdocs-sa@demo-project.iam.gserviceaccount.com"}


@pytest.fixture()
def clean_env(monkeypatch):
    for k in ("GCP_SA_KEY_JSON", "GOOGLE_APPLICATION_CREDENTIALS", "GOOGLE_CLOUD_PROJECT"):
        monkeypatch.delenv(k, raising=False)
    return monkeypatch


def test_no_secret_does_nothing(clean_env):
    config._key_from_env()
    assert "GOOGLE_APPLICATION_CREDENTIALS" not in os.environ


def test_secret_becomes_private_key_file(clean_env):
    clean_env.setenv("GCP_SA_KEY_JSON", json.dumps(FAKE_KEY, indent=2))  # multi-line, as pasted
    config._key_from_env()
    path = os.environ["GOOGLE_APPLICATION_CREDENTIALS"]
    try:
        assert json.load(open(path)) == FAKE_KEY
        if os.name != "nt":  # Windows has no POSIX file modes
            assert stat.S_IMODE(os.stat(path).st_mode) == 0o600
        assert os.environ["GOOGLE_CLOUD_PROJECT"] == "demo-project"
    finally:
        os.remove(path)


def test_existing_credentials_win(clean_env):
    clean_env.setenv("GCP_SA_KEY_JSON", json.dumps(FAKE_KEY))
    clean_env.setenv("GOOGLE_APPLICATION_CREDENTIALS", "/somewhere/else.json")
    config._key_from_env()
    assert os.environ["GOOGLE_APPLICATION_CREDENTIALS"] == "/somewhere/else.json"


def test_bad_json_fails_loudly(clean_env):
    clean_env.setenv("GCP_SA_KEY_JSON", "not json")
    with pytest.raises(RuntimeError, match="not valid JSON"):
        config._key_from_env()
