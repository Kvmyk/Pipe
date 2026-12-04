"""
Tokeny klientow z rolami — osobny, odwolywalny token na laptop / osobe.

    python3 -m backend.tokens add laptop-kuba --role admin
    python3 -m backend.tokens add stazysta --role viewer
    python3 -m backend.tokens list
    python3 -m backend.tokens revoke stazysta

Role:
  admin   wszystko (zmiany z potwierdzeniem, /cofnij)
  viewer  tylko odczyty: rozmowa, diagnoza, raporty, wykresy; zadnych zmian ani potwierdzen

Token jest pokazywany raz; w DATA_DIR/tokens.json lezy tylko jego skrot SHA-256.
Obok dzialaja AGENT_TOKEN (admin) i AGENT_VIEWER_TOKEN (viewer) z backend/.env.
Modul uzywa tylko biblioteki standardowej (jak configure.py).
"""

from __future__ import annotations

import argparse
import hashlib
import hmac
import json
import os
import re
import secrets
import sys
import time
from pathlib import Path

from backend.core.i18n import load_env_lang, tr

ROLES = ("admin", "viewer")
_NAME = re.compile(r"^[a-z0-9][a-z0-9_.-]{0,39}$")


def tokens_path() -> Path:
    custom = os.getenv("DATA_DIR", "").strip()
    base = Path(custom) if custom else Path(__file__).resolve().parent / "data"
    return base / "tokens.json"


def _digest(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def load() -> list[dict]:
    try:
        raw = json.loads(tokens_path().read_text(encoding="utf-8"))
        return [t for t in raw if isinstance(t, dict) and t.get("hash") and t.get("role") in ROLES]
    except (OSError, json.JSONDecodeError, TypeError):
        return []


def _closed_marker() -> Path:
    return tokens_path().with_name("tokens.closed")


def _close_open_mode(entries: list) -> bool:
    """
    Token klienta (nie urzadzenia `pipe web`) wylacza tryb otwarty na stale: odwolanie ostatniego nie moze po cichu
    oddac roli admina kazdemu. Zwraca True, gdy wsrod wpisow byl taki token.
    """
    if all(str((t or {}).get("name", "") if isinstance(t, dict) else "").startswith("web-") for t in entries):
        return False
    marker = _closed_marker()
    if not marker.exists():
        try:
            marker.parent.mkdir(parents=True, exist_ok=True)
            marker.touch(mode=0o600)
        except OSError:
            pass                          # np. katalog tylko do odczytu — wpis w tokens.json i tak zamyka tryb
    return True


def had_client_tokens() -> bool:
    """Czy tokeny klientow istnieja albo istnialy. Nieczytelny lub uszkodzony tokens.json liczy sie jak "tak"."""
    if _closed_marker().exists():
        return True
    try:
        raw = json.loads(tokens_path().read_text(encoding="utf-8"))
    except FileNotFoundError:
        return False
    except (OSError, ValueError):
        return True
    return not isinstance(raw, list) or _close_open_mode(raw)


def _save(entries: list[dict]) -> None:
    path = tokens_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(entries, indent=1) + "\n", encoding="utf-8")
    os.chmod(tmp, 0o600)
    tmp.replace(path)


def add(name: str, role: str, *, extra: dict | None = None) -> str:
    """Nowy token (pokazany raz). `extra` — dodatkowe pola wpisu, np. `expires` (czas uniksowy) dla urzadzen
    `pipe web` (core/webaccess.py)."""
    name = (name or "").strip().lower()
    if not _NAME.match(name):
        raise ValueError(tr("Nazwa: male litery, cyfry, '.', '-', '_' (do 40 znakow).",
                            "Name: lowercase letters, digits, '.', '-', '_' (up to 40 characters)."))
    if role not in ROLES:
        raise ValueError(tr(f"Rola: {' albo '.join(ROLES)}.", f"Role: {' or '.join(ROLES)}."))
    entries = [t for t in load() if t.get("name") != name]
    token = secrets.token_urlsafe(24)
    entry = {**(extra or {}), "name": name, "role": role, "hash": _digest(token),
             "created": time.strftime("%Y-%m-%d %H:%M")}
    entries.append(entry)
    _save(entries)
    _close_open_mode(entries)
    return token


def update(name: str, **fields) -> bool:
    """Zmienia pola wpisu (bez skrotu i roli) — np. przesuniecie `expires` urzadzenia po uzyciu."""
    entries = load()
    for entry in entries:
        if entry.get("name") == name:
            entry.update({k: v for k, v in fields.items() if k not in ("hash", "role", "name")})
            _save(entries)
            return True
    return False


def revoke(name: str) -> bool:
    entries = load()
    kept = [t for t in entries if t.get("name") != (name or "").strip().lower()]
    if len(kept) == len(entries):
        return False
    _close_open_mode(entries)             # takze tokeny sprzed znacznika
    _save(kept)
    return True


def match(token: str) -> tuple[str, str] | None:
    """(nazwa, rola) dla tokenu albo None. Porownanie skrotow w stalym czasie."""
    if not token:
        return None
    digest = _digest(token)
    for entry in load():
        if hmac.compare_digest(entry["hash"], digest):
            expires = entry.get("expires")
            if isinstance(expires, (int, float)) and expires < time.time():
                return None                   # urzadzenie pipe web nieuzywane dluzej niz pozwala webaccess
            return entry.get("name", "?"), entry["role"]
    return None


def main(argv: list[str] | None = None) -> int:
    load_env_lang(Path(__file__).resolve().parent / ".env")
    parser = argparse.ArgumentParser(prog="python3 -m backend.tokens", description=tr("Tokeny klientow Pipe z rolami.", "Pipe client tokens with roles."))
    sub = parser.add_subparsers(dest="cmd", required=True)
    add_p = sub.add_parser("add", help=tr("nowy token (pokazany raz)", "new token (shown once)"))
    add_p.add_argument("name")
    add_p.add_argument("--role", choices=ROLES, default="admin")
    sub.add_parser("list", help=tr("lista tokenow (bez wartosci)", "list tokens (without values)"))
    rev = sub.add_parser("revoke", help=tr("odwolaj token", "revoke a token"))
    rev.add_argument("name")
    args = parser.parse_args(argv)
    if args.cmd == "add":
        try:
            token = add(args.name, args.role)
        except ValueError as exc:
            print(tr(f"Blad: {exc}", f"Error: {exc}"), file=sys.stderr)
            return 1
        print(tr(f"Token dla {args.name} (rola {args.role}) — zapisz go teraz, nie da sie go odczytac pozniej:\n{token}",
                 f"Token for {args.name} (role {args.role}) — save it now, it cannot be read later:\n{token}"))
        return 0
    if args.cmd == "list":
        entries = load()
        for entry in entries:
            print(f"{entry['name']:<24} {entry['role']:<7} {tr('utworzony', 'created')} {entry.get('created', '?')}")
        if not entries:
            print(tr("(brak tokenow — dziala AGENT_TOKEN / AGENT_VIEWER_TOKEN z .env)",
                     "(no tokens — AGENT_TOKEN / AGENT_VIEWER_TOKEN from .env apply)"))
        return 0
    if revoke(args.name):
        print(tr(f"Odwolano token {args.name}.", f"Revoked token {args.name}."))
        if had_client_tokens() and all(str(t.get("name", "")).startswith("web-") for t in load()):
            print(tr("Nie zostal zaden token klienta, a tryb otwarty nie wraca. Dostep: AGENT_TOKEN w backend/.env "
                     "albo nowy token (`tokens add`).",
                     "No client token is left and open mode does not come back. For access use AGENT_TOKEN in "
                     "backend/.env or add a new token (`tokens add`)."))
        return 0
    print(tr(f"Nie ma tokenu {args.name}.", f"No token {args.name}."), file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())
