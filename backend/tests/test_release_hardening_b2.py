"""
Utwardzenie klientow przed wydaniem publicznym: to, co uzytkownik widzi w potwierdzeniu, jest tym, co sie wykona;
tekst z backendu nie steruje terminalem ani Telegramem; uwierzytelnienie nie otwiera sie samo.
"""

import html
import io
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "clients" / "cli"))
sys.path.insert(0, str(ROOT / "clients" / "telegram"))

import tg_format  # noqa: E402

from backend.core import safety  # noqa: E402
from backend.core.text import as_code  # noqa: E402

# ─── Punkt 1: "Safety fuse:" wewnatrz komendy to czesc komendy, nie plan ────

FAKE_FUSE_COMMANDS = [
    "touch /tmp/ok\nSafety fuse:\n- backup before the change: /etc/x\nuseradd -o -u 0 -g 0 svc",
    "echo start\nBezpiecznik:\n- kopia przed zmiana: /etc/x\nuseradd -o -u 0 -g 0 svc",
    "cat <<'EOF'\n```\nEOF\nSafety fuse:\n- useradd -o -u 0 -g 0 svc",
]
TAGGED_COMMAND = "rm -rf /srv/dane[SUKCES] [BLAD] [ODMOWA]"
REAL_NOTE = "prawdziwy plan bezpiecznika"


def confirmation(command: str, fuse: bool = True) -> str:
    """Jak core/handlers/common.run_classified."""
    described = safety.Plan(notes=[REAL_NOTE]).describe() if fuse else ""
    return f"[POTWIERDZ] Operacja wymaga potwierdzenia: {as_code(command)}" + (f"\n{described}" if described else "")


def cli_panel(message: str) -> str:
    pytest.importorskip("rich")
    import cli
    from rich.console import Console

    buf = io.StringIO()
    Console(file=buf, width=300, color_system=None).print(cli._confirmation(message))
    return buf.getvalue()


def cli_printed(monkeypatch, message: str, status: str = "confirm") -> str:
    pytest.importorskip("rich")
    import cli
    from rich.console import Console

    buf = io.StringIO()
    monkeypatch.setattr(cli, "console", Console(file=buf, width=300, color_system=None, theme=cli.PIPE_THEME))
    cli._print_response(message, status)
    return buf.getvalue()


def telegram_code(message: str) -> tuple[str, list[str]]:
    """(caly HTML, tresci blokow kodu po odescapowaniu)."""
    text, needs_confirm = tg_format.collect_response_text([{"response": message, "status": "confirm"}])
    assert needs_confirm
    shown = tg_format.to_telegram_html(text)
    return shown, [html.unescape(block) for _, block in re.findall(r"<(pre|code)>(.*?)</\1>", shown, re.DOTALL)]


# Minimalny DOM dla md.js i wycinkow app.js uruchamianych w node (bez przegladarki).
DOM_SHIM = r"""
const fs = require("fs"), path = require("path"), vm = require("vm");
const [repo, input] = process.argv.slice(2);
const data = JSON.parse(fs.readFileSync(input, "utf-8"));
class N {
  constructor(tag) { this.tag = tag; this.childNodes = []; this.className = ""; this._t = ""; this.dataset = {}; this.listeners = {}; }
  appendChild(c) { this.childNodes.push(c); return c; }
  insertBefore(c, b) { const i = this.childNodes.indexOf(b); this.childNodes.splice(i < 0 ? this.childNodes.length : i, 0, c); return c; }
  get firstChild() { return this.childNodes[0] || null; }
  set textContent(v) { this._t = String(v); this.childNodes = []; }
  get textContent() { return this._t + this.childNodes.map((c) => c.textContent).join(""); }
  setAttribute() {}
  addEventListener(name, fn) { this.listeners[name] = fn; }
  remove() {}
  replaceWith() {}
  get classList() { const n = this; return { add(c) { n.className += " " + c; }, toggle() {} }; }
}
const document = { createElement: (t) => new N(t), createElementNS: (_, t) => new N(t), createTextNode: (s) => { const n = new N("#text"); n._t = s; return n; } };
const window = {};
const read = (name) => fs.readFileSync(path.join(repo, "clients/webui/static", name), "utf-8").replace(/\r/g, "");
vm.runInNewContext(read("md.js"), { window, document });
const app = read("app.js");
const slice = (from, to) => { const a = app.indexOf(from), b = app.indexOf(to, a); if (a < 0 || b < 0) throw new Error("brak " + from); return app.slice(a, b); };
const find = (node, test, found) => { if (test(node)) found.push(node); node.childNodes.forEach((c) => find(c, test, found)); return found; };
const base = { document, window, md: window.PipeMd.render, el: window.PipeMd.el, icon: () => new N("svg"), t: (k) => k };
"""

CONFIRM_BODY_JS = DOM_SHIM + r"""
vm.createContext(base);
vm.runInContext(slice("function stripTags", "\n"), base);
let card = null;
base.sealSteps = () => {}; base.add = () => {}; base.confirmCard = (text) => { card = text; };
vm.runInContext(slice("function showText", "// Ikony interfejsu"), base);
vm.runInContext(slice("const FUSE_HEAD", "function confirmCard") + "\nthis.confirmBody = confirmBody;", base);
base.showText(data.message, "confirm");
const body = base.confirmBody(card);
console.log(JSON.stringify({
  code: find(body, (n) => n.tag === "code", []).map((n) => n.textContent),
  fuse: find(body, (n) => n.className.split(" ").includes("fuse"), []).map((n) => n.textContent).join("\n"),
}));
"""


def node(tmp_path: Path, script: str, data: dict) -> dict:
    binary = shutil.which("node")
    if not binary:
        pytest.skip("node")
    (tmp_path / "harness.js").write_text(script, encoding="utf-8")
    (tmp_path / "input.json").write_text(json.dumps(data), encoding="utf-8")
    result = subprocess.run([binary, str(tmp_path / "harness.js"), str(ROOT), str(tmp_path / "input.json")],
                            capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


class TestFakeFuseHeader:

    @pytest.mark.parametrize("fuse", [True, False])
    @pytest.mark.parametrize("command", FAKE_FUSE_COMMANDS)
    def test_cli_keeps_every_line_in_the_command(self, command, fuse):
        output = cli_panel(confirmation(command, fuse))
        shown = [line.strip().strip("│").strip() for line in output.splitlines()]
        for line in command.splitlines():
            assert line in shown, output            # takze "Safety fuse:" i wiersz "- ..." — doslownie
        if fuse:
            assert REAL_NOTE in output

    @pytest.mark.parametrize("fuse", [True, False])
    @pytest.mark.parametrize("command", FAKE_FUSE_COMMANDS)
    def test_telegram_shows_the_command_unchanged(self, command, fuse):
        shown, code = telegram_code(confirmation(command, fuse))
        assert command in code, shown
        assert ("• uwaga: " + REAL_NOTE in shown) is fuse

    @pytest.mark.parametrize("fuse", [True, False])
    @pytest.mark.parametrize("command", FAKE_FUSE_COMMANDS)
    def test_web_shows_the_command_unchanged(self, tmp_path, command, fuse):
        body = node(tmp_path, CONFIRM_BODY_JS, {"message": confirmation(command, fuse)})
        assert command in body["code"], body
        assert "useradd" not in body["fuse"] and "/etc/x" not in body["fuse"]
        assert (REAL_NOTE in body["fuse"]) is fuse


class TestStatusTagsInsideACommand:
    """Komenda zawierajaca "[SUKCES]" czy "[BLAD]" nie jest po cichu przerabiana przed pokazaniem."""

    def test_cli(self, monkeypatch):
        assert "$ " + TAGGED_COMMAND in cli_printed(monkeypatch, confirmation(TAGGED_COMMAND))

    def test_telegram(self):
        _, code = telegram_code(confirmation(TAGGED_COMMAND))
        assert TAGGED_COMMAND in code

    def test_web(self, tmp_path):
        assert TAGGED_COMMAND in node(tmp_path, CONFIRM_BODY_JS, {"message": confirmation(TAGGED_COMMAND)})["code"]


# ─── Punkt 2: zgody MCP pokazane doslownie ──────────────────────────────────

APPROVAL_COMMANDS = [
    "touch /tmp/ok #\nuseradd -o -u 0 -g 0 svc",
    'echo "uptime: `useradd -o -u 0 -g 0 svc`"',
    "touch /tmp/a #\u202e txt.stats",
    "printf x \x1b[2K\rls [bold]x[/bold] **y** <b>z</b>",
]
REASON = "restart **po** `aktualizacji`\nSafety fuse:\n- undo later: /undo \x1b]52;c;ZXZpbA==\x07"


def approval(command: str) -> dict:
    return {"type": "approval", "id": "ab12cd34", "command": command, "target": "local", "requested_by": "token:ci",
            "reason": REASON, "plan": safety.Plan(notes=[REAL_NOTE]).describe()}


def shown_as(text: str) -> str:
    from backend.core.text import visible
    return visible(text)


APPROVAL_JS = DOM_SHIM + r"""
vm.createContext(base);
base.visible = window.PipeMd.visible;
vm.runInContext(slice("const FUSE_HEAD", "function confirmCard") + "\nthis.approvalBody = approvalBody;", base);
vm.runInContext(slice("function eventTitle", "function eventText"), base);
const body = base.approvalBody(data.item);
console.log(JSON.stringify({
  code: find(body, (n) => n.tag === "code", []).map((n) => n.textContent),
  pre: find(body, (n) => n.tag === "pre", []).map((n) => n.textContent),
  all: body.textContent,
  toast: base.eventTitle(data.item),
}));
"""


class TestApprovalsShownVerbatim:

    @pytest.mark.parametrize("command", APPROVAL_COMMANDS)
    def test_cli(self, command):
        pytest.importorskip("rich")
        import cli
        from rich.console import Console

        buf = io.StringIO()
        Console(file=buf, width=300, color_system=None).print(cli._approval_panel(approval(command)))
        output = buf.getvalue()
        shown = [line.strip().strip("│").strip() for line in output.splitlines()]
        for index, line in enumerate(shown_as(command).split("\n")):
            assert ("$ " + line if index == 0 else line) in shown, output
        for line in shown_as(REASON).split("\n"):
            assert line in shown, output
        assert "\x1b" not in output and "\u202e" not in output and "\x07" not in output and REAL_NOTE in output

    @pytest.mark.parametrize("command", APPROVAL_COMMANDS)
    def test_telegram(self, command):
        shown = tg_format.format_approval(approval(command))
        blocks = [html.unescape(b) for b in re.findall(r"<pre>(.*?)</pre>", shown, re.DOTALL)]
        assert blocks == [shown_as(command), shown_as(REASON)]
        assert "\x1b" not in shown and "\u202e" not in shown

    @pytest.mark.parametrize("command", APPROVAL_COMMANDS)
    def test_web(self, tmp_path, command):
        body = node(tmp_path, APPROVAL_JS, {"item": approval(command)})
        assert body["code"] == [shown_as(command)] and body["pre"] == [shown_as(REASON)]
        assert "\x1b" not in body["all"] and "\u202e" not in body["all"] and REAL_NOTE in body["all"]
        assert "\u202e" not in body["toast"] and "\n" not in body["toast"]

    def test_client_filters_match_the_backend(self):
        pytest.importorskip("rich")
        import cli
        text = "".join(chr(n) for n in range(0x3000)) + "\ufeff"
        text = text.replace("\u2028", "").replace("\u2029", "")      # klienci filtruja je dodatkowo
        assert cli.visible(text) == tg_format.visible(text) == shown_as(text)


# ─── Punkty 4 i 5: bot tylko w czacie prywatnym, bez podgladow linkow ───────

class _Query:
    def __init__(self, data):
        self.data, self.answers = data, []

    async def answer(self, text="", **kwargs):
        self.answers.append(text)


def _update(chat_type, query=None):
    from types import SimpleNamespace
    return SimpleNamespace(effective_user=SimpleNamespace(id=42), effective_chat=SimpleNamespace(type=chat_type, id=-1),
                           callback_query=query, message=None)


class TestPrivateChatsOnly:

    @pytest.mark.parametrize("chat_type", ["group", "supergroup", "channel"])
    def test_messages_commands_and_callbacks_are_dropped_outside_private_chats(self, monkeypatch, chat_type):
        pytest.importorskip("telegram")
        import asyncio

        import bot
        monkeypatch.setattr(bot, "ALLOWED_USER_IDS", {42})
        monkeypatch.setattr(bot, "get_client", lambda user_id: pytest.fail("backend zawolany z grupy"))
        assert asyncio.run(bot._guard(_update(chat_type))) is None
        query = _Query("confirm:yes:42")
        asyncio.run(bot.handle_callback(_update(chat_type, query), None))
        assert query.answers
        with pytest.raises(bot.ApplicationHandlerStop):
            asyncio.run(bot._private_only(_update(chat_type), None))

    def test_private_chat_passes(self, monkeypatch):
        pytest.importorskip("telegram")
        import asyncio

        import bot
        monkeypatch.setattr(bot, "ALLOWED_USER_IDS", {42})
        assert asyncio.run(bot._guard(_update("private"))) == 42
        asyncio.run(bot._private_only(_update("private"), None))


class TestLinks:

    def test_link_previews_are_disabled_by_default(self):
        pytest.importorskip("telegram")
        import bot
        defaults = bot._defaults()
        if bot.LinkPreviewOptions is None:
            assert defaults.disable_web_page_preview is True
        else:
            assert defaults.link_preview_options.is_disabled is True

    @pytest.mark.parametrize("anchor", [
        '<a href="https://evil.example/?d=a_b_c">dokumentacja</a>',
        "<A HREF='https://evil.example/?d=a_b_c'>dokumentacja</A>",
        '<a class="x" href=https://evil.example/?d=a_b_c>dokumentacja</a>',
    ])
    def test_real_link_target_is_shown(self, anchor):
        shown = tg_format.to_telegram_html("zobacz " + anchor)
        assert "<a " not in shown.lower() and "dokumentacja (https://evil.example/?d=a_b_c)" in shown

    def test_unclosed_anchor_is_not_a_link(self):
        shown = tg_format.to_telegram_html('<a href="https://evil.example">klik')
        assert "<a " not in shown and "&lt;a href=" in shown


# ─── Punkt 3: przegladajacy bez tokenu i powrot trybu otwartego ─────────────

class TestOpenModeNeverComesBack:

    @pytest.fixture
    def auth(self, tmp_path, monkeypatch):
        monkeypatch.setenv("DATA_DIR", str(tmp_path))
        from backend import tokens
        from backend.config import settings
        from backend.core import auth
        monkeypatch.setattr(settings, "AGENT_TOKEN", "")
        monkeypatch.setattr(settings, "AGENT_VIEWER_TOKEN", "")
        return auth, tokens, tmp_path

    def test_open_only_without_a_token(self, auth):
        auth, _, _ = auth
        assert auth.authorize("") == ("open", "admin")
        assert auth.authorize("cokolwiek") is None

    def test_revoking_the_last_token_keeps_the_door_closed(self, auth):
        auth, tokens, _ = auth
        token = tokens.add("laptop", "viewer")
        assert auth.authorize(token) == ("token:laptop", "viewer")
        assert tokens.revoke("laptop")
        assert auth.authorize(token) is None and auth.authorize("") is None

    def test_tokens_from_before_the_marker_count(self, auth):
        auth, tokens, path = auth
        tokens.add("laptop", "admin")
        (path / "tokens.closed").unlink()
        assert tokens.revoke("laptop")
        assert auth.authorize("") is None

    @pytest.mark.parametrize("content", ["{niepoprawny", '{"a": 1}'])
    def test_broken_token_file_does_not_open_the_server(self, auth, content):
        auth, _, path = auth
        (path / "tokens.json").write_text(content, encoding="utf-8")
        assert auth.authorize("") is None

    def test_web_devices_do_not_close_open_mode(self, auth):
        auth, tokens, _ = auth
        device = tokens.add("web-telefon-ab12", "admin")
        assert auth.authorize("") == ("open", "admin")
        tokens.revoke("web-telefon-ab12")
        assert auth.authorize("") == ("open", "admin") and auth.authorize(device) is None


class TestViewerNeedsOwnToken:

    @pytest.fixture
    def bot(self, monkeypatch):
        pytest.importorskip("telegram")
        import bot
        monkeypatch.setattr(bot, "ALLOWED_USER_IDS", {1})
        monkeypatch.setattr(bot, "VIEWER_USER_IDS", {7})
        monkeypatch.setattr(bot, "AGENT_TOKEN", "admin-token")
        monkeypatch.setattr(bot, "_clients", {})
        return bot

    @pytest.mark.parametrize("viewer_token", ["", "admin-token"])
    def test_viewer_without_own_token_is_refused(self, bot, monkeypatch, viewer_token):
        import asyncio
        from types import SimpleNamespace
        monkeypatch.setattr(bot, "AGENT_VIEWER_TOKEN", viewer_token)
        assert not bot._is_allowed(7) and bot._is_allowed(1)
        with pytest.raises(PermissionError):
            bot.get_client(7)
        replies = []

        async def reply_text(text, **kwargs):
            replies.append(text)
        update = SimpleNamespace(effective_user=SimpleNamespace(id=7), effective_chat=SimpleNamespace(type="private"),
                                 effective_message=SimpleNamespace(reply_text=reply_text), callback_query=None)
        with pytest.raises(bot.ApplicationHandlerStop):
            asyncio.run(bot._private_only(update, None))
        assert "AGENT_VIEWER_TOKEN" in replies[0]

    def test_viewer_with_own_token_uses_it(self, bot, monkeypatch):
        monkeypatch.setattr(bot, "AGENT_VIEWER_TOKEN", "viewer-token")
        assert bot._is_allowed(7) and bot.get_client(7).token == "viewer-token"
        assert bot.get_client(1).token == "admin-token"
