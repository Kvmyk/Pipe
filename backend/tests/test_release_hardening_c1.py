"""Regresje z audytu przed wydaniem (obszar C: sekrety, pamiec, warsztat, MCP, /web, internet, audit log)."""

from __future__ import annotations

import json
import os
import stat
import time

import pytest

from backend.core import memory


# ─── 1. Redakcja sekretow ───────────────────────────────────────────────────

LEAKS = [
    '{"password": "hunter2hunter2"}',
    '"secretKey": "supersecretvalue"',
    "define( 'DB_PASSWORD', 'supersecretvalue' );",
    "define('AUTH_KEY', 'put-your-unique-phrase-here-xyz');",
    "'password' => 'supersecretvalue',",
    "DB_PASS=supersecretvalue",
    "MYSQL_PWD=supersecretvalue",
    "spring.datasource.password=supersecretvalue",
    "client-secret: supersecretvalue",
    "<password>supersecretvalue</password>",
    "requirepass supersecretvalue",
    "Authorization: Bearer abcdefghijklmnopqrstuvwxyz123456",
    "PRIVATE_KEY=abcdefghijklmnop1234",
    "github_pat_11ABCDEFG0abcdefghijklmnopqrstuvwxyz",
    "glpat-abcdefghijklmnopqrst",
    "sk_" "live_abcdefghijklmnopqrstuvwx",
    "hf_abcdefghijklmnopqrstuvwxyzABCDEF",
    "GOCSPX-abcdefghijklmnopqrstuv",
    "1//0gabcdefghijklmnopqrstuvwxyz",
]


@pytest.mark.parametrize("text", LEAKS)
def test_redaction_covers_quoted_keys_and_token_prefixes(text):
    redacted, count = memory.redact_secrets(text)
    assert count >= 1 and memory.REDACTION_MARK in redacted
    assert "supersecretvalue" not in redacted and "abcdefghijklmnop" not in redacted
    assert memory.find_secret(text)                      # te same wzorce blokuja zapis do pamieci


def test_mcp_secrets_file_is_redacted():
    stored = {"MCP_GOOGLE_CLIENT_SECRET": "GOCSPX-abcdefghijklmnopqrstuv",
              "MCP_GOOGLE_REFRESH_TOKEN": "1//0gabcdefghijklmnopqrstuvwxyz",
              "MCP_GRAFANA": "plainvaluewithoutprefix123"}
    redacted, _ = memory.redact_secrets(json.dumps(stored, indent=1))
    assert "abcdefghij" not in redacted and "plainvaluewithoutprefix123" not in redacted
    assert "MCP_GRAFANA" in redacted                     # nazwa zostaje — model wie, ze klucz istnieje


@pytest.mark.parametrize("text", [
    "bypass_cache=enabled123", "compass=northnorth", "Author: Jakub Kamionka <x@y.z>",
    "PASSENGER_APP_ENV=production", "password: ${DB_PASSWORD}", '"password": "<set-me>"',
    'auth_basic "Restricted Area";', "PASS_MAX_DAYS   99999",
])
def test_redaction_leaves_ordinary_text(text):
    assert memory.redact_secrets(text) == (text, 0)


@pytest.mark.parametrize("text", ["a" * 24_000, "a_" * 12_000, "_-." * 8_000, "pass_" * 5_000,
                                  ("x" * 30 + "_") * 800])
def test_redaction_is_fast_on_long_runs(text):
    started = time.monotonic()
    memory.redact_secrets(text)
    memory.find_secret(text)
    assert time.monotonic() - started < 1.5               # wczesniej 'a'*24000 zajmowalo ~8 s (URL z haslem)


def test_url_credentials_still_redacted():
    text = "postgres://user:hunter2@db/x mysql+pymysql://root:pw123@h"
    redacted, count = memory.redact_secrets(text)
    assert count == 2 and "hunter2" not in redacted and "pw123" not in redacted


# ─── 10. Prawa plikow w DATA_DIR ────────────────────────────────────────────

@pytest.mark.skipif(os.name != "posix", reason="prawa plikow POSIX")
def test_atomic_write_with_mode_never_creates_readable_temp(tmp_path, monkeypatch):
    created = []
    real_open = os.open

    def spy(path, flags, mode=0o777, *args, **kwargs):
        created.append((str(path), mode))
        return real_open(path, flags, mode, *args, **kwargs)

    monkeypatch.setattr(os, "open", spy)
    target = tmp_path / "keys.json"
    (tmp_path / "keys.json.tmp").write_text("stary")             # stary plik tymczasowy z szerszymi prawami
    os.chmod(tmp_path / "keys.json.tmp", 0o644)
    memory._write_atomic(target, '{"k": 1}', mode=0o600)
    assert created and created[0][1] == 0o600
    assert stat.S_IMODE(target.stat().st_mode) == 0o600
    assert target.read_text() == '{"k": 1}'


@pytest.mark.skipif(os.name != "posix", reason="prawa plikow POSIX")
def test_secret_stores_are_0600_and_data_dir_0700(tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "data"))
    from backend.core.mcp import registry

    memory.secure_data_dir()
    assert stat.S_IMODE((tmp_path / "data").stat().st_mode) == 0o700
    registry.set_secret("MCP_TEST", "value")
    assert stat.S_IMODE(registry.secrets_path().stat().st_mode) == 0o600
    registry.add_server("demo", {"command": "npx", "args": ["-y", "pkg"]})
    assert stat.S_IMODE(registry.config_path().stat().st_mode) == 0o600
