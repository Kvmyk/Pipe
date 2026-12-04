# Baza przypieta po digescie indeksu wieloarchitekturowego; przy aktualizacji zmien w obu Dockerfile.
FROM python:3.11-slim@sha256:7032841967d07aa3353905945dc186901c89b6b319c61425f4439f677a4a8a34

# /app jest rootem — backend jest paczką wewnątrz /app/backend/
# Dzięki temu "from backend.config import settings" działa poprawnie
WORKDIR /app

# Obraz wieloarchitekturowy: docker buildx build --platform linux/amd64,linux/arm64 ...
# (VPS-y ARM: Hetzner CAX, Oracle Ampere, AWS Graviton, Raspberry Pi)
ARG TARGETARCH
# Pobierane programy maja przypieta wersje i sume SHA-256 per architektura (amd64, arm64). Zmiana wersji =
# nowe sumy; build z inna zawartoscia pliku konczy sie bledem.
ARG DOCKER_VERSION=27.5.1
ARG DOCKER_SHA256_AMD64=4f798b3ee1e0140eab5bf30b0edc4e84f4cdb53255a429dc3bbae9524845d640
ARG DOCKER_SHA256_ARM64=e6b53725a73763ab3f988c73f8772eaed429754c1a579db5ff11f21990fd1817
# Samodzielny docker-compose wylacznie do aktualizacji samego Pipe (core/selfupdate.py) — celowo poza
# katalogiem wtyczek CLI, zeby `docker compose` nie dzialal z wnetrza kontenera na projektach z /hostfs
ARG COMPOSE_VERSION=v2.32.4
ARG COMPOSE_SHA256_AMD64=ed1917fb54db184192ea9d0717bcd59e3662ea79db48bff36d3475516c480a6b
ARG COMPOSE_SHA256_ARM64=0c4591cf3b1ed039adcd803dbbeddf757375fc08c11245b0154135f838495a2f
# cosign: aktualizacja Pipe sprawdza nim podpis obrazu wydania (backend/release_images.py — te same wartosci)
ARG COSIGN_VERSION=v2.6.6
ARG COSIGN_SHA256_AMD64=5fa3aa8eb78b8bdb29f129ee080a7581b411fa2240e270174f8b0ce18ef78905
ARG COSIGN_SHA256_ARM64=542d347f063b024a68bdf6f84927f5093b9684c843021a04b0ecdf2fef9e39d7
# kubectl dla trybu kubernetes i celow-klastrow
ARG INSTALL_KUBECTL=1
ARG KUBECTL_VERSION=v1.37.3
ARG KUBECTL_SHA256_AMD64=9a1b55af2795b25dd288dbef62387db9b5530087ab918d28c6ad067f2e3cb07c
ARG KUBECTL_SHA256_ARM64=da160b41491cc5c5e575d78bb665810fb900f70fad666d834094b24ec56d304f

# Narzędzia systemowe + statyczny klient Dockera (bez demona) + cosign + opcjonalnie kubectl
RUN set -eu \
    && apt-get update && apt-get install -y --no-install-recommends \
    procps \
    net-tools \
    curl \
    ca-certificates \
    git \
    openssh-client \
    dnsutils \
    iputils-ping \
    && ARCH="${TARGETARCH:-$(dpkg --print-architecture)}" \
    && case "$ARCH" in \
         amd64) DARCH=x86_64; DOCKER_SHA="$DOCKER_SHA256_AMD64"; COMPOSE_SHA="$COMPOSE_SHA256_AMD64"; \
                COSIGN_SHA="$COSIGN_SHA256_AMD64"; KUBECTL_SHA="$KUBECTL_SHA256_AMD64" ;; \
         arm64) DARCH=aarch64; DOCKER_SHA="$DOCKER_SHA256_ARM64"; COMPOSE_SHA="$COMPOSE_SHA256_ARM64"; \
                COSIGN_SHA="$COSIGN_SHA256_ARM64"; KUBECTL_SHA="$KUBECTL_SHA256_ARM64" ;; \
         *) echo "unsupported architecture: $ARCH" >&2; exit 1 ;; \
       esac \
    && fetch() { curl -fsSL "$1" -o "$2" && echo "$3  $2" | sha256sum -c -; } \
    && fetch "https://download.docker.com/linux/static/stable/${DARCH}/docker-${DOCKER_VERSION}.tgz" docker.tgz "$DOCKER_SHA" \
    && tar xzf docker.tgz docker/docker \
    && mv docker/docker /usr/local/bin/docker \
    && rm -rf docker docker.tgz \
    && mkdir -p /usr/local/libexec/pipe \
    && fetch "https://github.com/docker/compose/releases/download/${COMPOSE_VERSION}/docker-compose-linux-${DARCH}" \
         /usr/local/libexec/pipe/docker-compose "$COMPOSE_SHA" \
    && chmod +x /usr/local/libexec/pipe/docker-compose \
    && fetch "https://github.com/sigstore/cosign/releases/download/${COSIGN_VERSION}/cosign-linux-${ARCH}" \
         /usr/local/bin/cosign "$COSIGN_SHA" \
    && chmod +x /usr/local/bin/cosign \
    && if [ "$INSTALL_KUBECTL" = "1" ]; then \
         fetch "https://dl.k8s.io/release/${KUBECTL_VERSION}/bin/linux/${ARCH}/kubectl" /usr/local/bin/kubectl "$KUBECTL_SHA" \
         && chmod +x /usr/local/bin/kubectl; \
       fi \
    && rm -rf /var/lib/apt/lists/*

# "free" w kontenerze pokazuje RAM hosta — czyta /proc hosta (HOST_PROC, domyślnie /hostproc)
RUN printf '%s\n' \
    '#!/bin/sh' \
    'MEM_FILE="${HOST_PROC:-/hostproc}/meminfo"' \
    '[ -f "$MEM_FILE" ] || MEM_FILE=/proc/meminfo' \
    'awk '"'"'/^MemTotal:/{t=$2} /^MemAvailable:/{a=$2} /^SwapTotal:/{st=$2} /^SwapFree:/{sf=$2} END {' \
    '  printf "               total        used        free      shared  buff/cache   available\n";' \
    '  printf "Mem:     %10dM %10dM %10dM %10dM %10dM %10dM\n", t/1024, (t-a)/1024, a/1024, 0, 0, a/1024;' \
    '  printf "Swap:    %10dM %10dM %10dM\n", st/1024, (st-sf)/1024, sf/1024 }'"'"' "$MEM_FILE"' \
    > /usr/local/bin/free && chmod +x /usr/local/bin/free

# Skopiuj i zainstaluj zależności Pythona
COPY backend/requirements-lock.txt .
RUN pip install --no-cache-dir --require-hashes --only-binary=:all: -r requirements-lock.txt

# Skopiuj kod backendu do /app/backend/ (żeby paczka "backend" była widoczna) i strone pipe web — `/web wlacz`
# uruchamia jej most w procesie Pipe (backend/core/webpublic.py). Kontekst budowania to korzen repozytorium,
# co trafia do obrazu, wybiera backend/Dockerfile.dockerignore.
COPY backend/ ./backend/
COPY clients/webui/ ./clients/webui/

# Działa jako root w kontenerze: potrzebny dostęp do /var/run/docker.sock i /hostfs/root.
ENV PYTHONUNBUFFERED=1
EXPOSE 7379
HEALTHCHECK --interval=60s --timeout=5s --start-period=20s \
    CMD python -c "import socket; socket.create_connection(('127.0.0.1', 7379), 3).close()" || exit 1
CMD ["python", "-m", "backend.server"]
