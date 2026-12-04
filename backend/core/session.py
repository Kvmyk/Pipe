"""
Obiekty danych dla agenta — sesja i żądania potwierdzenia.
"""

from __future__ import annotations

import secrets
import uuid
from dataclasses import dataclass, field
from typing import Any, AsyncIterator, Awaitable, Callable, Literal


@dataclass
class ConfirmationRequest:
    """Zdefiniowany w locie, gdy agent potrzebuje potwierdzenia od użytkownika."""

    tool_call_id: str
    tool_name: str
    command: str
    classification: Literal["confirm"]
    # Dla write_file — przechowuje ścieżkę (lokalną, widzianą przez proces Pipe) i zawartość
    file_path: str | None = None
    file_content: str | None = None
    # Operacja, ktora nie jest komenda shell (np. dodanie celu albo rutyny) —
    # wykonywana po TAK zamiast `command`, ktore wtedy jest tylko opisem.
    action: Callable[[], Awaitable[str]] | None = None
    # Plan bezpiecznika (core/safety.py) pokazany w potwierdzeniu: kopie, sprawdzenia,
    # weryfikacja. Wykonywany jest dokladnie ten plan, ktory widzial uzytkownik.
    plan: Any = None
    # Dluga operacja z wlasnym bezpiecznikiem (latki: core/patching.py) — po TAK zamiast `action`: zdarzenia
    # postepu na biezaco, na koncu safety.Outcome z wynikiem dla modelu.
    stream: Callable[[], AsyncIterator[Any]] | None = None
    # Dzialanie na schemacie (events.Activity w fazie "wait") — po TAK interfejs webowy dostaje jego ciag dalszy.
    activity: Any = None
    # Komenda docelowa, gdy `command` ja opakowuje (ssh/docker exec celu, kontener pomocniczy hosta); `remote` —
    # wykonuje sie na zdalnym celu (bez kopii plikow po stronie Pipe).
    inner: str | None = None
    remote: bool = False
    # Samodzielnosc (core/autonomy.py): True — rutyna, Pipe wykonuje bez pytania; False — zawsze pyta;
    # None — o komendzie i zapisie pliku decyduja reguly, operacja narzedzia (`action`/`stream`) pyta.
    auto: bool | None = None
    confirm_id: str = field(default_factory=lambda: secrets.token_hex(8), init=False)


class ConfirmationPrompt(str):
    """Tekst podgladu powiazany z jedna oczekujaca operacja."""

    def __new__(cls, text: str, confirm_id: str):
        prompt = super().__new__(cls, text)
        prompt.confirm_id = confirm_id
        return prompt


@dataclass
class Session:
    """Sesja użytkownika z historią wiadomości."""

    session_id: str = field(default_factory=lambda: str(uuid.uuid4()))
    interface: str = "cli"
    messages: list[dict[str, Any]] = field(default_factory=list)
    pending_confirmation: ConfirmationRequest | None = None
    cwd: str = "/"
    # Historie rozmow workerow (nazwa -> wiadomosci) — agent moze wrocic do workera
    workers: dict[str, list[dict[str, Any]]] = field(default_factory=dict)
    # Sesje techniczne (rutyny, workery) nie ucza sie stylu uzytkownika
    learns_vibe: bool = True
    # Kto zalozyl sesje (tozsamosc z tokenu) i z jaka rola: admin | viewer (tylko odczyty)
    owner: str = ""
    role: str = "admin"
    # Tryb YOLO (/yolo): operacje wymagajace potwierdzenia wykonuja sie bez pytania — tylko admin,
    # tylko ta sesja, domyslnie wylaczony i zapominany przy restarcie backendu.
    yolo: bool = False
    # Adresy z web_search oraz flaga nieufnych danych (np. strona, zalacznik albo raport
    # badania). YOLO i samodzielnosc czekaja na nastepna wiadomosc uzytkownika.
    web_urls: set[str] = field(default_factory=set)
    web_tainted: bool = False
    # Narzedzia na zadanie (core/toolsets.py): grupy, ktorych pelne opisy model dostaje w tej rozmowie.
    tool_groups: set[str] = field(default_factory=lambda: {"core"})

    @property
    def runs_yolo(self) -> bool:
        return self.yolo and self.role == "admin"

    @property
    def yolo_now(self) -> bool:
        """YOLO w tej chwili: wstrzymane, gdy w tej turze model czytal tresc z internetu (prompt injection)."""
        return self.runs_yolo and not self.web_tainted

    @property
    def runs_auto(self) -> bool:
        """Samodzielnosc (core/autonomy.py): rutynowe zmiany bez pytania — admin, AUTONOMY wlaczone (domyslnie)."""
        from backend.config import settings
        return settings.AUTONOMY and self.role == "admin"

    @property
    def auto_now(self) -> bool:
        """Samodzielnosc w tej chwili: wstrzymana jak YOLO, gdy w tej turze model czytal tresc z zewnatrz."""
        return self.runs_auto and not self.web_tainted

    @property
    def is_telegram(self) -> bool:
        return self.interface.lower().startswith("telegram")

    @property
    def user_key(self) -> str:
        """Klucz uzytkownika dla VIBE: `cli`, `telegram-123`."""
        from backend.core.memory import vibe_key
        return vibe_key(self.interface)

    @property
    def system_prompt(self) -> str:
        """
        System prompt dla LLM. Kolejnosc od najbardziej stalego do najbardziej
        zmiennego — providerzy cache'uja najdluzszy niezmieniony prefiks:
        baza -> tryb dzialania -> pamiec (SERVER.md, DIRECTORY, skille, VIBE)
        -> alerty czuwania -> katalog roboczy (zmienia sie najczesciej).
        """
        from backend.config import settings
        from backend.core.i18n import prompt, tr
        from backend.core import runtime, views
        from backend.core.memory import prompt_context
        from backend.core.watch import prompt_alerts

        base = prompt("TELEGRAM_SYSTEM_PROMPT" if self.is_telegram else "BASE_SYSTEM_PROMPT")
        return (
            base
            + tr("\n\n--- SRODOWISKO ---\n", "\n\n--- ENVIRONMENT ---\n") + runtime.describe()
            + prompt("workspace_block")(settings.WORKSPACE_DIR, settings.WORKSPACE_AUTONOMY)
            + prompt_context(self.user_key if self.role == "admin" else None)
            + _mcp_block()
            + prompt_alerts()
            + (prompt("VIEWER_BLOCK") if self.role == "viewer" else "")
            + (prompt("OBSERVE_BLOCK") if runtime.observe() else "")
            + (prompt("SIMPLE_VIEW_BLOCK") if views.is_simple() else "")
            + (prompt("AUTONOMY_BLOCK") if self.runs_auto and not self.yolo_now else "")
            + (prompt("YOLO_BLOCK") if self.yolo_now else "")
            + prompt("cwd_block")(self.cwd, telegram=self.is_telegram)
        )


def _mcp_block() -> str:
    """Lista podlaczonych serwerow MCP (krotka; pelne opisy narzedzi dopiero po load_tools mcp:<serwer>)."""
    try:
        from backend.core.mcp.registry import get_manager
        return get_manager().prompt_block()
    except Exception:
        return ""
