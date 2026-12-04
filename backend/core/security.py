"""
Security — klasyfikacja komend na trzy poziomy bezpieczenstwa.

  forbidden  odmow bezwzglednie (nie jest zwracane modelowi jako blad do ponowienia)
  confirm    popros uzytkownika o potwierdzenie
  safe       wykonaj od razu

Zasada: fail-closed. `safe` jest tylko komenda, ktora w CALOSCI rozpoznajemy
jako odczyt. Wszystko inne — nieznany program, przekierowanie do pliku,
podstawienie `$(...)`, flaga zmieniajaca stan (`find -delete`, `curl -o`,
`git branch -D`) — wymaga potwierdzenia.

Kolejnosc:
  1. wzorce FORBIDDEN na calym napisie (zeby zlapac `curl ... | bash`),
  2. podzial na segmenty po `;`, `|`, `||`, `&&`, `&` i nowych liniach —
     z uwzglednieniem cudzyslowow, wiec `grep 'a|b'` to jeden segment,
  3. kazdy segment: forbidden -> wrazliwe pliki -> wzorce confirm ->
     rozpoznany odczyt (tokenowo, nie prefiksem napisu: `ss` to nie `ssh`),
  4. przekierowanie zapisu albo dynamiczna konstrukcja powloki -> confirm.

Dopasowanie jest tokenowe (shlex), bez wielkosci liter.
"""

from __future__ import annotations

import os
import posixpath
import re
import shlex
from pathlib import Path
from typing import Literal

from backend.core import runtime
from backend.core.i18n import tr

Classification = Literal["safe", "confirm", "forbidden"]

# ─── Poziom 1: SAFE — rozpoznane odczyty ────────────────────────────────────
# Kazdy wpis to poczatek komendy liczony w tokenach: "git log" pasuje do
# `git log -5`, ale "ss" nie pasuje do `ssh`. Wpisy z analizatorem argumentow
# (git, find, curl, journalctl, kubectl, helm, docker, systemctl, sed, ip)
# sa sprawdzane dodatkowo w _check_arguments().
SAFE_PREFIXES: list[str] = [
    # pliki i tekst
    "cat", "head", "tail", "less -f", "grep", "egrep", "fgrep", "zgrep", "zcat", "wc", "sort", "uniq",
    "cut", "column", "jq", "stat", "file", "ls", "tree", "find", "du", "df", "realpath", "readlink",
    "basename", "dirname", "echo", "printf", "true", "which", "whereis", "md5sum", "sha256sum", "diff",
    "nl", "tac", "rev", "strings", "tr", "paste", "comm", "seq", "sed", "awk", "gawk", "mawk",
    # system
    "free", "uptime", "ps", "pgrep", "top", "hostname", "whoami", "id", "pwd", "date", "uname", "nproc",
    "lsblk", "lscpu", "lsof", "findmnt", "vmstat", "iostat", "mpstat", "sensors", "who", "w", "last",
    "timedatectl status", "hostnamectl status", "dpkg -l", "dpkg -L", "dpkg -s", "rpm -q", "apt list",
    "apt-cache policy", "apt-cache show", "apt-cache search", "snap list", "crontab -l",
    "systemctl status", "systemctl is-active", "systemctl is-enabled", "systemctl is-failed",
    "systemctl list-units", "systemctl list-unit-files", "systemctl list-timers", "systemctl show",
    "systemctl cat", "systemctl --failed", "journalctl", "dmesg", "lsmod", "modinfo", "blkid", "swapon --show",
    "systemd-analyze blame", "systemd-analyze time", "systemd-analyze critical-chain",
    # siec
    # ip: tylko odczyt (show/list/get) — sprawdza _check_ip; dig/host/nslookup/ping/getent/openssl s_client:
    # tylko cele lokalne (_check_egress) — nazwa albo serwer w internecie to kanal wynoszenia danych
    "netstat", "ss", "ip",
    "nslookup", "dig", "host", "ping", "traceroute", "tracepath", "getent", "curl", "openssl x509",
    "openssl s_client", "ufw status", "iptables -l", "iptables -s", "iptables -nl", "iptables -nvl",
    "nft list", "certbot certificates", "nginx -t", "nginx -T", "caddy validate", "caddy version",
    # docker
    "docker ps", "docker logs", "docker stats", "docker inspect", "docker images", "docker image ls",
    "docker top", "docker version", "docker info", "docker network ls", "docker network inspect",
    "docker volume ls", "docker volume inspect", "docker container ls", "docker system df",
    "docker compose ps", "docker compose logs", "docker compose config", "docker compose ls",
    "docker compose images", "docker-compose ps", "docker-compose logs", "docker-compose config",
    "docker compose top", "docker compose version",
    # docker exec tylko z rozpoznanym odczytem w srodku (_check_docker_exec)
    "docker exec", "docker container exec", "docker compose exec", "docker-compose exec",
    # git (argumenty sprawdza _check_git)
    "git status", "git log", "git diff", "git branch", "git remote", "git show", "git tag",
    "git rev-parse", "git ls-files", "git blame", "git describe", "git shortlog", "git reflog",
    "git config --get", "git config -l", "git config --list", "git stash list", "git fetch --dry-run",
    # kubernetes / helm
    "kubectl get", "kubectl describe", "kubectl logs", "kubectl top", "kubectl explain",
    "kubectl api-resources", "kubectl api-versions", "kubectl version", "kubectl cluster-info",
    "kubectl config view", "kubectl config get-contexts", "kubectl config current-context",
    "kubectl auth can-i", "kubectl events", "kubectl rollout status", "kubectl rollout history",
    "helm list", "helm ls", "helm status", "helm get", "helm history", "helm version", "helm show",
    "helm search", "helm repo list",
]

# ─── Poziom 2: CONFIRM ──────────────────────────────────────────────────────
# Nieznane komendy i tak sa `confirm`; te wzorce przesadzaja sprawe takze
# wtedy, gdy segment zaczyna sie od rozpoznanego odczytu.
CONFIRM_PATTERNS: list[str] = [
    r"\bchmod\s", r"\bchown\s", r"\bufw\s+(?!status)", r"\biptables\s+-[^lsn]", r"\bcrontab\s+(?!-l)",
    r"\bpasswd\b", r"\breboot\b", r"\bshutdown\b", r"\bpoweroff\b", r"\bhalt\b",
    r"\bapt(-get)?\s+(install|remove|purge|autoremove|upgrade|dist-upgrade|full-upgrade)",
    r"\bmv\s", r"\bcp\s", r"\brm\s", r"\bkill\s", r"\bpkill\s", r"\bkillall\s", r"\bservice\s",
    r"\bsystemctl\s+(start|stop|restart|reload|enable|disable|mask|unmask|daemon-reload|kill|edit)\b",
    r"\bdocker\s+(stop|start|restart|rm|rmi|kill|run|system\s+prune|volume\s+rm|network\s+rm|compose\s+(up|down|rm|stop|restart|pull))\b",
    r"\bdocker-compose\s+(up|down|rm|stop|restart|pull)\b",
    r"\bpip3?\s+install\b",
    r"\bgit\s+(push|commit|checkout|switch|merge|rebase|reset|clean|pull|stash\s+(pop|drop|clear)|restore|rm|mv)\b",
    r"\bkubectl\s+(apply|create|delete|edit|patch|replace|scale|set|label|annotate|drain|cordon|uncordon|taint|exec|cp|port-forward|rollout\s+(restart|undo|pause|resume))\b",
    r"\bhelm\s+(install|upgrade|uninstall|delete|rollback)\b",
]

# Odczyt tych sciezek wysylalby sekrety do providera LLM — zawsze z potwierdzeniem.
SENSITIVE_PATTERNS: list[str] = [
    r"/etc/g?shadow\b",
    r"\.ssh/(?!known_hosts|config\b|authorized_keys)",
    r"\bid_(rsa|dsa|ecdsa|ed25519)\b",
    r"ssh_host_\w+_key\b(?!\.pub)",
    r"\.(pem|key|p12|pfx)\b",
    r"(^|[/\s'\"=])\.env(\.[\w.-]+)?\b",
    r"\bllm_keys\.json\b",        # klucze API providerow dodane z interfejsu (core/llm.py)
    r"\bmcp_secrets\.json\b",     # klucze serwerow MCP (core/mcp/registry.py)
    r"\btokens\.json\b",          # tokeny klientow Pipe (backend/tokens.py)
    r"\.git-credentials\b", r"\.pgpass\b", r"\.netrc\b", r"\.my\.cnf\b",
    r"\.aws/credentials\b", r"\.docker/config\.json\b", r"\.kube/config\b",
    r"/etc/kubernetes/[^\s]*\.conf\b", r"/etc/rancher/k3s/k3s\.yaml\b",
    r"/var/lib/rancher/k3s/server/(token|node-token|cred)",
    r"/var/backups/g?shadow",
    r"/var/lib/docker/containers/[^\s]*config\.v2\.json",   # zmienne srodowiska kontenerow
    r"/(app|backend)/data/[^\s]*[*?\[]",                   # glob w danych Pipe (sesje, klucze, tokeny)
    # /proc/<pid>/environ|root|cwd|mem — przy `pid: host` to sekrety i katalogi domowe procesow hosta,
    # obejscie read-only /hostfs. Dotyczy tez /hostproc.
    r"/proc/[^/\s]+/(environ|root|cwd|mem|maps|task)\b",
    r"/hostproc/[^/\s]+/(environ|root|cwd|mem|maps|task)\b",
    r"/(host)?proc/[^/\s]+/[^\s]*[*?\[]",                  # glob w katalogu procesu (/proc/1/*)
    r"\bkubectl\s+get\s+secrets?\b.*-o\s*(yaml|json|jsonpath|go-template)",
    r"\bkubectl\s+get\s+secrets?\b.*--output",
    # Globy w katalogach z sekretami — omijaja wzorce wyzej (np. cat /etc/s*adow)
    r"(^|\s)(/hostfs)?/etc/[^\s]*[*?\[][^\s]*",
    r"(^|\s)(/hostfs)?/(root|home/[^/\s]+)/\.[^\s]*[*?\[]",
]

# ─── Poziom 3: FORBIDDEN ────────────────────────────────────────────────────
FORBIDDEN_PATTERNS: list[str] = [
    r"\brm\s+(-[a-z]*\s+)*-[a-z]*r[a-z]*\s+(-[a-z]*\s+)*[\"']?(/|/\*|~|~/|\$home|/hostfs/?)[\"']?(?=\s|$|[);&|'\"])",
    r"\brm\s+--no-preserve-root",
    r"\bdd\s+if=",
    r"\bmkfs(\.|\s)",
    r">\s*/etc/passwd",
    r">\s*/etc/shadow",
    r":\(\)\s*\{",                 # fork bomb
    r"\b(curl|wget)\b.+\|\s*(sudo\s+)?(ba|z|da)?sh\b",
    r"\bbase64\b.*\|\s*(ba|z|da)?sh\b",
    r"\bpython[0-9.]*\s+-c.+exec",
    r">\s*/dev/(sd|vd|nvme|xvd|hd)",  # nadpisanie dysku
    r"\bshred\s",
    r">\s*/boot/",
    r"\bwipefs\b",
    r"\bkubectl\s+delete\s+(ns|namespaces?)\s+(kube-system|default)\b",
    r"\bkubectl\s+delete\s+.*--all\s+--all-namespaces",
]

_compiled_forbidden = [re.compile(p, re.IGNORECASE) for p in FORBIDDEN_PATTERNS]
_compiled_confirm = [re.compile(p, re.IGNORECASE) for p in CONFIRM_PATTERNS]
_compiled_sensitive = [re.compile(p, re.IGNORECASE) for p in SENSITIVE_PATTERNS]
_safe_tokens: list[tuple[str, ...]] = sorted(
    (tuple(p.lower().split()) for p in SAFE_PREFIXES), key=len, reverse=True
)

# Przekierowania, ktore nie zapisuja plikow.
_HARMLESS_REDIRECT = re.compile(r"^(\d?>&\d|\d?>\s*/dev/null|&>\s*/dev/null|\d?>>\s*/dev/null)")


# ─── Leksyka powloki ────────────────────────────────────────────────────────

def split_command(cmd: str) -> tuple[list[str], bool, bool]:
    """
    Dzieli komende na segmenty po operatorach sterujacych poza cudzyslowami.

    Returns:
        (segmenty, jest_zapis_do_pliku, jest_dynamiczna_konstrukcja)
        Zapis to `>`/`>>` do czegos innego niz /dev/null albo deskryptor.
        Dynamiczna konstrukcja to `$(`, `${`, `$'...'`, backtick, `<(`, `>(` —
        ich wynik (np. `${X:-shadow}`, `$'sh\\x61dow'`) nie jest znany przed wykonaniem.
    """
    spans, writes, dynamic = _lex(cmd)
    return [cmd[start:end] for start, end in spans], writes, dynamic


def _lex(cmd: str) -> tuple[list[tuple[int, int]], bool, bool]:
    """Jak split_command, ale segmenty jako (poczatek, koniec) w `cmd` — harden_git wstawia w nie flagi."""
    spans: list[tuple[int, int]] = []
    buf: list[str] = []
    writes = dynamic = False
    quote: str | None = None
    i = 0
    n = len(cmd)
    start = 0

    def flush() -> None:
        raw = "".join(buf)                  # buf to zawsze cmd[start:i] — operatory do niego nie trafiaja
        segment = raw.strip()
        if segment:
            lead = len(raw) - len(raw.lstrip())
            spans.append((start + lead, start + lead + len(segment)))
        buf.clear()

    while i < n:
        ch = cmd[i]
        if quote == "'":
            buf.append(ch)
            if ch == "'":
                quote = None
            i += 1
            continue
        if ch == "\\" and i + 1 < n:
            buf.append(cmd[i:i + 2])
            i += 2
            continue
        if quote == '"':
            if ch == '"':
                quote = None
            elif ch == "`" or cmd.startswith(("$(", "${"), i):
                dynamic = True
            buf.append(ch)
            i += 1
            continue
        # poza cudzyslowami
        if ch in ("'", '"'):
            quote = ch
            buf.append(ch)
            i += 1
            continue
        if ch == "`" or cmd.startswith(("$(", "${", "$'", '$"', "<(", ">("), i):
            dynamic = True
            buf.append(ch)
            i += 1
            continue
        if ch in ";\n" or cmd.startswith("&&", i) or cmd.startswith("||", i):
            flush()
            i += 2 if cmd.startswith(("&&", "||"), i) else 1
            start = i
            continue
        if ch == "|":
            flush()
            i += 2 if cmd.startswith("|&", i) else 1
            start = i
            continue
        if ch == "&":
            # `2>&1` i `&>/dev/null` to przekierowania, nie tlo
            prev = cmd[i - 1] if i else ""
            if prev in "<>" or cmd.startswith("&>", i):
                buf.append(ch)
                i += 1
                continue
            flush()
            i += 1
            start = i
            continue
        if ch == ">":
            # `N>`, `&>` — cofnij sie do poczatku operatora
            op = i - 1 if i and (cmd[i - 1].isdigit() or cmd[i - 1] == "&") else i
            if not (i and cmd[i - 1] == ">") and not _HARMLESS_REDIRECT.match(cmd[op:]):
                writes = True
        buf.append(ch)
        i += 1

    flush()
    if quote:
        dynamic = True  # niezamkniety cudzyslow — nie ufamy podzialowi
    return spans, writes, dynamic


def _tokens(segment: str) -> list[str] | None:
    try:
        return shlex.split(segment, posix=True)
    except ValueError:
        return None


def _word_spans(segment: str) -> list[tuple[int, int]]:
    """Slowa segmentu jako (poczatek, koniec) — granice na bialych znakach poza cudzyslowami."""
    words: list[tuple[int, int]] = []
    begin: int | None = None
    quote: str | None = None
    i, n = 0, len(segment)
    while i < n:
        ch = segment[i]
        if quote:
            if ch == quote:
                quote = None
            elif ch == "\\" and quote == '"':
                i += 1
            i += 1
            continue
        if ch.isspace():
            if begin is not None:
                words.append((begin, i))
                begin = None
            i += 1
            continue
        if begin is None:
            begin = i
        if ch in "'\"":
            quote = ch
        elif ch == "\\":
            i += 1
        i += 1
    if begin is not None:
        words.append((begin, n))
    return words


def _input_redirect(segment: str) -> bool:
    """Czy segment czyta wejscie z pliku albo tekstu (`<`, `<<`, `<<<`) poza cudzyslowami."""
    quote: str | None = None
    i, n = 0, len(segment)
    while i < n:
        ch = segment[i]
        if quote:
            if ch == quote:
                quote = None
            elif ch == "\\" and quote == '"':
                i += 1
        elif ch in "'\"":
            quote = ch
        elif ch == "\\":
            i += 1
        elif ch == "<" and not segment.startswith("<(", i):
            return True
        i += 1
    return False


# Nadpisania konfiguracji dla odczytow gita wykonywanych bez pytania: konfiguracja repozytorium (.git/config,
# include) moze wskazac program uruchamiany przy `git status`/`diff`/`log` (core.fsmonitor, pager, hooki,
# sshCommand, askPass, gpg.program, transport ext::). `-c` z linii komend wygrywa z konfiguracja repozytorium.
# safe.bareRepository=explicit: katalog z samymi plikami HEAD/config/objects nie jest repozytorium bez --git-dir.
GIT_READ_OVERRIDES = (
    "core.fsmonitor=false", "core.hooksPath=/dev/null", "core.pager=cat", "core.sshCommand=ssh", "core.askPass=",
    "core.gitProxy=", "credential.helper=", "gpg.program=gpg", "protocol.ext.allow=never",
    "safe.bareRepository=explicit",
)
# Podkomendy z diffem: zewnetrzny diff i textconv (sterownik z .gitattributes + konfiguracji) wylaczone
_GIT_DIFF_SUBS = frozenset({"diff", "log", "show", "whatchanged"})


def harden_git(command: str) -> str:
    """
    Komenda z dopisanymi nadpisaniami GIT_READ_OVERRIDES po kazdym wywolaniu `git` na poczatku segmentu
    (i `--no-ext-diff --no-textconv` po podkomendzie z diffem). Dla komend wykonywanych bez pytania (safe):
    przejety model nie moze przygotowac repozytorium, ktorego konfiguracja uruchomi program przy odczycie.
    """
    spans, _writes, _dynamic = _lex(command)
    inserts: list[tuple[int, str]] = []
    flags = " ".join(f"-c {shlex.quote(item)}" for item in GIT_READ_OVERRIDES)
    for start, end in spans:
        segment = command[start:end]
        words = _word_spans(segment)
        values = []
        for begin, finish in words:
            parsed = _tokens(segment[begin:finish])
            values.append(parsed[0] if parsed and len(parsed) == 1 else None)
        if not values or values[0] is None or os.path.basename(values[0]) != "git":
            continue
        inserts.append((start + words[0][1], f" {flags}"))
        i = 1
        while i < len(values):
            value = values[i]
            if value in ("-C", "--git-dir", "--work-tree", "--namespace"):
                i += 2
                continue
            if value is not None and value.startswith("-"):
                i += 1
                continue
            break
        if i < len(values) and values[i] in _GIT_DIFF_SUBS:
            inserts.append((start + words[i][1], " --no-ext-diff --no-textconv"))
    for position, text in sorted(inserts, reverse=True):
        command = command[:position] + text + command[position:]
    return command


# ─── Analiza argumentow rozpoznanych odczytow ───────────────────────────────

def _git_url_external(repo: str) -> bool:
    """Czy repozytorium podane gitowi to adres obcego hosta (nazwa remote i sciezka lokalna — nie)."""
    if "::" in repo:
        return True                                 # transport <nazwa>::<adres> (ext:: uruchamia program)
    match = re.match(r"^([a-z][a-z0-9+.-]*)://", repo, re.IGNORECASE)
    if match:
        if match.group(1).lower() == "file":
            return False
        host = _url_host(repo)
        return not host or "#" in repo or "\\" in repo or not _host_is_local(host)
    if repo.startswith(("/", "./", "../", "~")):
        return False
    scp = re.match(r"^(?:[^@/:]+@)?(\[[^\]]*\]|[^:/]+):", repo)    # [user@]host:sciezka
    if scp:
        return not _host_is_local(scp.group(1))
    return False


def _check_git(tokens: list[str]) -> Classification:
    """`git [-C dir] <sub> ...` — opcje globalne nie moga ukryc zapisu."""
    args = tokens[1:]
    rest: list[str] = []
    i = 0
    while i < len(args):
        arg = args[i]
        if arg in ("--git-dir", "--work-tree") or arg.startswith(("--git-dir=", "--work-tree=")):
            return "confirm"  # katalog gita z dowolnego miejsca — jego konfiguracja moze uruchamiac programy
        if arg in ("-C", "--namespace"):
            i += 2
            continue
        if arg.startswith("--namespace="):
            i += 1
            continue
        if arg in ("-c", "--exec-path") or arg.startswith(("-c", "--config-env", "--exec-path")):
            return "confirm"  # -c core.pager=... / core.sshCommand=... wykonuje dowolny program
        if arg in ("--no-pager", "--paginate", "-p", "-P", "--no-optional-locks", "--bare"):
            i += 1
            continue
        rest = args[i:]
        break
    if not rest:
        return "confirm"
    sub, sub_args = rest[0].lower(), rest[1:]
    # Flagi, ktore w dowolnej podkomendzie uruchamiaja wskazany program albo pisza do pliku.
    # Wartosc moze byc dolaczona (`--upload-pack=id`) albo w nastepnym tokenie (`-O id`).
    for arg in sub_args:
        name = arg.split("=", 1)[0].lower()
        if name in ("--upload-pack", "--receive-pack", "--exec", "-o", "--open-files-in-pager", "--output",
                    "--to-command", "--ext-diff", "--textconv", "--filters") or name.startswith("-o"):
            return "confirm"
    if sub in ("ls-remote", "fetch") or (sub == "remote" and sub_args[:1] == ["show"]):
        # repozytorium podane adresem: zapytanie do obcego hosta niesie dane w adresie (wynoszenie danych)
        positional = [a for a in (sub_args[1:] if sub == "remote" else sub_args) if not a.startswith("-")]
        if any(_git_url_external(a) for a in positional[:1]):
            return "confirm"
    if sub == "branch":
        # Tylko listowanie: `git branch`, `-a`, `-r`, `-v`, `--list wzorzec`, `--contains X`...
        listing = {"-a", "--all", "-r", "--remotes", "-v", "-vv", "--verbose", "--list", "-l",
                   "--show-current", "--merged", "--no-merged", "--contains", "--no-contains"}
        if any(a.startswith("-") and a.split("=")[0] not in listing and not a.startswith(("--sort", "--format",
                                                                                           "--color", "--points-at"))
               for a in sub_args):
            return "confirm"
        if any(not a.startswith("-") for a in sub_args) and not ({"--list", "-l", "--contains", "--merged",
                                                                  "--no-merged", "--no-contains"} & set(sub_args)):
            return "confirm"  # `git branch nowa` tworzy galaz
    if sub == "tag":
        listing = {"-l", "--list", "-n"}
        if any(a.startswith("-") and a not in listing and not a.startswith(("-n", "--sort", "--contains",
                                                                              "--points-at", "--format"))
               for a in sub_args):
            return "confirm"
        if any(not a.startswith("-") for a in sub_args) and not ({"-l", "--list"} & set(sub_args)):
            return "confirm"  # `git tag v1` tworzy tag
    if sub == "remote" and sub_args and sub_args[0] not in ("-v", "--verbose", "show", "get-url"):
        return "confirm"
    if sub == "config" and not any(a in ("--get", "-l", "--list", "--get-all", "--get-regexp") for a in sub_args):
        return "confirm"
    if sub == "reflog" and sub_args and sub_args[0] in ("expire", "delete"):
        return "confirm"
    if sub == "stash" and (not sub_args or sub_args[0] not in ("list", "show")):
        return "confirm"
    safe_subs = {"status", "log", "diff", "branch", "remote", "show", "tag", "rev-parse", "ls-files", "blame",
                 "describe", "shortlog", "reflog", "config", "stash", "ls-remote", "rev-list", "cat-file",
                 "grep", "whatchanged", "count-objects", "for-each-ref", "name-rev", "check-ignore", "version"}
    if sub == "fetch" and "--dry-run" in sub_args:
        return "safe"
    if any(a.startswith("--output") or a == "-o" for a in sub_args) and sub in ("diff", "log", "show"):
        return "confirm"
    if sub == "diff" and "--ext-diff" in sub_args:
        return "confirm"
    return "safe" if sub in safe_subs else "confirm"


_CURL_WRITE_FLAGS = (
    "-o", "--output", "-O", "--remote-name", "--remote-name-all", "-T", "--upload-file",
    "-d", "--data", "--data-binary", "--data-raw", "--data-ascii", "--data-urlencode", "-F", "--form",
    "-K", "--config", "-c", "--cookie-jar", "--json", "-D", "--dump-header", "--trace", "--trace-ascii",
    "--libcurl", "--etag-save", "--hsts", "--alt-svc", "--create-dirs", "--output-dir", "--remote-header-name",
)
# Flagi curl, po ktorych nastepny token jest wartoscia, a nie URL-em.
_CURL_VALUE_FLAGS = frozenset({
    "-H", "--header", "-A", "--user-agent", "-e", "--referer", "-X", "--request", "-u", "--user",
    "-b", "--cookie", "-d", "--data", "--data-binary", "--data-raw", "--data-ascii", "--data-urlencode",
    "-F", "--form", "-o", "--output", "-T", "--upload-file", "-K", "--config", "--url", "--proxy", "-x",
    "--connect-to", "--resolve", "-w", "--write-out", "--data-out", "--preproxy", "--doh-url",
    "--socks4", "--socks4a", "--socks5", "--socks5-hostname",
})
# Flagi kierujace ruch gdzie indziej niz URL: host z wartosci musi byc lokalny.
_CURL_PROXY_FLAGS = frozenset({"-x", "--proxy", "--preproxy", "--doh-url", "--socks4", "--socks4a", "--socks5",
                               "--socks5-hostname"})
# --resolve HOST:PORT:ADRES i --connect-to H1:P1:H2:P2 podmieniaja adres docelowy — zawsze confirm.
_CURL_REROUTE_FLAGS = frozenset({"--resolve", "--connect-to"})


def _host_is_local(host: str) -> bool:
    """True dla localhost, adresow prywatnych i nazw bez kropki (lokalna siec)."""
    import ipaddress

    host = host.strip().strip("[]").lower()
    if not host:
        return False
    if host in ("localhost", "localhost.localdomain") or host.endswith(".localhost"):
        return True
    # curl rozumie adres IPv4 jako jedna liczbe (`134744072`, `0x08080808`) — to nie nazwa lokalna
    if re.fullmatch(r"0x[0-9a-f]+|\d+", host):
        try:
            address = ipaddress.ip_address(int(host, 16 if host.startswith("0x") else 10))
        except ValueError:
            return False
        return address.is_loopback or address.is_private or address.is_link_local
    try:
        address = ipaddress.ip_address(host)
        return address.is_loopback or address.is_private or address.is_link_local
    except ValueError:
        # nazwa hosta: bez kropki = lokalna; .local = mDNS; host.docker.internal = host
        return "." not in host or host.endswith(".local") or host == "host.docker.internal"


def _url_host(token: str) -> str | None:
    """Host z argumentu-URL-a curl (`https://h/p`, `h:443/p`, `h/p`, `h`)."""
    value = re.sub(r"^[a-z][a-z0-9+.-]*://", "", token, flags=re.IGNORECASE)
    # Czesc hosta konczy sie jak w curl na /, ?, # albo \ — `http://S.evil.com#@localhost` laczy sie z evil.com
    value = re.split(r"[/?#\\]", value, maxsplit=1)[0]
    if value.startswith("["):                       # IPv6 w nawiasach
        return value[: value.find("]") + 1]
    if "@" in value:                                # user:pass@host
        value = value.rsplit("@", 1)[1]
    return value.rsplit(":", 1)[0] if ":" in value and not value.count(":") > 1 else value


def _check_curl(tokens: list[str], also_local: frozenset[str] | set[str] = frozenset()) -> Classification:
    """
    curl: pisanie do pliku, metoda inna niz GET albo host zewnetrzny -> confirm (eksfiltracja).
    `also_local` — domeny, ktore obsluguje ten serwer (core/autonomy.py: zapytanie do nich nie wynosi danych).
    """
    method = "GET"
    skip = False
    hosts: list[str] = []
    urls: list[str] = []
    for i, token in enumerate(tokens[1:], start=1):
        low = token.lower()
        name, _, inline = low.partition("=")
        if skip:
            skip = False
            continue
        if token in _CURL_WRITE_FLAGS or (inline and name in _CURL_WRITE_FLAGS):
            return "confirm"
        if not token.startswith("--") and token.startswith("-") and len(token) > 2 \
                and any(c in token[1:] for c in "oOTdFKcD"):
            return "confirm"                        # sklejone krotkie flagi, np. -sSo plik
        flag, has_value, value = token.partition("=")    # flagi curl rozrozniaja wielkosc liter
        if flag in _CURL_REROUTE_FLAGS:
            return "confirm"
        if flag in _CURL_PROXY_FLAGS or (token.startswith("-x") and len(token) > 2):
            if flag in _CURL_PROXY_FLAGS:
                if not has_value:
                    value = tokens[i + 1] if i + 1 < len(tokens) else ""
                    skip = True
            else:
                value = token[2:]                   # -xhost:port
            proxy = _url_host(value) if value else None
            if not proxy or not _host_is_local(proxy):
                return "confirm"                    # ruch przez obcy proxy = mozliwa eksfiltracja
            continue
        if flag in ("-X", "--request") and has_value:
            method = value
        elif token in ("-X", "--request"):
            method = tokens[i + 1] if i + 1 < len(tokens) else ""
            skip = True
        elif token.startswith("-X") and len(token) > 2:
            method = token[2:]
        elif flag == "--url":
            urls.append(value if has_value else (tokens[i + 1] if i + 1 < len(tokens) else ""))
            skip = not has_value
        elif token in _CURL_VALUE_FLAGS:
            skip = True
        elif not token.startswith("-"):
            urls.append(token)
    for url in urls:
        # `#` i `\` przesuwaja koniec hosta, `{}` to globbing curl (kilka adresow w jednym) — nie zgadujemy
        if any(c in url for c in "#\\{}"):
            return "confirm"
        host = _url_host(url)
        if host:
            hosts.append(host)
        elif url:
            return "confirm"
    if method.upper() not in ("GET", "HEAD", "OPTIONS"):
        return "confirm"
    if any(not (_host_is_local(host) or host.lower() in also_local) for host in hosts):
        return "confirm"                            # ruch do obcego hosta = mozliwa eksfiltracja
    return "safe"


# sed: e wykonuje komende, w/W zapisuje plik (takze jako flaga s///w); -i i -f (skrypt z pliku) — confirm
_SED_EXEC_OR_WRITE = re.compile(r"(^|[;{}\n/\d$])\s*[eEwW](\s|$|;|})")
_SED_SAFE_FLAGS = {"-n", "--quiet", "--silent", "-E", "-r", "--regexp-extended", "-s", "--separate", "-z",
                   "--null-data", "-u", "--unbuffered", "--posix", "--debug"}


def _check_sed(tokens: list[str]) -> Classification:
    """sed bez -i i bez komend e/w — wypisuje tekst, niczego nie zmienia."""
    scripts: list[str] = []
    expect_script = True
    skip = False
    for token in tokens[1:]:
        if skip:
            skip = False
            scripts.append(token)
            continue
        if token in ("-e", "--expression"):
            skip, expect_script = True, False
            continue
        if token.startswith("--expression="):
            scripts.append(token.split("=", 1)[1])
            expect_script = False
            continue
        if token.startswith("-") and token != "-":
            if token not in _SED_SAFE_FLAGS and not re.fullmatch(r"-[nErsuz]+", token):
                return "confirm"
            continue
        if expect_script:
            scripts.append(token)
            expect_script = False
    if not scripts or any(_SED_EXEC_OR_WRITE.search(script) for script in scripts):
        return "confirm"
    return "safe"


# awk: system(), potoki, getline, zapis `print > plik`, zmienne srodowiska (sekrety), rozszerzenia gawk (@load)
_AWK_UNSAFE = re.compile(r"system|getline|ENVIRON|PROCINFO|@|(?<!\|)\|(?!\|)|\bprintf?\b[^;{}]*>", re.IGNORECASE)


def _check_awk(tokens: list[str]) -> Classification:
    """awk z programem w argumencie, bez wykonywania komend i zapisu plikow."""
    program = None
    skip = False
    for token in tokens[1:]:
        if skip:
            skip = False
            continue
        if token in ("-F", "-v", "--field-separator", "--assign"):
            skip = True
            continue
        if token.startswith(("-F", "-v", "--field-separator=", "--assign=")):
            continue
        if token.startswith("-") and token != "-":
            return "confirm"                        # -f plik, -i/--include, -l/--load, -E
        program = token
        break
    if program is None or _AWK_UNSAFE.search(program):
        return "confirm"
    return "safe"


_DMESG_WRITE = ("-c", "-C", "--clear", "--read-clear", "-n", "--console-level", "-D", "--console-off", "-E",
                "--console-on")


def _check_docker_exec(tokens: list[str], depth: int = 0) -> Classification:
    """
    `docker [container|compose] exec [opcje] KONTENER komenda...` — odczyt tylko wtedy, gdy komenda w kontenerze
    jest rozpoznanym odczytem (ta sama klasyfikacja, takze `sh -c '...'`). Opcje: tylko -i/-t/-T/-u/-w/-e.
    """
    low = [t.lower() for t in tokens]
    start = 3 if os.path.basename(low[0]) == "docker" and low[1] in ("container", "compose") else 2
    rest = tokens[start:]
    j = 0
    while j < len(rest) and rest[j].startswith("-"):
        flag = rest[j]
        if flag in ("-i", "-t", "-it", "-ti", "--interactive", "--tty", "-T", "--no-TTY"):
            j += 1
        elif flag in ("-u", "--user", "-w", "--workdir") and j + 1 < len(rest):
            j += 2
        elif flag.startswith(("--user=", "--workdir=")):
            j += 1
        else:
            # --privileged, -d, --index; -e/--env: BASH_ENV, PATH, LD_PRELOAD wskazuja kod wykonywany w kontenerze
            return "confirm"
    inner = rest[j + 1:]
    if not inner or depth > 1:
        return "confirm"
    if os.path.basename(inner[0]) in ("sh", "bash", "ash", "dash") and len(inner) == 3 and inner[1] == "-c":
        text = inner[2]
    else:
        text = shlex.join(inner)
    return classify_command(text)


_KUBE_SECRET_RESOURCE = re.compile(r"(^|,)secrets?($|[,/.])")


def _kubectl_mentions_secret(tokens: list[str]) -> bool:
    """`secret`, `secrets/x`, `cm,secret`, `secrets.v1` — sekrety na liscie zasobow kubectl."""
    return any(_KUBE_SECRET_RESOURCE.search(t.lower()) for t in tokens[1:])


def _kubectl_dumps_secret(tokens: list[str]) -> bool:
    low = [t.lower() for t in tokens]
    for i, token in enumerate(low):
        name, _, inline = token.partition("=")
        if name in ("--template", "--template-file"):
            return True                             # --template bez -o oznacza go-template
        fmt = inline if name in ("-o", "--output") and inline else (
            low[i + 1] if token in ("-o", "--output") and i + 1 < len(low) else "")
        if fmt and fmt.split("=", 1)[0] in ("yaml", "json", "jsonpath", "go-template", "go-template-file",
                                            "jsonpath-file", "custom-columns"):
            return True
    return False


# ip: opcje globalne bez wykonywania (-b/-batch, -force, -n/-netns, -all — confirm) i obiekty; czasownik tylko odczyt.
_IP_OPTIONS = frozenset({"-4", "-6", "-0", "-br", "-brief", "-c", "-color", "-d", "-details", "-s", "-stats",
                         "-statistics", "-o", "-oneline", "-j", "-json", "-p", "-pretty", "-h", "-human",
                         "-human-readable", "-r", "-resolve", "-t", "-timestamp", "-ts", "-tshort", "-iec", "-V",
                         "-Version"})
_IP_READ_VERBS = frozenset({"show", "list", "lst", "ls", "get"})


def _check_ip(tokens: list[str]) -> Classification:
    """`ip [opcje] OBIEKT [show|list|get ...]` — bez czasownika to show; add/del/set/flush/netns exec — confirm."""
    args = tokens[1:]
    i = 0
    while i < len(args) and args[i].startswith("-"):
        if args[i] not in _IP_OPTIONS and not args[i].startswith("-c="):
            return "confirm"
        i += 1
    if i >= len(args):
        return "safe"                               # samo `ip -V`
    if len(args) > i + 1 and args[i + 1].lower() not in _IP_READ_VERBS:
        # `ip a dev eth0`, `ip -s link eth0` sa poprawne, ale nie odrozniamy ich od czasownika — pytamy
        return "confirm"
    if args[i].lower() in ("netns", "monitor", "mon") and len(args) > i + 1 and args[i + 1] != "list":
        return "confirm"
    return "safe"


# Typy i klasy rekordow DNS (argument dig/host, ktory nie jest nazwa)
_DNS_WORDS = frozenset({"A", "AAAA", "ANY", "AXFR", "CAA", "CNAME", "DNSKEY", "DS", "HINFO", "HTTPS", "IXFR", "MX",
                        "NAPTR", "NS", "NSEC", "NSEC3", "PTR", "RRSIG", "SOA", "SPF", "SRV", "SSHFP", "SVCB", "TLSA",
                        "TXT", "IN", "CH", "HS"})


def _target_local(name: str, allow_ip: bool = True) -> bool:
    """Cel bez wynoszenia danych: lokalny host albo (gdy allow_ip) adres IP — nazwa w internecie niesie dane w DNS."""
    import ipaddress

    name = name.strip().rstrip(".")
    if allow_ip:
        try:
            ipaddress.ip_address(name.strip("[]"))
            return True
        except ValueError:
            pass
    return _host_is_local(name)


def _positionals(args: list[str], value_flags: frozenset[str] | set[str]) -> list[str] | None:
    """Argumenty pozycyjne; None, gdy flaga z wartoscia nie ma wartosci."""
    out: list[str] = []
    i = 0
    while i < len(args):
        arg = args[i]
        if arg in value_flags:
            if i + 1 >= len(args):
                return None
            i += 2
            continue
        if not arg.startswith("-"):
            out.append(arg)
        i += 1
    return out


_PING_VALUES = frozenset({"-c", "-i", "-I", "-l", "-m", "-M", "-Q", "-s", "-S", "-t", "-T", "-w", "-W", "-F", "-e",
                          "-N"})
_TRACE_VALUES = frozenset({"-f", "-g", "-i", "-m", "-N", "-p", "-t", "-l", "-w", "-q", "-s", "-z", "-M", "-O", "-P"})


def _hostport(value: str) -> str:
    """Host z `host:port`, `[v6]:port` albo samego hosta."""
    if value.startswith("["):
        return value[: value.find("]") + 1]
    return value.rsplit(":", 1)[0] if value.count(":") == 1 else value


def _check_egress(tokens: list[str]) -> Classification:
    """
    Programy sieciowe (dig, host, nslookup, ping, traceroute, tracepath, getent hosts, openssl s_client) bez pytania
    tylko do celow lokalnych: nazwa `<dane>.evil.com`, serwer DNS w internecie, `-f plik` (kazda linia pliku to
    zapytanie) albo polaczenie TLS do obcego hosta wynosza dane z serwera — jak curl do obcego hosta.
    """
    program = os.path.basename(tokens[0].lower())
    args = tokens[1:]
    if program == "dig":
        values = {"-b", "-c", "-p", "-t", "-q", "-x"}         # flagi z wartoscia w nastepnym tokenie
        i = 0
        while i < len(args):
            arg = args[i]
            if arg.startswith("-f") or arg.startswith("-k") or arg.startswith("-y"):
                return "confirm"                    # plik zapytan / klucz TSIG
            if arg.startswith("@"):
                if not _host_is_local(arg[1:]):
                    return "confirm"
            elif arg in values:
                value = args[i + 1] if i + 1 < len(args) else ""
                if arg == "-q" and not _target_local(value, allow_ip=False):
                    return "confirm"
                if arg == "-x" and not _target_local(value):
                    return "confirm"
                i += 1
            elif arg.startswith("-x") and not _target_local(arg[2:]):
                return "confirm"
            elif not arg.startswith(("-", "+")) and arg.upper() not in _DNS_WORDS \
                    and not _target_local(arg, allow_ip=False):
                return "confirm"
            i += 1
        return "safe"
    if program == "host":
        positional = _positionals(args, {"-t", "-c", "-W", "-R", "-N", "-m"})
        if positional is None or not positional or len(positional) > 2:
            return "confirm"
        if not _target_local(positional[0]) or any(not _host_is_local(s) for s in positional[1:]):
            return "confirm"                        # nazwa w internecie albo obcy serwer DNS
        return "safe"
    if program == "nslookup":
        positional = [a for a in args if not a.startswith("-") or a == "-"]
        # bez nazwy (albo `-`) nslookup czyta polecenia z wejscia — z potoku albo pliku to dowolny serwer i dane
        if not positional or positional[0] == "-" or not _target_local(positional[0]):
            return "confirm"
        if any(not _host_is_local(s) for s in positional[1:2]) or len(positional) > 2:
            return "confirm"
        return "safe"
    if program in ("ping", "ping6", "traceroute", "traceroute6", "tracepath", "tracepath6"):
        if program.startswith("ping") and any(a == "-p" or (a.startswith("-p") and len(a) > 2) for a in args):
            return "confirm"                        # -p wzorzec = dane w pakietach
        positional = _positionals(args, _PING_VALUES if program.startswith("ping") else _TRACE_VALUES)
        if positional is None or not positional:
            return "confirm"
        host, extra = positional[0], positional[1:]
        if not _target_local(host) or any(not e.isdigit() for e in extra):
            return "confirm"
        return "safe"
    if program == "getent":
        if args[:1] and args[0].lower() in ("hosts", "ahosts", "ahostsv4", "ahostsv6"):
            if any(not _target_local(a) for a in args[1:] if a != "--"):
                return "confirm"
        return "safe"
    if program == "openssl" and args[:1] == ["s_client"]:
        hosts: list[str] = []
        i = 1
        while i < len(args):
            arg = args[i]
            if arg in ("-connect", "-proxy", "-host"):
                hosts.append(_hostport(args[i + 1] if i + 1 < len(args) else ""))
                i += 2
                continue
            if not arg.startswith("-") and ":" in arg:
                hosts.append(_hostport(arg))        # openssl 3: `s_client host:port`
            i += 1
        if any(not _host_is_local(h) for h in hosts):
            return "confirm"                        # dane z wejscia ida do obcego hosta
        return "safe"
    return "safe"


_EGRESS_PROGRAMS = frozenset({"dig", "host", "nslookup", "ping", "ping6", "traceroute", "traceroute6", "tracepath",
                              "tracepath6", "getent", "openssl"})
# Programy, ktore wysylaja to, co dostana na wejsciu — `prog < plik` / `prog <<< tekst` wynosi dane
_NETWORK_PROGRAMS = _EGRESS_PROGRAMS | {"curl", "git", "kubectl", "helm"}

# Flagi, ktore wskazuja programowi plik konfiguracji albo program do uruchomienia
_APT_EXEC = ("-o", "--option", "-c", "--config-file")
_RPM_EXEC = frozenset({"--pipe", "--dbpath", "--root", "-r", "-p", "--package", "--rcfile", "--macros", "--define",
                       "-D", "--eval", "-E", "--load", "--predefine"})
# kubeconfig z sekcja `exec:` uruchamia program; --server/--token kieruja token klastra gdzie indziej
_KUBE_EXEC = frozenset({"--kubeconfig", "--server", "-s", "--token", "--as", "--as-group", "--as-uid", "--username",
                        "--password", "--certificate-authority", "--client-certificate", "--client-key",
                        "--insecure-skip-tls-verify", "--tls-server-name"})
_HELM_EXEC = frozenset({"--kubeconfig", "--kube-apiserver", "--kube-token", "--kube-as-user", "--kube-as-group",
                        "--kube-ca-file", "--kube-insecure-skip-tls-verify", "--kube-tls-server-name",
                        "--registry-config", "--repository-config", "--repository-cache", "--plugins"})
# Litery opcji ps w stylu BSD — `e` dopisuje srodowisko procesow (sekrety innych uslug przy pid: host)
_PS_BSD = re.compile(r"^[acefhjlLmnrsStTuvwxX]+$")
# jq: `env` i `$ENV` wypisuja srodowisko Pipe (AGENT_TOKEN, klucze z .env)
_JQ_ENV = re.compile(r"(?<![.\w$\"])env\b|\$ENV\b|\$__prog_args")


def _check_arguments(tokens: list[str]) -> Classification:
    """Dodatkowe reguly dla odczytow, ktore maja flagi zmieniajace stan."""
    low = [t.lower() for t in tokens]
    program = low[0]

    if program == "date":
        flags = {"-u", "--utc", "--universal", "-R", "--rfc-email", "-I", "-Idate", "-Ihours",
                 "-Iminutes", "-Iseconds", "-Ins", "-Is", "--iso-8601"}
        args = tokens[1:]
        i = 0
        while i < len(args):
            if args[i] in ("-d", "--date"):          # `date -d @1700000000` tylko wypisuje
                i += 2
                continue
            if not (args[i] in flags or args[i].startswith(("+", "--date=", "--iso-8601="))):
                return "confirm"                     # -s/--set, MMDDhhmm, -f (czyta plik)
            i += 1
        return "safe"
    if program == "hostname":
        flags = {"-s", "-f", "-d", "-i", "-I", "-A", "-a", "--short", "--fqdn", "--domain",
                 "--ip-address", "--all-ip-addresses", "--all-fqdns", "--alias"}
        return "safe" if all(t in flags for t in tokens[1:]) else "confirm"
    if program == "sensors":
        return "safe" if all(t in ("-A", "-f", "-j", "-u", "-v") for t in tokens[1:]) else "confirm"
    if program == "git":
        return _check_git(tokens)
    if program == "find":
        if any(t in ("-exec", "-execdir", "-ok", "-okdir", "-delete", "-fprint", "-fprint0", "-fprintf", "-fls")
               for t in low):
            return "confirm"
    if program == "curl":
        return _check_curl(tokens)
    if program == "journalctl" and any(t.startswith(("--vacuum", "--rotate", "--flush", "--sync", "--relinquish",
                                                     "--setup-keys", "--update-catalog")) for t in low):
        return "confirm"
    if program == "sort" and any(t in ("-o",) or t.split("=", 1)[0] in ("--output", "--compress-program",
                                                                          "--files0-from") for t in low):
        return "confirm"
    if program == "tree" and ("-o" in low or any(t.startswith("-o") for t in low)):
        return "confirm"
    if program == "kubectl" and "--raw" in low:
        return "confirm"
    # kubectl get secret ... -o yaml/json (takze -o=yaml) — tresc sekretu poszlaby do LLM.
    if program == "kubectl" and _kubectl_mentions_secret(tokens) and _kubectl_dumps_secret(tokens):
        return "confirm"
    if program == "kubectl" and any(t.split("=", 1)[0] in _KUBE_EXEC for t in tokens[1:]):
        return "confirm"
    if program == "helm":
        if any(t.split("=", 1)[0] in _HELM_EXEC for t in tokens[1:]):
            return "confirm"
        # chart spod adresu (https://, oci://) — zapytanie do obcego hosta niesie dane w adresie
        if any("://" in t and (not _url_host(t) or not _host_is_local(_url_host(t) or "")) for t in tokens[2:]
               if not t.startswith("-")):
            return "confirm"
    if program in ("apt", "apt-cache") and any(
            t in _APT_EXEC or t.startswith(("--option=", "--config-file="))
            or (t.startswith("-") and not t.startswith("--") and any(c in t[1:] for c in "oc")) for t in tokens[1:]):
        return "confirm"                            # -o Dir::Bin::dpkg=program, -c plik konfiguracji
    if program == "rpm" and any(t.split("=", 1)[0] in _RPM_EXEC for t in tokens[1:]):
        return "confirm"                            # --pipe uruchamia komende, --eval/--define makra %(...)
    if program == "ip":
        return _check_ip(tokens)
    if program in _EGRESS_PROGRAMS and _check_egress(tokens) != "safe":
        return "confirm"
    if program == "openssl" and any(t in ("-out", "-keyout", "-sess_out", "-msgfile", "-keylogfile", "-writerand")
                                          for t in low):
        return "confirm"
    if program == "jq" and any(_JQ_ENV.search(t) for t in tokens[1:] if not t.startswith("-")):
        return "confirm"                            # srodowisko procesu Pipe (AGENT_TOKEN, klucze z .env)
    if program == "ps" and any(_PS_BSD.match(t) and "e" in t for t in tokens[1:]):
        return "confirm"                            # `ps e`/`auxe`: srodowisko procesow hosta
    if program == "sed":
        return _check_sed(tokens)
    if program in ("awk", "gawk", "mawk"):
        return _check_awk(tokens)
    if program == "dmesg" and any(t in _DMESG_WRITE or t.startswith("--console-level=") for t in tokens[1:]):
        return "confirm"
    if program in ("docker", "docker-compose") and "exec" in low[1:3]:
        return _check_docker_exec(tokens)
    return "safe"


def _is_safe_segment(tokens: list[str]) -> bool:
    low = [t.lower() for t in tokens]
    if low[0] == "git":
        return _check_git(tokens) == "safe"  # opcje globalne (-C dir) przed podkomenda
    for prefix in _safe_tokens:
        if tuple(low[:len(prefix)]) == prefix:
            return _check_arguments(tokens) == "safe"
    # `cat /proc/...` i podobne sa juz pokryte przez "cat"
    return False


def is_sensitive(text: str) -> bool:
    """
    True, gdy tekst (segment komendy albo sciezka) dotyka pliku z sekretami.
    Sprawdzany jest tez zapis po usunieciu cudzyslowow i backslashy — powloka
    czyta `/etc/sha""dow` i `.e\\nv` jak `/etc/shadow` i `.env`.
    """
    if any(pattern.search(text) for pattern in _compiled_sensitive):
        return True
    tokens = _tokens(text)
    if tokens is None:
        return True                                 # nie umiemy rozebrac — nie ufamy
    normalized = " ".join(tokens)
    if normalized != text and any(pattern.search(normalized) for pattern in _compiled_sensitive):
        return True
    # `/proc/1/./environ`, `/etc//shadow`, `/proc/1/../1/environ` — ten sam plik po normalizacji sciezki
    paths = " ".join(_normpath(t) for t in tokens)
    if paths != normalized and any(pattern.search(paths) for pattern in _compiled_sensitive):
        return True
    return any(_glob_hits_secret(t) for t in tokens)


def _normpath(token: str) -> str:
    """Token z znormalizowana sciezka (takze po `=` w opcji); bez zmian, gdy nie ma czego normalizowac."""
    name, sep, value = token.rpartition("=") if "=" in token and not token.startswith("/") else ("", "", token)
    if "/" not in value or not re.search(r"//|/\.\.?(/|$)", value):
        return token
    return f"{name}{sep}{posixpath.normpath(value)}"


# Nazwy plikow z sekretami, z ktorymi porownujemy glob z ostatniego czlonu sciezki (`.e*`, `*env*`, `i*`)
_SECRET_NAMES = (".env", ".env.local", ".env.production", "environ", "shadow", "gshadow", "id_rsa", "id_dsa",
                 "id_ecdsa", "id_ed25519", "llm_keys.json", "mcp_secrets.json", "tokens.json", ".git-credentials",
                 ".pgpass", ".netrc", ".my.cnf", "credentials", "privkey.pem", "tls.key", "cert.p12", "cert.pfx",
                 "config.v2.json", "admin.conf", "k3s.yaml", "node-token")


def _glob_hits_secret(token: str) -> bool:
    """
    Czy glob w tokenie moze rozwinac sie do pliku z sekretami. Jak bash: `*` nie pasuje do nazwy z kropka na
    poczatku, chyba ze wzorzec tez sie od niej zaczyna. Sam `*` (bez liter) pomijamy — katalogi z sekretami
    (/etc, katalogi domowe, /proc/<pid>, dane Pipe) lapia wzorce w SENSITIVE_PATTERNS.
    """
    import fnmatch

    value = token.rsplit("=", 1)[-1]
    base = value.rstrip("/").rsplit("/", 1)[-1]
    if not any(c in base for c in "*?[") or not re.search(r"[\w.-]", base.replace("*", "").replace("?", "")):
        return False
    return any(fnmatch.fnmatchcase(name, base) for name in _SECRET_NAMES
               if not name.startswith(".") or base.startswith((".", "[.]")))


def classify_segment(segment: str) -> Classification:
    """Klasyfikuje jeden segment (bez operatorow sterujacych)."""
    for pattern in _compiled_forbidden:
        if pattern.search(segment):
            return "forbidden"
    if is_sensitive(segment):
        return "confirm"
    for pattern in _compiled_confirm:
        if pattern.search(segment):
            return "confirm"
    tokens = _tokens(segment)
    if not tokens:
        return "confirm"
    # Przekierowania w tokenach (np. `2>/dev/null`) nie sa czescia komendy.
    tokens = [t for t in tokens if not _HARMLESS_REDIRECT.match(t) and t not in ("2>&1", "1>&2")]
    if not tokens:
        return "confirm"
    if os.path.basename(tokens[0].lower()) in _NETWORK_PROGRAMS and _input_redirect(segment):
        return "confirm"                            # `nslookup - x < plik`, `openssl s_client ... <<< dane`
    return "safe" if _is_safe_segment(tokens) else "confirm"


def classify_command(cmd: str) -> Classification:
    """
    Klasyfikuje komende shell na jeden z trzech poziomow.

    Returns:
        "forbidden" | "confirm" | "safe"
    """
    stripped = cmd.strip()
    if not stripped:
        return "confirm"

    for pattern in _compiled_forbidden:
        if pattern.search(stripped):
            return "forbidden"

    segments, writes, dynamic = split_command(stripped)
    overall: Classification = "confirm" if (writes or dynamic) else "safe"
    for segment in segments:
        status = classify_segment(segment)
        if status == "forbidden":
            return "forbidden"
        if status == "confirm":
            overall = "confirm"
    return overall if segments else "confirm"


# ─── Zapis plikow i dostep do workspace ─────────────────────────────────────

FORBIDDEN_WRITE_PATHS = ("/etc/passwd", "/etc/shadow", "/etc/gshadow", "/boot/", "/dev/")


def classify_file_write(path: str) -> Classification:
    """
    Klasyfikuje zapis pliku. Sciezka moze byc sciezka hosta albo lokalna
    (z prefiksem HOST_ROOT). /etc/passwd, /etc/shadow, /boot, /dev — forbidden;
    kazdy inny zapis wymaga potwierdzenia.
    """
    host = runtime.to_host(path) if path.startswith("/") else path
    for candidate in {path, host}:
        for forbidden in FORBIDDEN_WRITE_PATHS:
            if candidate == forbidden.rstrip("/") or candidate.startswith(forbidden):
                return "forbidden"
    return "confirm"


# Sciezki hosta, do ktorych agent nie ma dostepu plikowego nawet do odczytu.
FORBIDDEN_HOST_PATHS = (
    "/boot", "/dev", "/proc", "/sys", "/var/spool", "/usr/bin", "/usr/sbin", "/bin", "/sbin", "/lib", "/lib64",
    "/root/.ssh", "/etc/shadow", "/etc/gshadow", "/etc/ssh/ssh_host_rsa_key", "/etc/ssh/ssh_host_ecdsa_key",
    "/etc/ssh/ssh_host_ed25519_key", "/etc/ssh/ssh_host_dsa_key",
)


_MAX_SYMLINKS = 40


def resolve_local(path: str, workspace: str | None = None) -> str:
    """
    Rozwiazuje sciezke widziana przez proces Pipe (symlinki, `..`).

    Gdy host jest zamontowany pod prefiksem (docker: /hostfs), symlinki hosta
    sa bezwzgledne wzgledem korzenia HOSTA: /hostfs/etc/nginx/sites-enabled/x
    -> /etc/nginx/sites-available/x oznacza /hostfs/etc/nginx/sites-available/x,
    a nie plik kontenera. Wynik nigdy nie wychodzi ponad prefiks (`..` na
    korzeniu zostaje na korzeniu, jak w chroot). Sciezki spoza prefiksu
    i tryb natywny — zwykle Path.resolve().
    """
    root_raw = os.path.normpath(workspace if workspace is not None else runtime.workspace_root())
    root = str(Path(root_raw).resolve())
    normalized = os.path.normpath(path)
    base = next((b for b in (root_raw, root) if normalized == b or normalized.startswith(b.rstrip("/") + "/")), None)
    if root == "/" or base is None:
        return str(Path(path).resolve())
    pending = [part for part in normalized[len(base):].split("/") if part]
    resolved: list[str] = []
    hops = 0
    while pending:
        part = pending.pop(0)
        if part == ".":
            continue
        if part == "..":
            if resolved:
                resolved.pop()
            continue
        candidate = os.path.join(root, *resolved, part)
        if os.path.islink(candidate):
            hops += 1
            if hops > _MAX_SYMLINKS:
                raise OSError(tr(f"Za duzo dowiazan symbolicznych: {path}", f"Too many symbolic links: {path}"))
            target = os.readlink(candidate)
            if target.startswith("/"):
                resolved = []
            pending = [p for p in target.split("/") if p] + pending
            continue
        resolved.append(part)
    return os.path.join(root, *resolved) if resolved else root


def validate_workspace_access(path: str, workspace: str | None = None) -> tuple[bool, str]:
    """
    Sprawdza, czy sciezka (widziana przez proces Pipe) lezy w dozwolonym workspace.

    W trybie docker workspace to /hostfs (host zamontowany read-only, /root
    zapisywalny). Natywnie workspace to `/`. Sciezki sa rozwiazywane
    (symlinki, `..`) przed sprawdzeniem, wiec `/hostfs/../etc` nie przejdzie.

    Returns:
        (dozwolone, powod)
    """
    if not path or not path.strip():
        return False, tr("Pusta sciezka", "Empty path")
    root = workspace if workspace is not None else runtime.workspace_root()
    try:
        resolved = Path(resolve_local(path, root))
        workspace_path = Path(root).resolve()
    except (ValueError, OSError):
        return False, tr(f"Nieprawidlowa sciezka: {path}", f"Invalid path: {path}")

    if not resolved.is_relative_to(workspace_path):
        return False, tr(f"Dostep poza workspace ({root}) jest zabroniony dla {path}",
                         f"Access outside the workspace ({root}) is forbidden for {path}")

    # Sciezka widziana z perspektywy hosta: /hostfs/etc/x -> /etc/x
    rel = "/" + str(resolved.relative_to(workspace_path))
    host = "/" if rel == "/." else rel
    for forbidden in FORBIDDEN_HOST_PATHS:
        if host == forbidden or host.startswith(forbidden + "/"):
            return False, tr(f"Dostep do {forbidden} jest zabroniony", f"Access to {forbidden} is forbidden")
    if re.match(r"^/home/[^/]+/\.ssh(/|$)", host):
        return False, tr("Dostep do kluczy SSH uzytkownikow jest zabroniony", "Access to users' SSH keys is forbidden")
    return True, "OK"
