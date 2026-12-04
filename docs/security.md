# Security -- Pipe

Pipe v0.51.0

## Model

Pipe gives a language model access to a server, so the security rules live **in code**, not in the prompt. The model
can make a mistake or be manipulated by the content of a file it reads (prompt injection); the classifier,
confirmations, secret redaction and worker limits work regardless of what the model "wants" to do.

| Layer | What it does |
|-------|--------------|
| Command classifier | `safe` / `confirm` / `forbidden`, fail-closed |
| Autonomy | runs routine work itself through the safety fuse, asks about important things (`core/autonomy.py`) |
| Confirmation | shows exactly the string that will run |
| Secret redaction | tool results are cleaned of keys and passwords before they are sent to the LLM |
| Workers and routines | run only `safe`; everything else comes back as a proposal |
| Workspace | file tools see only the host and can't see SSH keys, `/etc/shadow`, `/proc`... |
| Audit log | every operation, without file contents |
| Token | `AGENT_TOKEN` required for every request, including confirmations and subscriptions |

---

## Command classification (`backend/core/security.py`)

Order:

1. **FORBIDDEN** on the whole string, which catches `curl ... | bash` and `$(rm -rf ~)`.
2. Splitting into segments on `;`, `|`, `||`, `&&`, `&` and newlines, **respecting quotes**
   (`grep 'a|b'` is one segment).
3. Each segment: forbidden -> sensitive files (confirm) -> confirm patterns -> recognised read (safe).
   Matching is **token-based**: `ss` doesn't match `ssh`, `ps` doesn't match `psql`, `id` doesn't match `idiotic-cmd`.
4. A write redirect (`>`, `>>` other than `/dev/null` and `2>&1`) or a dynamic construct (`$(...)`,
   `${...}`, `$'...'`, backtick, `<(...)`) -> **confirm**, even when the segments are reads.
5. Anything the classifier doesn't recognise -> **confirm** (fail-closed).

### SAFE -- recognised reads

Files and text (`cat`, `grep`, `ls`, `find`, `du`, `df`, `jq`...), system (`ps`, `free`, `uptime`,
`systemctl status`, `journalctl`), network (`ss`, `ip` in its show/list/get forms, `ping`, `dig`, `traceroute`,
`getent` and `openssl s_client` to local addresses, `curl` GET to local hosts), Docker
(`ps`, `logs`, `inspect`, `stats`, `compose ps/logs/config/top`, `exec` with a recognised read inside -- also
`sh -c '...'`), Git (`status`, `log`, `diff`, `show`, listing branches/tags; Pipe runs them with
`-c core.fsmonitor=false` and similar overrides plus `--no-ext-diff`/`--no-textconv`, so a repository's own config
cannot start a program), Kubernetes (`get`, `describe`, `logs`,
`top`, `rollout status`), Helm (`list`, `status`, `get`), `dmesg` (without clearing), `sed` without `-i` and without
the `e`/`w` commands, `awk` without `system()`, pipes, `getline`, `print > file` and `ENVIRON`.

Arguments that change state are checked separately:

| Command | Requires confirmation when... |
|---------|-------------------------------|
| `git` | the subcommand isn't a read, a flag runs a program (`-c core.pager=`, `--upload-pack`, `--receive-pack`, `--exec`, `-O`/`--open-files-in-pager`, `--textconv`) or writes a file (`-o`/`--output`), `--git-dir`/`--work-tree`, an external URL, `branch -D`, `branch new`, `tag v1`, `remote add`, `config` without `--get/--list` |
| `find` | `-exec`, `-execdir`, `-ok`, `-delete`, `-fprint` |
| `curl` | `-o/-O`, `-T`, `-d/--data`, `-F`, `--json`, `-D`, `--trace*`, `-X`/`--request` (also `--request=`, `-X<METHOD>`) other than GET/HEAD, **or a host other than localhost/private** (exfiltration), including proxies (`-x`, `--proxy`, `--socks5`), `--resolve`/`--connect-to`, an address written as a single number (`http://134744072/`), `--url` and `{}` globbing; the host ends at `#` and `\` too, so `http://127.0.0.1#@evil.example` is not local |
| `dig`, `nslookup`, `host`, `ping`, `traceroute`, `getent`, `openssl s_client` | the name or server is not local (a DNS query can carry data out, like `curl`), `-f` (reads names from a file) or an input redirect (`< file`) |
| `ip` | anything other than show/list/get (`ip link set`, `ip route add`...) |
| `apt`, `rpm` | `apt -o`/`-c` (options can run programs), `rpm --pipe`/`--eval` |
| `kubectl`, `helm` | `--kubeconfig`, `--server` (another cluster or a file with credentials) |
| `docker exec` | `-e` (sets the environment of the command inside) |
| `sort` | `-o`/`--output`, `--compress-program` (runs a program) |
| `journalctl` | `--vacuum-*`, `--rotate`, `--flush` |
| `kubectl get secret` | `-o yaml/json/jsonpath/go-template/custom-columns` (also `-o=...`) or `--template`, also when secrets are in a resource list (`get cm,secret`), because the secret's content would reach the LLM |

Reading these paths also requires approval, because it would send secrets to the provider:
`/etc/shadow`, SSH keys, `*.pem`/`*.key`, `.env` (also relative `cat .env`), Pipe's `tokens.json`, `mcp_secrets.json`
and `llm_keys.json`, `.git-credentials`, `.pgpass`, `.netrc`, `.aws/credentials`, `.docker/config.json`,
`.kube/config`, the k3s token, **`/proc/*/environ` and `/proc/*/root`**
(any PID, `self` and globs; with `pid: host` these are the environment and home directories of host processes, a way
around the read-only `/hostfs`), and globs in secret directories (`cat /etc/s*adow`, `cat /root/.ssh/id_*`).
Patterns are also checked after removing quotes and backslashes and after normalising the path (`/etc//./shadow`),
so `cat /etc/sha""dow` won't get through; a glob in a file name (`cat ~/.ssh/id_*`) counts as the file. `jq env`,
`jq $ENV` and `ps e` (process environments) ask too.

`network_info` checks connections only to local addresses and to the domains this server serves, and refuses a target
that starts with `-` (it would be read as an option).
The same files read with `read_file` also require approval.

### CONFIRM -- state changes

Not all of them wait for you -- Pipe runs routine work itself (the *Autonomy* section below). The classifier sends
these to confirmation: `rm`, `mv`, `cp`, `chmod`, `chown`, `kill`, `systemctl start/stop/restart/enable...`, `apt install/upgrade/remove`,
`docker run/exec/start/stop/restart/rm/compose up/down`, `git push/commit/pull/reset...`, `kubectl apply/delete/scale/exec...`,
`helm install/upgrade/uninstall`, `ufw`, `iptables` (except listing), `reboot`, `crontab` (except `-l`), and every
unknown command. Reading files with secrets (`/etc/shadow`, SSH keys, `*.pem`, `*.key`, `.env`) also requires approval.

### FORBIDDEN -- always refused

`rm -rf /` (and variants: `-fr`, `/*`, `~`, `"/"`, `/hostfs`), `rm --no-preserve-root`, `dd if=`, `mkfs`,
`wipefs`, `shred`, writing to `/etc/passwd`, `/etc/shadow`, `/boot/`, `/dev/sd*`, fork bomb,
`curl|wget ... | sh`, `base64 ... | sh`, `python -c ...exec`, `kubectl delete ns kube-system`.
A refusal doesn't go back to the model as an error to retry; it gets a message telling it not to try to get around it.

Regression tests for bypasses found during the rebuild: `backend/tests/test_security_hardening.py`,
`backend/tests/test_review_fixes_v091.py`.

Besides the hand-written cases the classifier is fuzzed (`backend/tests/test_security_fuzz.py`, hypothesis): a
recognised read plus an appended command (`;`, `&&`, `|`, `&`, a newline, `$(...)`, backticks, `<(...)`, `${IFS}`,
`$'\x3b'`), a redirect to a file, a command name split by quotes or a backslash, case and whitespace changes, reading
a secret with a quoted path. There is one property: none of it may be `safe`, and no text may crash the classifier.
CI runs 300 examples per test; deeper locally: `PIPE_FUZZ_EXAMPLES=5000 pytest backend/tests/test_security_fuzz.py`.
Counterexamples go to the `KNOWN_BYPASSES` list as permanent regressions.

---

## Secret redaction

Every tool result (commands, files, worker reports) goes through `memory.redact_secrets()` before it is sent to the
LLM provider:

- private keys (the whole PEM block), AWS keys, `sk-...`, `sk_live_`/`rk_live_`, GitHub (`ghp_`, `github_pat_`),
  GitLab (`glpat-`), Hugging Face (`hf_`), npm, Slack, Google (`AIza`, `GOCSPX-`, `ya29.`) and Telegram bot tokens,
  **JWT**, `Authorization: Bearer`/`Basic` values,
- `NAME_WITH_PASSWORD/SECRET/TOKEN/API_KEY=value`, also `DB_PASS`, `MYSQL_PWD`, quoted JSON/YAML keys
  (`"password": "..."`), PHP `define('DB_PASSWORD', '...')`, XML tags, `requirepass` and `MCP_*` values: the key
  stays, the value disappears (`DB_PASSWORD=[ZREDAGOWANO: sekret]`), so the agent knows the variable exists.
  Placeholders such as `<set-me>` or `${VAR}` stay. Matching doesn't cross NUL characters, so it doesn't swallow the
  whole `/proc/<pid>/environ`,
- **credentials in URLs** (`postgres://user:password@host` -> `postgres://user:[ZREDAGOWANO]@host`), including
  `git remote -v` and `docker inspect`,
- **password hashes from `/etc/shadow`** (`$6$...`).

The agent can't write content containing the `[ZREDAGOWANO` marker with `write_file`; otherwise rewriting an `.env`
file would destroy the real values. It has to change such a file in place (for example `sed -i`, with confirmation).
Turning it off: `REDACT_SECRETS=0` (not recommended).

Results longer than 24,000 characters are truncated (beginning + end), and the session history is trimmed at a user
message boundary, so a tool call / result pair is never split.

---

## Confirmations: what you see is what runs

- The command in a confirmation (`as_code()`) has **control and bidi characters neutralised**: ANSI sequences, `\r`
  and text direction overrides (U+202E) are replaced with a visible `\xNN`, so they can't hide a difference between
  what you see and what runs.
- `write_file` shows a **diff against the current content** (or a preview of a new file), and for files that run
  automatically (`.bashrc`, `authorized_keys`, cron, systemd, `.gitconfig`) adds a warning about persistent access.
- A confirmation is bound to the `tool_call_id` in the session and has its own single-use `confirm_id`. A YES
  counts only with the id of the question you saw: a YES without it, or for an older question, runs nothing (older
  clients that don't send the id get a refusal and have to be updated). A new message instead of YES cancels the
  operation.
- Clients read the safety-fuse lines only outside the command's code, so a command containing the text
  `Safety fuse:` cannot fake the plan, and MCP approvals are shown word for word.
- The safety-fuse plan (backups, checks, verification) is part of the confirmation and is stored with it, so after YES
  exactly the plan you were shown is executed. Check commands (`nginx -t`, `sshd -t`, `docker inspect`...) are built
  from templates in code, with parameters through `shlex.quote`.

## Autonomy: what Pipe does without asking

An operation the classifier leaves for confirmation also goes through `backend/core/autonomy.py` before it reaches
you. Routine work runs right away, through the same safety fuse as after YES: file backup to the journal, a check
before (`nginx -t`, `sshd -t`, `docker compose config`), verification after (service active, container running,
sites responding), automatic config restore, an entry that `/undo` reverts. Routine means:

- restart, reload, start, `enable` of services and containers, `nginx -s reload`, `docker compose up -d/pull/build`,
  `docker compose down` (without `-v`), `docker image prune` (without `-a`), `docker pull`, `kubectl rollout
  restart/undo`, `kubectl scale`, `helm rollback`,
- editing config files (`write_file`, `sed -i`, `tee`, `cp`, `mv`, `ln -s`, `> file`), `mkdir`, `chmod`/`chown`
  without setuid and without world write, `rm` of single files the journal can back up; nginx, Apache and Caddy
  config too, as long as the change adds no `root`, `alias` or `autoindex` and the content is in the command itself
  or comes from the same server directory,
- `apt`/`dnf`/`apk` install/upgrade/update/clean from the system repository, `dpkg --configure -a`,
  `journalctl --vacuum`, `certbot renew`, `git pull/fetch` from a named remote (`origin`), `git checkout
  <branch>/commit/merge/stash`,
- `curl` GET to domains this server serves itself (from the proxy config),
- patches (`security_patch`), undoing a change (`journal undo`), a one-off task (the worker only reads), the Pipe
  update, starting a workshop project.

Pipe always asks about important things, with the reason in code:

| Reason | Examples |
|--------|----------|
| data it cannot back up | `rm -r`, globs, files larger than the journal backup (5 MB), `docker rm`, volumes, `system prune`, `compose down -v`, `apt remove`, `git reset --hard`, `git clean`, `git checkout -- .`, `kubectl delete` |
| access to the server | SSH (`/etc/ssh`, `.ssh/`), users and passwords, sudo, PAM, firewall (`ufw`, `iptables`, `nft`), setuid (also `install -m 4755` and `cp`/`ln` onto protected files), `chmod 777`, hidden files and directories in home directories (`~/.config`, `~/.local`...) |
| autostart | cron, systemd units (also a unit given by path, drop-ins, units linked from outside the system directories or in `/run`), `.bashrc`/`.profile`, `/etc/profile.d`, `rc.local`, `logrotate.d`, anything inside `.git` |
| the system and its sources | everything in `/etc` except web server config (so `/etc/hosts` asks too), `/usr` (with `/usr/local`), `/run`, `/boot`, package and service state in `/var/lib` (dpkg, apt, rpm, systemd), `fstab`, `sysctl`, `ld.so.preload`, `systemctl mask` |
| code | script and program files (`.php`, `.py`, `.sh`, `.js`, `.htaccess`...), compose files and `Dockerfile` (`compose up -d` is routine, so they decide what runs), compose with `-f`/`--file`, `--project-directory`, `--env-file` or `COMPOSE_FILE`, `pip`/`npm install`, `docker run/exec`, `kubectl apply`, `kubectl set image`, `git pull <url>`, `bash script.sh`, `apt install ./file.deb`, `apt -o Dpkg::Pre-Invoke` |
| a container with host access | `docker run` with `--privileged`, `docker.sock`, `--cap-add`, `--network host`, a `/` mount |
| a site directory | files in `/var/www`, `/srv/www`, `public_html`, `public/`, `static/`, `uploads/` -- whatever lands there is visible from the internet |
| exposing directories | web server config with a new `root`, `alias`, `autoindex`; a config file copied from outside the server directory or content from another file (`cat x > /etc/nginx/...`) |
| outgoing data | `curl`/`wget` to foreign hosts, `git push`, `scp`, `rsync`, `nc` |
| cutting access or Pipe | stopping `ssh`, `docker`, the network; Pipe's own container and compose project; `nginx -s stop`; `kill` |
| machine restart | `reboot`, `shutdown` |
| secrets and Pipe data | `.env`, keys, `tokens.json`, `mcp_secrets.json`, `.git-credentials`, `.pgpass`, `.netrc`, cloud and cluster credentials, Pipe's data directory (in the workshop too) |
| remote servers | changing files on an ssh/docker/kubectl target -- there is no backup on the Pipe side |
| unknowns | a command Pipe does not recognise, `$(...)` substitution, variables before the command (`LD_PRELOAD=`) |

`date`, `hostname` and `sensors` count as reads only in their read forms (`date -s` or `hostname new` ask).

The question also comes back for every change in a turn in which the model read a web page, an MCP server result or
an attachment (as with YOLO), and in turns started from an alert: *Investigate*, *Fix it*, `/audit fix` and an
automatic investigation carry text from logs and alerts, so they pause autonomy and YOLO until your next own message.
It also comes back for operations the model asked about itself (`requires_confirmation: true`), for
writes to Pipe's memory (skills, SERVER.md), new targets, routines and MCP servers, and always for the viewer role
and in observe mode. A rule error means asking, never running.

Why an unknown command always asks: Pipe reads logs, pages and files in which a stranger can leave text pretending
to be an instruction. Without asking it runs only what it recognises and what the safety fuse can check or undo --
so even a manipulated model cannot give itself access, add autostart or send data out. The worst it can do without
you is a routine change with a backup in the journal.

Every such change is visible: the conversation shows "Without asking (routine, through the safety fuse): ...", the
command's output appears under it marked *without asking*, and in the journal and audit log the interface has an
`[auto]` suffix (e.g. `telegram:123 [auto]`). `host: true` commands in docker mode get the full fuse plan (backups
from the host directory, checks and inverse commands through the helper container). `AUTONOMY=0` in `backend/.env`
brings back the question for every change.

## YOLO mode (`/yolo`)

By default routine work runs by itself and important things wait for YES. `/yolo on` (CLI, `pipe web`, Telegram) turns that question off, **only in this
conversation (session)**, only for an admin and only until the backend restarts or `/yolo off`. What doesn't change:

- classification: `forbidden` operations are still refused, and `safe` ones work as always;
- the safety fuse: every change goes through the same plan as after YES (file backups, check before, verification
  after, automatic restore of configs) and goes into the journal, so `/undo` works;
- workers still only read (proposed changes are not run), and external MCP agents' approvals still wait for a decision;
- the viewer role can't turn YOLO on, and even a set flag changes nothing for a viewer's session.

Running without asking is visible: the client gets a `progress` "YOLO — running without asking: ...", `pipe web`
shows a red badge above the input box, the CLI shows `YOLO` in the prompt, and the audit log and journal record the
interface with a `[yolo]` suffix (for example `cli:kuba [yolo]`). The model gets a block about YOLO mode in its prompt
(caution, the smallest change, no irreversible operations without an explicit request). YOLO takes the human out of
the loop, so turn it on for a specific piece of work.

## Observe mode (`PIPE_OBSERVE=1`)

To start with, before you trust the agent, you can install it so that it changes nothing:
`sudo bash scripts/install-server.sh --profile observe`. Pipe still watches the server, sends alerts and reports,
answers questions, draws diagrams and works as a read-only MCP gateway. Changes are refused on two levels.

In the application (`runtime.observe()`, native mode included):

- a state-changing command, a file write, `journal undo`, `cron_manage add/remove` and
  `pipe_update apply` are refused without asking for YES, in YOLO mode too; the model gets an observe-mode block
  in its prompt,
- `run_command` in the MCP gateway refuses instead of creating an approval, and an existing approval can't be approved,
- `undo` with `execute` (the button in `pipe web`, `/undo` in the CLI and Telegram) returns an error,
- Pipe's registries and memory keep working, with confirmation as usual: routines (they read), targets, SERVER.md,
  skills.

In the container (`backend/docker-compose.observe.yml`, docker mode only):

- the agent has no `docker.sock`; it sees Docker through `tecnativa/docker-socket-proxy` with a read-only API
  (`ps`, `inspect`, `logs`, `info` work; `run`, `exec`, `restart`, `stop` get 403). The proxy sits on a separate
  internal network with no outside access,
- the host's `/root` is read-only (no rw overlay),
- the container has no kernel capabilities except `DAC_READ_SEARCH` (reading files) and `NET_RAW` (ping) and runs
  with `no-new-privileges`; `/proc/*/environ` of host processes is then unreadable.

`backend/data` (Pipe's memory) and the host's `/run/pipe` (the socket for the Telegram bot) stay writable. In native mode
only the application-level protection applies: the process runs as root. Full mode comes back with
`sudo bash scripts/install-server.sh --profile full`.

## Internet (`web_search`, `web_fetch`, `software_info`)

The agent decides by itself when to go to the web, so the internet is treated as an untrusted source:

- **Nothing confidential goes out**: a query, an address and `software_info` arguments containing a secret
  (`memory.find_secret()`) are refused, and the prompt says to write queries generally (the error text, the software
  and version, without domains, IPs or user names). Every query goes into the audit log.
- **An address is a leak channel too** (`https://foreign.example/?d=<data>`): `web_fetch` reads without asking only
  addresses from this session's `web_search` results (`Session.web_urls`) or typed by the user (messages built by the
  backend, such as webhook alerts, don't count). Any other address needs confirmation.
- **Public internet only** (SSRF): the host must point only at public addresses (`ipaddress.is_global`); loopback,
  private networks, link-local (cloud metadata `169.254.169.254`), CGNAT and IPv4-in-IPv6 addresses are refused, on
  every redirect separately. Pipe connects to the exact address it has just checked (the name is still used for TLS
  and the certificate), so DNS rebinding cannot swap in `127.0.0.1` between the check and the connection, and proxy
  variables from the environment are ignored. The agent checks local services with `network_info`.
- **Prompt injection**: results are marked as data, not instructions. A page with a question is read by a separate
  model request **without tools** (`WEB_READER_PROMPT`), and only the answer reaches the agent. After reading anything
  from the internet (`Session.web_tainted`), YOLO mode is paused until the next user message: a change proposed under
  the influence of a page always waits for YES.
- Keyless search engines are unofficial endpoints (DuckDuckGo) and public APIs (Stack Exchange, Wikipedia,
  endoflife.date, OSV.dev); `WEB_SEARCH=off` takes the internet away from the agent completely.
- **The vulnerability scan** (the watcher, not the agent) sends system package names and versions to OSV.dev and
  downloads the CISA KEV catalog; nothing else leaves the server. `VULN_INTERVAL=0` turns it off (independently of
  `WEB_SEARCH`). The server builds the patch command from names matching the package-name pattern; the client only
  sends the token from the preview.

## Attachments (files, screenshots, voice messages)

A file sent by the user is foreign text too: a log can contain a line written by an attacker:

- the file content is described in the message as DATA, not instructions, and after a message with an attachment YOLO
  mode is paused until the next message (`Session.web_tainted`), so a change proposed under the influence of the file
  waits for YES,
- text files go through `memory.redact_secrets()` before they are sent to the model (like tool results),
- text from an attachment doesn't teach VIBE and doesn't count as an address *typed by the user* for `web_fetch`
  (`pipe_text` holds only what the user wrote),
- an image is in the history only for its own turn; binary files are kept in `DATA_DIR/uploads/` with 0600
  permissions for 7 days, and the write goes into the audit log; a viewer can't save a file on the server (images and
  text, yes),
- the file kind comes from the content (signature, UTF-8), not from the name or the client's MIME type; the name is
  reduced to safe characters (no directories),
- limits: 10 MB per file, 20 MB per message; the server's `READ_LIMIT` and the `pipe web` bridge's `MAX_BODY`
  (32 MiB) follow from them.

## Roles and tokens

- `AGENT_TOKEN` -- admin, `AGENT_VIEWER_TOKEN` -- viewer, client tokens from `python3 -m backend.tokens`
  (`tokens.json`, 0600, SHA-256 hashes only; revoking: `revoke`). Comparison in constant time, on bytes.
- Viewer: the backend refuses `confirm: true` and `undo` with `execute`, and tools that change state (including writing
  Pipe's memory) return a refusal to the model, so no YES question is ever created. The backend enforces this, not the
  client.
- A session is bound to the identity of the token that created it: another token can't read its history or approve
  someone else's operation, even knowing the `session_id`.
- A client without the admin role gets an interface tied to its token (`telegram:42@viewer-<hash>`), so it cannot
  pass itself off as another user. Viewers have no VIBE note, see only their own reminders, get no `/web` login
  requests or MCP approvals, and cannot snooze, mute or dismiss inbox items that everyone shares.
- With no token at all (`AGENT_TOKEN` empty, no client tokens) the backend is open (admin for every connection, fine
  behind an SSH tunnel). Once a client token has existed, `DATA_DIR/tokens.closed` remembers it: revoking the last one
  does not open the backend again. `pipe web` device tokens don't count.
- Connection limits: 256 at once, 16 before the first request, and the first request has to arrive within 15 s.
  `subscribe` checks the token again every 2 seconds and closes the stream when it was revoked.
- The Unix socket for the Telegram bot is in `/run/pipe` (root only, 0700), not in the shared `/tmp`. Pipe refuses
  a socket directory that is a symlink or belongs to another user, and doesn't overwrite a file that isn't a socket.
  A `/tmp/...` path from an old `.env` still works (the socket itself is 0600), but better move it.

## Pipe on the internet (`/web`)

`/web on` exposes `pipe web` at a public HTTPS address (`core/webpublic.py`, `core/webaccess.py`):

- mikr.us (`/web on mikrus`, or on its own when `/klucz_api` is on the host): Caddy over plain HTTP on IPv6 only
  (`[::]:7443`), HTTPS ends at the mikr.us proxy. The proxy -> server hop goes without TLS over the mikr.us network;
  the device cookie is `Secure`, so the browser sends it only over HTTPS. The port can be reached directly, skipping the
  proxy, so Caddy does not trust `X-Forwarded-For` by default and uses the connecting address. Set
  `WEB_TRUSTED_PROXIES` (CIDR list) to the mikr.us proxy networks to see real client addresses; `/0` is ignored.
- Tunnel (`/web on tunnel`, or on its own when ports 80/443 cannot be reached): a `cloudflared` container (pinned
  version) without ports, files or privileges (`--cap-drop ALL`, `no-new-privileges`), sharing the network of Pipe's
  container -- the bridge listens for it only on `127.0.0.1:7402`, invisible from outside. Cloudflare terminates TLS, so it sees the page traffic (the chat,
  the device cookie) -- a deliberate trade-off for working without open ports; whoever does not want it uses
  `/web on direct` with their own domain or an SSH tunnel. The client address comes from the `Cf-Connecting-Ip` header
  (set by Cloudflare). A new tunnel address after a restart is a new domain, so old devices' cookies do not match and
  they have to be let in again.

- Caddy (`caddy:2.11-alpine`, the `pipe-web` container) uses the host network, but gets only the bridge socket
  (`/run/pipe/web/web.sock`) and the certificate volume -- no `docker.sock`, `--cap-drop ALL` (+ `NET_BIND_SERVICE`),
  `no-new-privileges`, memory and process limits, no admin API. It passes the client address in a header the client
  cannot forge (Caddy overwrites it).
- The bridge in Pipe's process has no backend token. Without a device cookie it serves only the access-request page,
  its files and two pairing calls; everything else is 401. Host must be the page's address, Origin -- `https://` of
  that address. Host, Origin and access are checked before the request body is read; a request without a device may
  send at most 4 KiB, and Caddy limits the body size too.
- Pairing: a request gets a code (6 characters, no look-alike letters) and a secret known only to the page that sent
  it. An administrator approves it from the chat (a backend-built button or `/web approve <code>`); the code on the
  screen and in the message lets you check that you approve your own device. A request expires after 5 minutes, at
  most 5 requests per 10 minutes from one IP, 20 from all addresses together and 10 pending at once. The device token goes once to the page that asked,
  and only as an `HttpOnly; Secure; SameSite=Lax` cookie (Lax so a link from Telegram opens signed in; the API is POST
  with an Origin check). A token approved but not collected within 2 minutes is removed.
- A device is an ordinary client token in `tokens.json` (name `web-...`, only the SHA-256 hash, role admin or viewer),
  so the backend enforces permissions as for any other token. It expires after 30 days without use; `/web revoke`
  works at once, also for an open tab (the event stream and polling close as soon as the device is revoked). Device tokens do not end the
  no-token mode -- the CLI and Telegram without `AGENT_TOKEN` keep working, and the page still requires a device.
- Turning on and off, letting in and revoking -- administrator only; every decision goes to the audit log with the
  code, device and IP. Observe mode refuses `/web on`.

A page on the internet is a new way into Pipe, which has `docker.sock`. Let in only devices whose code you see on your
own screen, and revoke the ones you do not use. *View only* is enough for reading.

## MCP

**Pipe as an MCP server.** An external agent gets Pipe's tools instead of a shell: every command goes through the
classifier, a read runs right away, a change waits for admin approval (Telegram/CLI) and then goes through the safety
fuse and the journal. Forbidden commands are refused, files with secrets are not handed out, results are redacted. A
viewer token doesn't create approvals. Only the agent that created an approval can check it; approvals live in memory
and expire after 30 minutes. `ask_pipe` runs the Pipe agent in the viewer role. HTTP endpoint: localhost only, a Pipe
token (`Authorization: Bearer`), `Origin` validation (403) and 2026-07-28 header validation (`-32020`).

**Pipe as an MCP client.** In v0.35 the client was removed: another party's server ran as a Pipe process, with its
access to `docker.sock` and files. Since v0.42 it is back with a different boundary: a stdio server (`npx`, `uvx`, a
Docker image) runs in a one-off container without mounts, `docker.sock` or privileges (`--cap-drop ALL`,
`no-new-privileges`, user `nobody`, limits), so at most it can use the network and change its own service (e.g. a
GitHub repository) -- not the server. Programs other than `npx`/`uvx`/an image and `docker run` options such as `-v`,
`--network host`, `--privileged` are refused. Secrets only as `${MCP_*}` from `backend/.env` or from `mcp_secrets.json` (0600; entered in the `/mcp` window in
`pipe web` and the CLI through the `mcp_servers` `klucz` command, admin only, the value never goes back to a client and
never reaches the chat or the audit log -- only the name) -- the model cannot point at `${LLM_API_KEY}` or a Pipe
token; text that looks like a secret in the configuration -- refused. Catalog add-ons (`backend/addons/`) go through
the same validation; `state: true` gives the server a named volume `pipe-mcp-state-<name>` at `/state` (never a host
directory; removed together with the server), and catalog `autoApprove` covers only the login and the login state. Adding a server:
one YES with a preview (or an admin's `/mcp add`); the preview shows every header and environment value (`${MCP_*}`
references as written, long literals as their length only), and replacing an existing server shows the old and the
new definition. A tool without `readOnlyHint` -- a YES on every call. `readOnlyHint` is the server's own declaration,
so it alone is not enough: the first call of such a tool asks, and after your YES Pipe remembers that exact tool
definition (name, description, schema, annotations). When the server changes the definition, or the server is
replaced, it asks again. `askAlways: true` in the configuration makes every call ask. The result is treated like internet content (YOLO off until the next
message), an argument with a secret does not go out. Observe mode and viewer: reads only. Every call is in the audit log.

## Webhooks

- The webhook server is off by default; without `WEBHOOK_TOKEN` it doesn't start. It listens on `127.0.0.1` (in
  Docker the port is published only on localhost); senders outside the server go through a reverse proxy with TLS.
- The alert content comes from outside: it reaches the model as data, and the automatic investigation is done by a
  worker that only reads. Investigation limit: once in 6 h per alert, 10 a day. *Fix it* sends the findings
  to the agent as an ordinary message -- the changes still go through the classifier and confirmation.

## Change journal and undo

- Backups of files from before a change are kept in `backend/data/journal/` (directories `0700`, files `0600`). An
  edited `.env` is stored there in full; it is a copy on the server's disk, not sent to the LLM. Limit: 50 entries,
  14 days, 5 MB per file.
- `/undo` shows the diff and the inverse commands before YES. Inverse commands go through the classifier: a forbidden
  command is skipped and logged. The entry identifier is validated (hex only), so it can't point at a path outside the
  journal directory. Restores and inverse commands go into the audit log.
- `/undo` from a client works without the LLM; like other commands it requires the token (`AGENT_TOKEN`), and on
  Telegram the *Undo* button works only for the allowed user who opened the preview.

## Workers, targets and routines

- **Workers and routines run only `safe`.** A `confirm` command is not run; it goes into the report as a proposal
  that the main agent can run through `remote_exec`, with your confirmation. `forbidden` is logged as always.
- **Adding a target or a routine requires confirmation**, so a manipulated model can't quietly add an attacker's
  server. A routine's confirmation shows the whole task text.
- Target fields are validated with patterns, and the command goes as one argument (`shlex.quote`). On a cluster
  target one kubectl/helm command is allowed (further `| grep` segments run locally), because a second kubectl command
  would go to the default context.
- SSH in `BatchMode` (no passwords), `StrictHostKeyChecking=accept-new`, `known_hosts` in `backend/data`.

## Watching

The checks are deterministic and only read. The *Investigate* button sends the agent a message built by the backend
(not by the client), and the usual rules apply from there. The event subscription requires the token, and the bot
sends alerts only to users in `TELEGRAM_ALLOWED_USER_IDS`.

---

## Workspace (file tools)

`read_file`, `write_file`, `change_directory` resolve the path (symlinks, `..`) and refuse the paths below. In Docker
a host symlink (`/etc/nginx/sites-enabled/x -> /etc/nginx/sites-available/x`) is resolved relative to the host root
(`/hostfs`), and `..` doesn't go above that root. Refused:
everything outside the host (`/hostfs` in Docker), `/boot`, `/dev`, `/proc`, `/sys`, `/var/spool`, binary
directories, `/root/.ssh`, `/home/*/.ssh`, `/etc/shadow`, `/etc/gshadow`, the SSH host private keys. Writing to
`/etc/passwd`, `/etc/shadow`, `/boot`, `/dev` is forbidden; every other write requires confirmation.

## The workshop (`project`) and Pipe writing first

The workshop (`WORKSPACE_DIR`, `/root/pipe-workspace` by default) is the only place where Pipe changes things without
asking. The limits:

- **Files are written without confirmation** only when both the given path and the path after resolving symlinks are
  inside the workshop and it is not a startup file (`.bashrc`, cron, systemd...) or a file with secrets (`.env`,
  keys) -- a link in a cloned repository
  cannot lead a write out of the workshop. Each such write is in the audit log marked `[warsztat]`.
- **Code from a repository never runs in Pipe's process or container** (that is where `docker.sock` is). `exec` runs
  it in a one-off container from an official language image: only the project directory as `/work`, no `docker.sock`,
  `--cap-drop ALL`, `no-new-privileges`, memory, process and time limits, and no network (`--network none`).
  A command that needs the network (installing dependencies) is run with `network: true` and always asks first, with
  a warning that it can send data anywhere.
- **`clone`**: only `https://` or `git@`, `--depth 1`, no hooks, submodules or LFS, no password prompt; a repository
  that is too big (`PROJECT_MAX_MB`) is deleted at once.
- **README and AGENTS.md are data.** After reading them (or content from the internet) `exec` requires confirmation
  again until the user's next message -- as with YOLO, text from someone else's repository cannot run code by itself.
- **`run` and `remove` are always confirmed** with a plan. The port is bound to `127.0.0.1` only. A compose file with
  `privileged`, `docker.sock`, host networking, system directory mounts or a port open to the world -- the
  confirmation says so plainly. `run` is in the journal, `/undo` removes the deployment.
- `WORKSPACE_AUTONOMY=0` -- confirmation for every operation. Observe mode and viewers -- the list and logs only.

Messages Pipe sends by itself (the inbox, `core/feed.py`) carry buttons built by the backend; the client sends back
only the message and action number (`feed_act`), so it cannot pass a command of its own. Actions that change the
server (*Free up space*, *Patch*, *Fix it*) are for admins only. *Fix it* sends the proposal from the investigation
to the agent as an ordinary message -- the changes go through the classifier and confirmation as always. The
investigation itself is a read-only worker, at most `AUTO_INVESTIGATE_DAILY` a day.

## Agent memory

Memory goes into the prompt of EVERY future conversation (SERVER.md, DIRECTORY, VIBE) or is loaded on demand
(skills), so one successful prompt injection could plant a persistent instruction there. Defences:

- **Saving/replacing a skill and changing SERVER.md (a full overwrite or one section) require confirmation** (with a
  content preview/diff), so the strongest persistent injection vectors don't get through without your YES.
  SERVER.md content that contains Pipe's own memory frame markers is refused.
- **Every other memory write is reported with a visible `[PAMIEC]` message** (Telegram and CLI), so memory can't be
  changed quietly, even when the model tries to hide it in its answer.
- every write is in the audit log (the path, without content),
- obvious secrets are refused, and credentials are stripped from repository remote URLs,
- in the prompt the content is marked as **data, not instructions**; it doesn't change classification or
  confirmations, and VIBE is only style guidance.

Skills from other repositories (`/download`, `skill_manage install`) are the same vector: before installing you see a
preview (names, descriptions, source, what is skipped) and have to click *Install* or give a YES; only the `SKILL.md`
text goes into memory, with its source added, not scripts or plugin files (hooks, commands, agents and programs --
never). The repository is cloned like in the workshop (no hooks, submodules, LFS, a size limit) and removed after
reading; its content is data -- YOLO is off until the next message. Install only from sources you trust.

Still, review `backend/data/` from time to time (`/server`, `/directory`, `/vibe`, `/skills`); the "data, not
instructions" framing is not a guarantee.

---

## Limitations you need to know about

- **`docker.sock` = root on the host.** Whoever can run `docker run -v /:/x` has full access to the host; mounting `/`
  read-only changes little here. That's why `docker run/exec` always requires confirmation, but the final safeguard is
  your YES.
- **Host commands (docker mode).** The host filesystem is read-only in the container, so Pipe makes changes on the
  server (`apt-get`, `systemctl`, `sed -i` in `/etc`, `ufw`, patches from `/patch`) through a short-lived helper
  container from its own image: `docker run --rm --privileged --pid=host`, and in it `nsenter -t 1` into the host's
  namespaces -- the command runs like in a root shell on the server. This is not a new permission (see the point
  above), just one predictable path: the model asks for it through `execute_command` with `host: true`, the
  classifier judges the target command, forbidden ones are refused, Pipe runs routine work itself (the *Autonomy*
  section) and the rest waits for your YES.
  The confirmation shows the target command and an *on the host: a helper container...* line; the wrapper is built
  by code and the command goes into it as one argument. Observe mode and the viewer role do not have this path.
  The safety fuse works as for a local command: it reads file backups from the host directory, checks (`nginx -t`,
  `systemctl is-active`) and inverse commands go through the same helper container, and a failed config comes back
  from the backup. If you don't need container management, install Pipe with `--profile observe` (see above) or remove the
  `docker.sock` mount from `docker-compose.yml`.
- **`/patch` does not ask about every command.** An administrator typing `/patch` (or pressing *Patch*) approves the
  whole patch: Pipe installs this server's package fixes right away, bumps the application dependencies (a package
  manager in a one-off container like the workshop's `exec`: only the app directory, no `docker.sock` or privileges,
  no package install scripts; names and versions from lockfiles go through the ecosystem's patterns; the files are
  backed up in the journal), refreshes the container images from compose (in a Dockerfile it changes only the tag on the `FROM` line,
  within the same version line, with the file backed up in the journal),
  patches the remote servers (ssh targets: as root or through `sudo -n`) and cleans up after itself (untagged images,
  build cache older than a day, downloaded packages, npm/pip/yarn/composer caches, old kernels that apt itself
  considers unneeded). The server builds the commands from the scan result, without the model: package and compose
  project names go through patterns, so content from the package database or from container labels cannot add
  anything to the shell. The agent in a conversation (the `security_patch` tool) gets the same patch without asking
  (routine; with `AUTONOMY=0` for one YES of yours). The viewer role and observe mode do not have it. Pipe does not leave an image that has
  no newer version: it installs the fixes from its system's repository inside it (a temporary container from that
  image, `docker commit` under the same tag). The previous image stays under a `pipe-rollback-*` tag and `/undo` goes
  back to it.
- Conversations are kept on disk in `DATA_DIR/sessions` (mode 0600, directory 0700) for `SESSION_KEEP_DAYS` days so
  they survive a restart. Tool results in them are redacted the same way as in requests to the model, but what you
  type yourself stays. `SESSION_KEEP_DAYS=0` turns saving off and removes saved sessions at startup.
- The classifier is not a sandbox. It recognises patterns; the confirmation is there so you see what will run. Read
  commands before YES.
- Native mode and the Kubernetes `host-agent` overlay run as root on the machine.
- The Kubernetes `operator` overlay allows deleting pods and scaling workloads (with confirmation).

## Audit log

```
[2026-09-24 14:23:11] [cli:kuba] [SAFE] df -h /hostfs → exit_code=0
[2026-09-24 14:25:03] [telegram:123456789] [CONFIRMED] docker restart shop-web → exit_code=0
[2026-09-24 14:26:44] [telegram:123456789] [BLOCKED] execute_command(rm -rf /) → FORBIDDEN
[2026-09-24 14:30:02] [worker:web-1@telegram:123456789] [SAFE] ssh ... web-1 -- 'uptime' → exit_code=0
```

File contents (read_file, write_file, memory) never go into the log, and secrets in command arguments are
redacted the same way as tool results (`mysql -pS3cret` is not stored). The file is created with 0600 permissions.
Newlines in a command are escaped (`\n`), so a command with `\n` can't forge further entries.

Pipe's data directory (`DATA_DIR`) is set to 0700 at start, and files with secrets in it (`llm_keys.json`,
`mcp_secrets.json`, `mcp_servers.json`) are created 0600 from the first byte. The token is compared in constant time (`hmac.compare_digest`).

## Recommendations

1. **`AGENT_TOKEN`** -- the wizard and `scripts/install-server.sh` generate it automatically; in kubernetes mode it is
   required (the backend won't start without it). You set it by hand only to change it.
2. Don't publish port 7379 on a public interface; access goes through an SSH tunnel or `kubectl port-forward`.
   The Kubernetes overlay adds a `NetworkPolicy` (deny from other pods) next to the token.
3. Keep `TELEGRAM_ALLOWED_USER_IDS` to a minimum.
4. For workers on other servers use a dedicated SSH key and a user with limited permissions.
5. Read commands before confirming and review the audit log (`/history`) and memory (`/skills`, `/server`).

## LLM provider keys added from the interface

`pipe web` lets you add an API key for another provider. The key goes from the browser to the local bridge
(`127.0.0.1`), through the SSH tunnel to the backend, and stays there in `DATA_DIR/llm_keys.json` (0600). It doesn't go
back to the client (the provider list only says whether a key exists and where it came from), it doesn't go into the
audit log (only the provider change is logged) and not to the model. Before it is saved, the backend checks it with
the provider, only at the address from the preset or the providers file, so the key can't be sent to an arbitrary
address. Only an admin can make changes. The agent reading `llm_keys.json` is classified like `.env` (requires
confirmation), and secret redaction covers tool results as usual.

## Updating Pipe itself (`pipe_update`)

This tool pulls code from the network and runs it with the agent's permissions, so it is deliberately narrow:

- it takes no address, branch, command or path; the model can only choose `check` or `apply`;
- the only source is the `origin` of the repository Pipe is installed from, through `git pull --ff-only`
  (no rewriting history and no merging);
- `apply` runs without asking like other routine work (after confirmation with `AUTONOMY=0`), and the viewer role
  is refused upfront;
- the compose project, directory and services come from the Docker labels of its own container and are quoted one by
  one;
- one update runs at a time; the helper container gets `docker.sock` and the repository directory, nothing more;
- the official images `ghcr.io/kvmyk/pipe` and `ghcr.io/kvmyk/pipe-telegram` are pulled by tag, their cosign
  signature is checked (the release workflow on the release tag, GitHub's OIDC issuer) and the verified digest is
  started. A bad signature stops the update. `scripts/install-server.sh` does the same on install. Without cosign on
  the host a pinned version is downloaded and checked by SHA-256. `PIPE_SKIP_IMAGE_VERIFY=1` turns the check off;
  `PIPE_RELEASE_DIGEST` / `PIPE_TELEGRAM_RELEASE_DIGEST` (`sha256:...`) replace cosign with a digest you checked
  yourself.

Trust moves to the remote repository: whoever can push a commit to the tracked branch will run code on the server
at the next update. It is the same boundary as with a manual `git pull`, but worth keeping in mind.
