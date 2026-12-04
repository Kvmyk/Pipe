#!/usr/bin/env bash
# Instalacja backendu Pipe na serwerze (Docker albo natywnie z systemd).
#
#   sudo bash scripts/install-server.sh                  # z repozytorium, tryb docker, kreator pyta o providera
#   sudo bash scripts/install-server.sh --mode native    # bez Dockera: venv + systemd
#
# Bez pytan (cloud-init, Ansible, CI) — konfiguracja ze zmiennych srodowiska:
#   sudo LLM_PROVIDER=gemini LLM_API_KEY=... bash scripts/install-server.sh --non-interactive
#
# Jezyk agenta (prompty, komunikaty, alerty): --lang en|pl albo zmienna PIPE_LANG (domyslnie en); kreator tez o niego pyta.
# English: sudo bash scripts/install-server.sh --lang en
#
# Na swiezym serwerze bez repozytorium skrypt sam je sklonuje (--repo, --dir).
# Docker: pobiera podpisany obraz wydania z ghcr.io (tag = plik VERSION); --build buduje lokalnie ze zrodel.
# Podpis oficjalnego obrazu (cosign) jest sprawdzany przed uruchomieniem; bez cosign pobierana jest przypieta
# wersja z suma SHA-256. PIPE_SKIP_IMAGE_VERIFY=1 wylacza weryfikacje; PIPE_RELEASE_DIGEST i
# PIPE_TELEGRAM_RELEASE_DIGEST (sha256:...) zastepuja cosign digestem sprawdzonym samodzielnie.
# --profile observe: Pipe tylko czyta (bez zapisu do Dockera, /root tylko do odczytu, PIPE_OBSERVE=1);
# --profile full wraca do pelnego trybu. Bez --profile ponowna instalacja zostawia tryb z backend/.env.
# Kubernetes: patrz deploy/kubernetes/README.md (kubectl apply -k).
set -euo pipefail

MODE="docker"
DIR="/opt/pipe"
REPO="${PIPE_REPO:-https://github.com/Kvmyk/pipe.git}"
BRANCH="${PIPE_BRANCH:-main}"
NON_INTERACTIVE=0
BUILD=0
PROFILE=""

usage() {
  sed -n '2,20p' "$0" | sed 's/^# \{0,1\}//'
  echo
  echo "Opcje: --mode docker|native  --profile full|observe  --dir KATALOG  --repo URL  --branch GALAZ  --lang pl|en  --build  --non-interactive"
}

while [ $# -gt 0 ]; do
  case "$1" in
    --mode) MODE="${2:?}"; shift 2 ;;
    --dir) DIR="${2:?}"; shift 2 ;;
    --repo) REPO="${2:?}"; shift 2 ;;
    --branch) BRANCH="${2:?}"; shift 2 ;;
    --lang) case "${2:?}" in en|pl) PIPE_LANG="$2"; export PIPE_LANG ;; *) echo "--lang: en | pl" >&2; exit 2 ;; esac; shift 2 ;;
    --non-interactive|-y) NON_INTERACTIVE=1; shift ;;
    --build) BUILD=1; shift ;;
    --profile) case "${2:?}" in full|observe) PROFILE="$2" ;; *) echo "--profile: full | observe" >&2; exit 2 ;; esac; shift 2 ;;
    -h|--help) usage; exit 0 ;;
    *) echo "Nieznana opcja / unknown option: $1" >&2; usage >&2; exit 2 ;;
  esac
done

case "$MODE" in docker|native) ;; *) echo "--mode: docker | native" >&2; exit 2 ;; esac

t() { case "${PIPE_LANG:-en}" in pl*|PL*) printf '%s' "$1" ;; *) printf '%s' "$2" ;; esac; }  # t "polski" "english"
log() { printf '\033[36m[pipe]\033[0m %s\n' "$*"; }
die() { printf '\033[31m[pipe] %s\033[0m %s\n' "$(t 'BLAD:' 'ERROR:')" "$*" >&2; exit 1; }

[ "$(id -u)" -eq 0 ] || die "$(t 'uruchom jako root (sudo) — Pipe zarzadza calym serwerem.' 'run as root (sudo) — Pipe manages the whole server.')"

# ─── Menedzer pakietow ───────────────────────────────────────────────────────
if command -v apt-get >/dev/null 2>&1; then PM=apt
elif command -v dnf >/dev/null 2>&1; then PM=dnf
elif command -v yum >/dev/null 2>&1; then PM=yum
elif command -v apk >/dev/null 2>&1; then PM=apk
elif command -v pacman >/dev/null 2>&1; then PM=pacman
elif command -v zypper >/dev/null 2>&1; then PM=zypper
else PM=none
fi

pkg_install() {
  case "$PM" in
    apt) DEBIAN_FRONTEND=noninteractive apt-get update -qq && DEBIAN_FRONTEND=noninteractive apt-get install -y -qq "$@" ;;
    dnf) dnf install -y -q "$@" ;;
    yum) yum install -y -q "$@" ;;
    apk) apk add --no-cache "$@" ;;
    pacman) pacman -Sy --noconfirm --needed "$@" ;;
    zypper) zypper --non-interactive install "$@" ;;
    *) die "$(t 'nie rozpoznano menedzera pakietow — zainstaluj recznie:' 'package manager not recognised — install manually:') $*" ;;
  esac
}

need() {  # need <komenda> <pakiet...>
  local cmd="$1"; shift
  command -v "$cmd" >/dev/null 2>&1 || { log "$(t Instaluje Installing) $*"; pkg_install "$@"; }
}

need git git
need python3 python3

# ─── Kod ────────────────────────────────────────────────────────────────────
# Uruchomiony z repozytorium — uzyj go; inaczej sklonuj do $DIR.
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
if [ -f "$SCRIPT_DIR/../backend/server.py" ]; then
  DIR="$(cd "$SCRIPT_DIR/.." && pwd)"
  log "$(t Repozytorium Repository): $DIR"
elif [ -d "$DIR/.git" ]; then
  log "$(t Aktualizuje Updating) $DIR"
  git -C "$DIR" pull --ff-only
else
  log "$(t Klonuje Cloning) $REPO ($BRANCH) -> $DIR"
  git clone --branch "$BRANCH" --depth 1 "$REPO" "$DIR"
fi
cd "$DIR"

# ─── Konfiguracja LLM ───────────────────────────────────────────────────────
if [ "$NON_INTERACTIVE" -eq 1 ]; then
  python3 -m backend.configure --from-env
elif [ ! -f backend/.env ] || ! grep -qE '^LLM_(PROVIDER|BASE_URL)=.+' backend/.env; then
  python3 -m backend.configure
else
  log "$(t 'backend/.env juz istnieje — pomijam kreator (zmiana: python3 -m backend.configure)' 'backend/.env already exists — skipping the wizard (to change: python3 -m backend.configure)')"
  # Kreator pominiety — jezyk podany jawnie (--lang / PIPE_LANG) i tak trafia do backend/.env.
  if [ -n "${PIPE_LANG:-}" ]; then
    if grep -q '^PIPE_LANG=' backend/.env; then
      sed -i "s#^PIPE_LANG=.*#PIPE_LANG=$PIPE_LANG#" backend/.env
    else
      printf 'PIPE_LANG=%s\n' "$PIPE_LANG" >> backend/.env
    fi
  fi
fi
# Od tej chwili jezykiem instalatora jest ten zapisany w backend/.env (np. wybrany w kreatorze).
if [ -f backend/.env ]; then
  SAVED_LANG="$(sed -n 's/^PIPE_LANG=//p' backend/.env | head -n1)"
  if [ -n "$SAVED_LANG" ]; then PIPE_LANG="$SAVED_LANG"; export PIPE_LANG; fi
fi
mkdir -p backend/data

# Profil: observe = PIPE_OBSERVE=1 w backend/.env (+ nakladka compose w trybie docker), full = 0, brak = bez zmian.
if [ -n "$PROFILE" ] && [ -f backend/.env ]; then
  observe_value=0; [ "$PROFILE" = observe ] && observe_value=1
  if grep -q '^PIPE_OBSERVE=' backend/.env; then
    sed -i "s#^PIPE_OBSERVE=.*#PIPE_OBSERVE=$observe_value#" backend/.env
  else
    printf 'PIPE_OBSERVE=%s\n' "$observe_value" >> backend/.env
  fi
fi
OBSERVE=0
if [ -f backend/.env ] && grep -qE '^PIPE_OBSERVE=(1|true|yes|on)$' backend/.env; then
  OBSERVE=1
  log "$(t 'Profil obserwacji: Pipe czyta i pilnuje, ale niczego nie zmienia (--profile full wylacza)' 'Observe profile: Pipe reads and watches but changes nothing (--profile full turns it off)')"
fi

# Zsynchronizuj AGENT_TOKEN (inaczej bot sie nie polaczy) i PIPE_LANG (ten sam jezyk) do .env bota Telegram.
sync_to_telegram() {  # sync_to_telegram KLUCZ
  local key="$1" value
  value="$(sed -n "s/^$key=//p" backend/.env | head -n1)"
  [ -n "$value" ] || return 0
  if grep -q "^$key=" clients/telegram/.env; then
    grep -q "^$key=$value\$" clients/telegram/.env || \
      sed -i "s#^$key=.*#$key=$value#" clients/telegram/.env
  else
    printf '%s=%s\n' "$key" "$value" >> clients/telegram/.env
  fi
}
if [ -f backend/.env ] && [ -f clients/telegram/.env ]; then
  sync_to_telegram AGENT_TOKEN
  sync_to_telegram PIPE_LANG
fi

# ─── Docker ─────────────────────────────────────────────────────────────────
compose() {
  if docker compose version >/dev/null 2>&1; then docker compose "$@"
  elif command -v docker-compose >/dev/null 2>&1; then docker-compose "$@"
  else die "$(t 'brak docker compose' 'docker compose not found')"; fi
}

# RHEL, AlmaLinux, Rocky: dystrybucja nie ma Dockera, jest tylko repozytorium Dockera (wspolne dla tej rodziny).
docker_ce_rpm() {
  log "$(t 'Dystrybucja nie ma Dockera — dodaje repozytorium download.docker.com' 'The distribution has no Docker — adding the download.docker.com repository')"
  cat > /etc/yum.repos.d/docker-ce.repo <<EOF
[docker-ce-stable]
name=Docker CE Stable
baseurl=https://download.docker.com/linux/centos/$(rpm -E %rhel)/\$basearch/stable
enabled=1
gpgcheck=1
gpgkey=https://download.docker.com/linux/centos/gpg
EOF
  pkg_install docker-ce docker-ce-cli containerd.io docker-compose-plugin
}

install_docker() {
  command -v docker >/dev/null 2>&1 && return
  log "$(t 'Instaluje Dockera z repozytorium dystrybucji' 'Installing Docker from the distribution repository')"
  case "$PM" in
    apt) pkg_install docker.io; pkg_install docker-compose-v2 2>/dev/null || pkg_install docker-compose ;;
    dnf|yum) pkg_install docker docker-compose-plugin 2>/dev/null || pkg_install moby-engine docker-compose 2>/dev/null || docker_ce_rpm ;;
    apk) pkg_install docker docker-cli-compose ;;
    pacman) pkg_install docker docker-compose ;;
    zypper) pkg_install docker docker-compose ;;
    *) die "$(t 'zainstaluj Dockera recznie:' 'install Docker manually:') https://docs.docker.com/engine/install/" ;;
  esac
  systemctl enable --now docker 2>/dev/null || rc-update add docker default 2>/dev/null || true
  service docker start 2>/dev/null || true
}

# docker-compose.yml montuje /etc/localtime. Minimalne obrazy (LXC) go nie maja, a Docker utworzylby w tym miejscu
# katalog, przez ktory kontener nie wstaje — takze przy kolejnych probach, wiec taki katalog tez usuwamy.
ensure_localtime() {
  [ -f /etc/localtime ] && return
  if [ -d /etc/localtime ]; then rmdir /etc/localtime 2>/dev/null || true; fi
  [ -f /usr/share/zoneinfo/UTC ] || pkg_install tzdata
  [ -e /etc/localtime ] || ln -s /usr/share/zoneinfo/UTC /etc/localtime
}

# Obraz wydania (ghcr.io/kvmyk/pipe:<VERSION>) po sprawdzeniu podpisu (backend/release_images.py) albo, gdy nie
# da sie go pobrac lub podano --build, budowa lokalna ze zrodel. Zly podpis przerywa instalacje.
# PIPE_VERSION czyta backend/docker-compose.yml.
start_containers() {  # start_containers [USLUGA...]
  local files=(-f docker-compose.yml)
  [ "$OBSERVE" -eq 1 ] && files+=(-f docker-compose.observe.yml)
  # --remove-orphans: po przejsciu observe -> full znika kontener proxy Dockera
  if [ "$BUILD" -eq 1 ]; then
    printf '%s\n' '{"services":{"vps-agent":{"labels":{"io.pipe.build-source":"1"}}}}' |
      compose "${files[@]}" -f - up -d --build --remove-orphans "$@"
    return
  fi
  local cli=(docker compose)
  if ! docker compose version >/dev/null 2>&1; then
    command -v docker-compose >/dev/null 2>&1 || die "$(t 'brak docker compose' 'docker compose not found')"
    cli=(docker-compose)
  fi
  python3 -I release_images.py install "${cli[@]}" "${files[@]}" -- "$@"
}

if [ "$MODE" = "docker" ]; then
  install_docker
  ensure_localtime
  PIPE_VERSION="$(tr -d '[:space:]' < VERSION)"; export PIPE_VERSION
  cd backend
  if [ -f ../clients/telegram/.env ]; then
    log "$(t 'Uruchamiam backend + bota Telegram' 'Starting the backend + Telegram bot')"
    start_containers
  else
    log "$(t 'Uruchamiam backend (bot Telegram: utworz clients/telegram/.env i powtorz)' 'Starting the backend (Telegram bot: create clients/telegram/.env and run again)')"
    start_containers vps-agent
  fi
  cd ..
fi

# ─── Native (systemd) ───────────────────────────────────────────────────────
if [ "$MODE" = "native" ]; then
  command -v systemctl >/dev/null 2>&1 || die "$(t 'tryb native wymaga systemd' 'native mode needs systemd')"
  # `venv --help` dziala tez bez ensurepip — sprawdzamy to, czego venv naprawde potrzebuje
  if ! python3 -c "import ensurepip, venv" >/dev/null 2>&1; then
    case "$PM" in
      apt) pkg_install python3-venv ;;
      dnf|yum) pkg_install python3-pip ;;
      apk) pkg_install py3-virtualenv py3-pip ;;
      *) die "$(t 'brak modulu venv/ensurepip — zainstaluj pakiet python3-venv' 'venv/ensurepip module missing — install the python3-venv package')" ;;
    esac
  fi
  log "$(t 'Tworze srodowisko Pythona w' 'Creating the Python environment in') $DIR/.venv"
  python3 -m venv .venv
  .venv/bin/pip install -q --upgrade pip
  .venv/bin/pip install -q -r backend/requirements.txt
  if [ -f clients/telegram/.env ]; then .venv/bin/pip install -q -r clients/telegram/requirements.txt; fi

  # W trybie native backend slucha tylko na localhost (dostep: tunel SSH), a sciezki
  # kontenerowe (/app/...) z .env.example zamieniamy na katalog instalacji.
  env_set() {  # env_set KLUCZ WARTOSC — ustawia, gdy brak albo gdy wskazuje na /app/
    if grep -qE "^$1=(/app/.*)?$" backend/.env; then
      sed -i "s#^$1=.*#$1=$2#" backend/.env
    elif ! grep -q "^$1=" backend/.env; then
      echo "$1=$2" >> backend/.env
    fi
  }
  env_set TCP_HOST 127.0.0.1
  env_set PIPE_RUNTIME native
  env_set DATA_DIR "$DIR/backend/data"
  env_set AUDIT_LOG_PATH "$DIR/backend/data/audit.log"

  for unit in pipe pipe-telegram; do
    if [ "$unit" = pipe-telegram ] && [ ! -f clients/telegram/.env ]; then continue; fi
    sed "s#@PIPE_DIR@#$DIR#g" "deploy/systemd/$unit.service" > "/etc/systemd/system/$unit.service"
  done
  systemctl daemon-reload
  systemctl enable --now pipe
  if [ -f clients/telegram/.env ]; then systemctl enable --now pipe-telegram; fi
fi

# ─── Podsumowanie ───────────────────────────────────────────────────────────
sleep 3
if (exec 3<>/dev/tcp/127.0.0.1/7379) 2>/dev/null; then
  log "$(t 'Backend odpowiada na' 'The backend responds on') 127.0.0.1:7379"
else
  log "$(t 'Backend jeszcze nie odpowiada — logi:' 'The backend does not respond yet — logs:') $( [ "$MODE" = docker ] && echo 'cd backend && docker compose logs -f vps-agent' || echo 'journalctl -u pipe -f')"
fi

IP="$(hostname -I 2>/dev/null | awk '{print $1}')"
case "${PIPE_LANG:-en}" in
  pl*|PL*) cat <<EOF

Gotowe. Na swoim komputerze:
  bash install.sh            # Linux/macOS (albo .\\install.ps1 na Windows)
  pipe --lang pl --host root@${IP:-TWOJ_SERWER} --token <token>

Token (AGENT_TOKEN) odczytasz na tym serwerze, nie jest tu wypisany:
  grep AGENT_TOKEN ${DIR}/backend/.env

Telegram: uzupelnij clients/telegram/.env (TELEGRAM_BOT_TOKEN, TELEGRAM_ALLOWED_USER_IDS)
i uruchom skrypt ponownie.
EOF
  ;;
  *) cat <<EOF

Done. On your computer:
  bash install.sh            # Linux/macOS (or .\\install.ps1 on Windows)
  pipe --host root@${IP:-YOUR_SERVER} --token <token>

The token (AGENT_TOKEN) is not printed here, read it on this server:
  grep AGENT_TOKEN ${DIR}/backend/.env

Telegram: fill in clients/telegram/.env (TELEGRAM_BOT_TOKEN, TELEGRAM_ALLOWED_USER_IDS)
and run the script again.
EOF
  ;;
esac
