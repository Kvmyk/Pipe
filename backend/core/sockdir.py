"""
Katalogi na gniazda Pipe (gniazdo backendu dla bota Telegrama, gniazdo mostu `/web` dla Caddy).

Dawniej lezaly w /tmp hosta (wspolny, zapisywalny dla wszystkich): lokalny uzytkownik mogl zalozyc katalog
`/tmp/pipe-web` przed Pipe i jako jego wlasciciel podmienic gniazdo — Caddy oddawalby mu ruch publicznej strony
razem z ciasteczkami urzadzen. Teraz domyslnie `/run/pipe` (root, 0700), a kazdy katalog na gniazdo jest
sprawdzany: prawdziwy katalog (nie dowiazanie), wlasciciel = ten proces, bez praw zapisu dla innych.

Bez importu `settings`.
"""

from __future__ import annotations

import os
import stat

from backend.core.i18n import tr

RUN_DIR = "/run/pipe"


class UnsafeSocketDir(RuntimeError):
    """Katalog na gniazdo nalezy do kogos innego albo jest dowiazaniem — Pipe go nie uzyje."""


def default_dir() -> str:
    """`/run/pipe` dla roota (docker, systemd); bez roota (uruchomienie deweloperskie) — prywatny katalog w /tmp."""
    if hasattr(os, "geteuid") and os.geteuid() != 0:
        return f"{os.environ.get('XDG_RUNTIME_DIR') or '/tmp'}/pipe-{os.geteuid()}"
    return RUN_DIR


def _shared_sticky(path: str) -> bool:
    """Wspolny katalog w rodzaju /tmp (sticky, zapisywalny dla wszystkich) — stara konfiguracja AGENT_SOCKET=/tmp/..."""
    try:
        st = os.lstat(path)
    except OSError:
        return False
    return stat.S_ISDIR(st.st_mode) and bool(st.st_mode & stat.S_ISVTX) and bool(st.st_mode & stat.S_IWOTH)


def ensure_private_dir(path: str) -> str:
    """
    Tworzy katalog 0700 (albo sprawdza istniejacy) i zwraca go. Odmawia (UnsafeSocketDir), gdy to dowiazanie, nie
    katalog albo katalog innego uzytkownika — takiego nie da sie bezpiecznie przejac (jego wlasciciel podmieni gniazdo).
    """
    path = os.path.abspath(path)
    parent = os.path.dirname(path)
    if parent and not os.path.isdir(parent):
        os.makedirs(parent, mode=0o755, exist_ok=True)
    try:
        os.mkdir(path, 0o700)
    except FileExistsError:
        pass
    st = os.lstat(path)
    if stat.S_ISLNK(st.st_mode) or not stat.S_ISDIR(st.st_mode):
        raise UnsafeSocketDir(tr(f"{path} nie jest zwyklym katalogiem (dowiazanie?) — usun go i uruchom Pipe ponownie.",
                                 f"{path} is not a plain directory (a symlink?) — remove it and restart Pipe."))
    if hasattr(os, "geteuid") and st.st_uid != os.geteuid():
        raise UnsafeSocketDir(tr(f"{path} nalezy do innego uzytkownika (uid {st.st_uid}) — usun go i uruchom Pipe "
                                 "ponownie.",
                                 f"{path} belongs to another user (uid {st.st_uid}) — remove it and restart Pipe."))
    if stat.S_IMODE(st.st_mode) != 0o700:
        os.chmod(path, 0o700)
    return path


def prepare_socket(socket_path: str) -> None:
    """
    Przed `start_unix_server`: katalog gniazda prywatny (chyba ze to wspolny katalog typu /tmp ze starej konfiguracji —
    wtedy wystarczy sticky bit, a samo gniazdo dostaje 0600), stary plik gniazda usuniety (dowiazanie tez — unlink
    usuwa dowiazanie, nie jego cel).
    """
    parent = os.path.dirname(os.path.abspath(socket_path))
    if not _shared_sticky(parent):
        ensure_private_dir(parent)
    try:
        st = os.lstat(socket_path)
    except FileNotFoundError:
        return
    if not (stat.S_ISSOCK(st.st_mode) or stat.S_ISLNK(st.st_mode)):
        raise UnsafeSocketDir(tr(f"{socket_path} istnieje i nie jest gniazdem — nie nadpisze go.",
                                 f"{socket_path} exists and is not a socket — I will not overwrite it."))
    os.unlink(socket_path)
