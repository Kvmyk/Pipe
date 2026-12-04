"""
Settings — ładowanie konfiguracji z pliku .env
"""

from __future__ import annotations

import os
from pathlib import Path

from dotenv import load_dotenv

from backend.config.providers import LLMConfig, ProviderConfigError, resolve_llm_config

# Załaduj .env z katalogu backendu (lub nadrzędnego)
_env_path = Path(__file__).parent.parent / ".env"
load_dotenv(dotenv_path=_env_path, override=False)

# ─── LLM ────────────────────────────────────────────────────────────────────
# Provider, adres, klucz i model wylicza backend/config/providers.py
# (LLM_PROVIDER + opcjonalne nadpisania LLM_BASE_URL / LLM_MODEL / LLM_API_KEY).
# Blad konfiguracji nie przerywa importu — zglasza go dopiero validate().
try:
    LLM: LLMConfig | None = resolve_llm_config(os.environ)
    _LLM_ERROR: str | None = None
except ProviderConfigError as exc:
    LLM = None
    _LLM_ERROR = str(exc)

# Presety lokalnych providerow (Ollama) wskazuja host.docker.internal — adres hosta
# widziany z kontenera. Poza kontenerem ta nazwa nie istnieje, wiec uzywamy localhost.
if LLM and "host.docker.internal" in LLM.base_url:
    from dataclasses import replace as _replace

    from backend.core import runtime as _runtime

    if _runtime.kind() == "native":
        LLM = _replace(LLM, base_url=LLM.base_url.replace("host.docker.internal", "127.0.0.1"))

LLM_BASE_URL: str = LLM.base_url if LLM else ""
LLM_API_KEY: str = LLM.api_key if LLM else ""
LLM_MODEL: str = LLM.model if LLM else ""

# ─── Security / Audit ───────────────────────────────────────────────────────
# Opcjonalny token autoryzacji. Jesli pusty — serwer nie wymaga tokenu
# (dostep chroniony wylacznie przez tunel SSH / uprawnienia do socketu).
AGENT_TOKEN: str = os.getenv("AGENT_TOKEN", "")
# Token roli viewer (tylko odczyt) — np. dla bota Telegram obslugujacego TELEGRAM_VIEWER_IDS.
AGENT_VIEWER_TOKEN: str = os.getenv("AGENT_VIEWER_TOKEN", "")

AUDIT_LOG_PATH: str = os.getenv("AUDIT_LOG_PATH", "/app/audit.log")

# ─── Socket ─────────────────────────────────────────────────────────────────
# Domyslnie /run/pipe (root, 0700) — nie w /tmp, gdzie kazdy lokalny uzytkownik moze zalozyc plik albo katalog
# przed Pipe (core/sockdir.py). Bez roota (uruchomienie deweloperskie) prywatny katalog w XDG_RUNTIME_DIR albo /tmp.
def _default_socket() -> str:
    from backend.core.sockdir import default_dir
    return f"{default_dir()}/vps-agent.sock"


AGENT_SOCKET: str = os.getenv("AGENT_SOCKET", "") or _default_socket()

# TCP — nasłuchiwanie w wewnątrz kontenera (powinno być 0.0.0.0 by Docker mógł sproxy'ować z hosta)
TCP_HOST: str = os.getenv("TCP_HOST", "0.0.0.0")
TCP_PORT: int = int(os.getenv("TCP_PORT", "7379"))

# ─── Validation ─────────────────────────────────────────────────────────────
def validate() -> None:
    """Rzuca ValueError jeśli brakuje wymaganych ustawień."""
    from backend.core.i18n import tr
    if LLM is None:
        raise ValueError(_LLM_ERROR)
    if LLM.requires_key and not LLM.api_key:
        raise ValueError(tr(
            f"Brak klucza API dla providera {LLM.provider_name}. "
            "Uruchom kreator z katalogu repozytorium: python3 -m backend.configure "
            "(albo ustaw LLM_API_KEY w backend/.env).",
            f"No API key for provider {LLM.provider_name}. "
            "Run the wizard from the repository directory: python3 -m backend.configure "
            "(or set LLM_API_KEY in backend/.env)."
        ))
    if AGENT_VIEWER_TOKEN and not AGENT_TOKEN:
        raise ValueError(tr("AGENT_VIEWER_TOKEN wymaga AGENT_TOKEN — inaczej administrator nie mialby czym sie uwierzytelnic.",
                            "AGENT_VIEWER_TOKEN needs AGENT_TOKEN — otherwise the administrator would have nothing to authenticate with."))
    if AGENT_VIEWER_TOKEN and AGENT_VIEWER_TOKEN == AGENT_TOKEN:
        raise ValueError(tr("AGENT_VIEWER_TOKEN musi byc inny niz AGENT_TOKEN.",
                            "AGENT_VIEWER_TOKEN must differ from AGENT_TOKEN."))
    # W Kubernetesie port jest osiagalny z kazdego poda (ClusterIP), wiec pusty token
    # oznaczalby, ze dowolny pod moze sterowac agentem. Na VPS chroni go tunel SSH.
    from backend.core import runtime
    if not AGENT_TOKEN and runtime.kind() == "kubernetes":
        raise ValueError(tr(
            "Tryb kubernetes wymaga AGENT_TOKEN — bez niego kazdy pod w klastrze moze sterowac agentem. "
            "Ustaw go w sekrecie pipe-env (np. openssl rand -hex 24).",
            "Kubernetes mode requires AGENT_TOKEN — without it any pod in the cluster can control the agent. "
            "Set it in the pipe-env secret (e.g. openssl rand -hex 24)."
        ))


# ─── Petla agenta i komendy ─────────────────────────────────────────────────
def _int(name: str, default: int) -> int:
    try:
        return int(os.getenv(name, str(default)))
    except ValueError:
        return default


AGENT_MAX_ITERATIONS: int = _int("AGENT_MAX_ITERATIONS", 15)
# Ile dni sesje rozmow leza na dysku (DATA_DIR/sessions) i wracaja po restarcie backendu; 0 = bez zapisu.
SESSION_KEEP_DAYS: int = _int("SESSION_KEEP_DAYS", 7)
# Limit dla komend zatwierdzonych przez uzytkownika (apt upgrade, docker build...).
CONFIRMED_COMMAND_TIMEOUT: int = _int("CONFIRMED_COMMAND_TIMEOUT", 900)
# Bezpiecznik: nieudana weryfikacja zmiany plikow konfiguracji -> automatyczne przywrocenie kopii.
SAFE_AUTO_ROLLBACK: bool = os.getenv("SAFE_AUTO_ROLLBACK", "1").strip().lower() not in ("0", "false", "no", "nie")
# Samodzielnosc (core/autonomy.py): rutynowe zmiany (restart, przeladowanie, edycja konfiguracji z kopia, pakiety)
# wykonuja sie bez pytania przez bezpiecznik; o sprawy wazne Pipe pyta. AUTONOMY=0 — pytanie o kazda zmiane.
AUTONOMY: bool = os.getenv("AUTONOMY", "1").strip().lower() not in ("0", "false", "no", "nie")
# Redakcja sekretow w wynikach narzedzi przed wyslaniem do providera LLM.
REDACT_SECRETS: bool = os.getenv("REDACT_SECRETS", "1").strip().lower() not in ("0", "false", "no", "nie")

# ─── Workery ────────────────────────────────────────────────────────────────
# Pusty WORKER_MODEL = ten sam model co agent. Tanszy model = tansze workery.
WORKER_MODEL: str = os.getenv("WORKER_MODEL", "").strip()
WORKER_MAX_ITERATIONS: int = _int("WORKER_MAX_ITERATIONS", 8)
WORKER_TIMEOUT: int = _int("WORKER_TIMEOUT", 240)
MAX_WORKERS: int = _int("MAX_WORKERS", 6)

# ─── Oszczednosc tokenow ────────────────────────────────────────────────────
# lazy (domyslnie): model dostaje opisy grup narzedzi, ktorych rozmowa potrzebuje (core/toolsets.py), reszta
# na zadanie (load_tools); all: wszystkie narzedzia przy kazdym zapytaniu (jak przed v0.39).
TOOLS_MODE: str = "all" if os.getenv("TOOLS_MODE", "lazy").strip().lower() in ("all", "full", "wszystkie") else "lazy"
# Wyniki narzedzi starsze niz tyle tur rozmowy ida do modelu skrocone (0 = zawsze w calosci).
CONTEXT_KEEP_TURNS: int = _int("CONTEXT_KEEP_TURNS", 2)

# ─── Pipe pisze pierwszy: skrzynka, podpowiedzi, badanie alertow ────────────
# Poziom powiadomien: all | important (domyslnie) | critical. Zmienia go tez /powiadomienia (zapis w DATA_DIR).
NOTIFY_LEVEL: str = os.getenv("NOTIFY_LEVEL", "important").strip().lower()
# Cisza nocna, np. 22:00-07:00 (pusta = wylaczona): niekrytyczne wiadomosci czekaja do jej konca.
QUIET_HOURS: str = os.getenv("QUIET_HOURS", "").strip()
# Najwyzej tyle podpowiedzi (prognoza dysku, miejsce do odzyskania...) dziennie z powiadomieniem.
INSIGHTS_PER_DAY: int = _int("INSIGHTS_PER_DAY", 3)
# Co ile sekund Pipe szuka podpowiedzi (0 = wylaczone).
INSIGHTS_INTERVAL: int = _int("INSIGHTS_INTERVAL", 3600)
# Pipe sam bada przyczyne alertu (worker, tylko odczyty) i pisze, co ustalil: critical (domyslnie) | all | off.
AUTO_INVESTIGATE: str = os.getenv("AUTO_INVESTIGATE", "critical").strip().lower()
AUTO_INVESTIGATE_DAILY: int = _int("AUTO_INVESTIGATE_DAILY", 4)

# ─── Warsztat: projekty, ktore Pipe klonuje i uruchamia sam ─────────────────
# Katalog hosta na projekty (w trybie docker /root jest zapisywalny). W nim zapis plikow i kod w izolowanym
# kontenerze nie wymagaja potwierdzenia (WORKSPACE_AUTONOMY=0 — pytanie o kazda operacje).
WORKSPACE_DIR: str = os.getenv("WORKSPACE_DIR", "/root/pipe-workspace").strip() or "/root/pipe-workspace"
WORKSPACE_AUTONOMY: bool = os.getenv("WORKSPACE_AUTONOMY", "1").strip().lower() not in ("0", "false", "no", "nie")
PROJECT_MEMORY: str = os.getenv("PROJECT_MEMORY", "1g").strip() or "1g"
PROJECT_CPUS: str = os.getenv("PROJECT_CPUS", "1").strip() or "1"
PROJECT_EXEC_TIMEOUT: int = _int("PROJECT_EXEC_TIMEOUT", 600)
PROJECT_BUILD_TIMEOUT: int = _int("PROJECT_BUILD_TIMEOUT", 1800)
PROJECT_MAX_MB: int = _int("PROJECT_MAX_MB", 1024)

# ─── Internet (web_search / web_fetch) ──────────────────────────────────────
# on (domyslnie): DuckDuckGo, a gdy nie odpowiada — Wikipedia (bez klucza API); off: agent nie ma dostepu do internetu.
WEB_SEARCH: str = "off" if os.getenv("WEB_SEARCH", "on").strip().lower() in ("0", "off", "false", "no", "nie") else "on"

# ─── VIBE ───────────────────────────────────────────────────────────────────
# Co ile wiadomosci uzytkownika agent odswieza notatke o jego stylu (0 = wylaczone).
VIBE_EVERY: int = _int("VIBE_EVERY", 6)

# ─── Czuwanie (watch) ───────────────────────────────────────────────────────
WATCH_ENABLED: bool = os.getenv("WATCH_ENABLED", "1").strip().lower() not in ("0", "false", "no", "nie")
WATCH_INTERVAL: int = _int("WATCH_INTERVAL", 120)
WATCH_DISK_PCT: int = _int("WATCH_DISK_PCT", 90)
WATCH_MEM_PCT: int = _int("WATCH_MEM_PCT", 92)
WATCH_LOAD_FACTOR: int = _int("WATCH_LOAD_FACTOR", 2)
# Historia pomiarow (wykresy) — probka przy kazdym sprawdzeniu czuwania.
METRICS_KEEP_DAYS: int = _int("METRICS_KEEP_DAYS", 8)
# Migawki stanu hosta ("co sie zmienilo?") — co ile sekund i jak dlugo trzymac.
SNAPSHOT_INTERVAL: int = _int("SNAPSHOT_INTERVAL", 3600)
SNAPSHOT_KEEP_DAYS: int = _int("SNAPSHOT_KEEP_DAYS", 30)
# Sprawdzenia bez konfiguracji: certyfikaty i odpowiedz domen z konfiguracji proxy, swiezosc backupow z DIRECTORY.
CHECKS_INTERVAL: int = _int("CHECKS_INTERVAL", 3600)
WATCH_SITES: bool = os.getenv("WATCH_SITES", "1").strip().lower() not in ("0", "false", "no", "nie")
WATCH_CERT_DAYS: int = _int("WATCH_CERT_DAYS", 14)
WATCH_BACKUP_HOURS: int = _int("WATCH_BACKUP_HOURS", 26)
# Podatnosci w pakietach (core/vulns.py, OSV.dev): pelny skan przy zmianie listy pakietow i co tyle sekund
# (nowe podatnosci w starych pakietach). 0 = wylaczone — wtedy nic nie trafia do OSV.
VULN_INTERVAL: int = _int("VULN_INTERVAL", 6 * 3600)
# Log SSH: alert przy tylu nieudanych logowaniach w 10 min (0 = wylaczone) i przy logowaniu z nowego adresu.
WATCH_SSH_FAILURES: int = _int("WATCH_SSH_FAILURES", 60)
WATCH_SSH_LOGINS: bool = os.getenv("WATCH_SSH_LOGINS", "1").strip().lower() not in ("0", "false", "no", "nie")
# Domeny i sciezki pomijane przez te sprawdzenia (po przecinku).
WATCH_IGNORE: str = os.getenv("WATCH_IGNORE", "")
# Poranny raport (HH:MM, czas serwera); pusty albo "off" wylacza.
DIGEST_TIME: str = os.getenv("DIGEST_TIME", "07:00").strip()


# ─── Webhooki (alerty z zewnatrz) ───────────────────────────────────────────
# 0 = wylaczone. Bez WEBHOOK_TOKEN serwer webhookow nie wystartuje.
WEBHOOK_PORT: int = _int("WEBHOOK_PORT", 0)
WEBHOOK_HOST: str = os.getenv("WEBHOOK_HOST", "127.0.0.1")
WEBHOOK_TOKEN: str = os.getenv("WEBHOOK_TOKEN", "")
WEBHOOK_INVESTIGATE: bool = os.getenv("WEBHOOK_INVESTIGATE", "1").strip().lower() not in ("0", "false", "no", "nie")


# ─── MCP: Pipe jako serwer dla innych agentow (Streamable HTTP) ─────────────
# 0 = wylaczone (most stdio w CLI `pipe --mcp` dziala niezaleznie). Token: jak dla klientow Pipe.
MCP_PORT: int = _int("MCP_PORT", 0)
MCP_HOST: str = os.getenv("MCP_HOST", "127.0.0.1")
# Dodatkowe dozwolone naglowki Origin (po przecinku) — domyslnie tylko localhost.
MCP_ALLOWED_ORIGINS: str = os.getenv("MCP_ALLOWED_ORIGINS", "")


# ─── Koszty LLM ─────────────────────────────────────────────────────────────
def _float(name: str, default: float = 0.0) -> float:
    try:
        return float(os.getenv(name, str(default)).replace(",", "."))
    except ValueError:
        return default


# Ceny w USD za milion tokenow (0 = nieznane — licznik pokazuje wtedy same tokeny).
LLM_PRICE_IN: float = _float("LLM_PRICE_IN")
LLM_PRICE_OUT: float = _float("LLM_PRICE_OUT")
WORKER_PRICE_IN: float = _float("WORKER_PRICE_IN", LLM_PRICE_IN)
WORKER_PRICE_OUT: float = _float("WORKER_PRICE_OUT", LLM_PRICE_OUT)
# Dzienne limity (0 = bez limitu). Po przekroczeniu agent odmawia zapytan do LLM do polnocy.
DAILY_TOKEN_LIMIT: int = _int("DAILY_TOKEN_LIMIT", 0)
DAILY_COST_LIMIT: float = _float("DAILY_COST_LIMIT")
