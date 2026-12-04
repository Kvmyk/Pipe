"""
Uruchomienie uslug compose Pipe z weryfikacja podpisu obrazow wydania (stdlib, bez importow `backend`).

Uzywany przez scripts/install-server.sh (na hoscie) i kontener pomocniczy aktualizacji (core/selfupdate.py,
kopia z dzialajacego obrazu, nie ze swiezo pobranego kodu):

    python3 release_images.py install|update <komenda compose...> -- [usluga...]

Oficjalny obraz ghcr.io/kvmyk/pipe[-telegram] jest pobierany po tagu, sprawdzany cosign (tozsamosc workflow
release.yml na tagu wydania + wystawca OIDC GitHuba) i uruchamiany po zweryfikowanym digescie. Blad podpisu
przerywa wszystko. Obraz, ktorego nie da sie pobrac, oraz usluga z wlasnym obrazem (fork) sa jak dotad
budowane z lokalnych zrodel.

Zmienne: PIPE_SKIP_IMAGE_VERIFY=1 (bez weryfikacji), PIPE_RELEASE_DIGEST / PIPE_TELEGRAM_RELEASE_DIGEST
(digest sprawdzony niezaleznie, gdy nie ma cosign). Bez cosign i bez digestu pobierana jest przypieta wersja
cosign i sprawdzana suma SHA-256.
"""

from __future__ import annotations

import hashlib
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import tempfile
import urllib.request

OFFICIAL = {"ghcr.io/kvmyk/pipe": "PIPE_RELEASE_DIGEST",
            "ghcr.io/kvmyk/pipe-telegram": "PIPE_TELEGRAM_RELEASE_DIGEST"}

# Wielkosc liter jak w certyfikacie: repozytorium nazywa sie "Kvmyk/Pipe" (obrazy w GHCR sa malymi literami).
IDENTITY = "https://github.com/Kvmyk/Pipe/.github/workflows/release.yml@refs/tags/v{version}"
ISSUER = "https://token.actions.githubusercontent.com"

# Te same wartosci co w backend/Dockerfile i .github/workflows/release.yml (pilnuje tego test).
COSIGN_VERSION = "v2.6.6"
COSIGN_SHA256 = {"amd64": "5fa3aa8eb78b8bdb29f129ee080a7581b411fa2240e270174f8b0ce18ef78905",
                 "arm64": "542d347f063b024a68bdf6f84927f5093b9684c843021a04b0ecdf2fef9e39d7"}
COSIGN_URL = "https://github.com/sigstore/cosign/releases/download/{version}/cosign-linux-{arch}"
ARCHES = {"x86_64": "amd64", "amd64": "amd64", "aarch64": "arm64", "arm64": "arm64"}


def tr(pl: str, en: str) -> str:
    return pl if os.environ.get("PIPE_LANG", "").lower().startswith("pl") else en


class PullFailed(Exception):
    """Obrazu nie ma w rejestrze albo rejestr jest nieosiagalny — zostaje budowa lokalna."""


def _opt_out(repo: str) -> str:
    return tr(f"Wyjscia: --build (budowa ze zrodel), {OFFICIAL[repo]}=sha256:... (digest sprawdzony niezaleznie) "
              "albo PIPE_SKIP_IMAGE_VERIFY=1 (bez weryfikacji).",
              f"Options: --build (build from sources), {OFFICIAL[repo]}=sha256:... (a digest you verified yourself) "
              "or PIPE_SKIP_IMAGE_VERIFY=1 (no verification).")


def download_cosign(directory: str) -> str:
    """Przypieta wersja cosign do `directory`; plik o innej sumie nigdy nie jest uruchamiany."""
    arch = ARCHES.get(platform.machine().lower())
    if not arch:
        raise ValueError(tr("Brak przypietego cosign dla architektury ", "No pinned cosign for architecture ")
                         + platform.machine())
    url = COSIGN_URL.format(version=COSIGN_VERSION, arch=arch)
    print(tr("Nie ma cosign — pobieram wersje", "cosign not found — downloading version"), COSIGN_VERSION, flush=True)
    path = os.path.join(directory, "cosign")
    digest = hashlib.sha256()
    with urllib.request.urlopen(url, timeout=60) as response, open(path, "wb") as target:
        while chunk := response.read(1 << 20):
            digest.update(chunk)
            target.write(chunk)
    if digest.hexdigest() != COSIGN_SHA256[arch]:
        os.remove(path)
        raise ValueError(tr("Suma SHA-256 pobranego cosign sie nie zgadza — przerywam",
                            "SHA-256 of the downloaded cosign does not match — aborting"))
    os.chmod(path, 0o700)
    return path


def _cosign_verify(cosign: str, ref: str, version: str) -> None:
    try:
        subprocess.run([cosign, "verify", "--certificate-identity", IDENTITY.format(version=version),
                        "--certificate-oidc-issuer", ISSUER, ref], check=True, stdout=subprocess.DEVNULL)
    except subprocess.CalledProcessError:
        raise ValueError(tr(f"Weryfikacja podpisu {ref} nie powiodla sie — niczego nie uruchamiam.",
                            f"Signature verification of {ref} failed — nothing is started.")) from None


def verify(repo: str, digest: str, version: str) -> None:
    ref = f"{repo}@{digest}"
    if os.environ.get("PIPE_SKIP_IMAGE_VERIFY") == "1":
        print(tr("UWAGA: pominieto weryfikacje podpisu (PIPE_SKIP_IMAGE_VERIFY=1)",
                 "WARNING: signature verification skipped (PIPE_SKIP_IMAGE_VERIFY=1)"), file=sys.stderr, flush=True)
        return
    print(tr("Sprawdzam podpis", "Verifying signature of"), ref, flush=True)
    installed = shutil.which("cosign")
    if installed:
        _cosign_verify(installed, ref, version)
        return
    pinned = os.environ.get(OFFICIAL[repo], "").strip()
    if pinned:
        if pinned != digest:
            raise ValueError(tr(f"Digest {digest} rozni sie od {OFFICIAL[repo]} — niczego nie uruchamiam.",
                                f"Digest {digest} differs from {OFFICIAL[repo]} — nothing is started."))
        return
    with tempfile.TemporaryDirectory(prefix="pipe-cosign-") as directory:
        try:
            cosign = download_cosign(directory)
        except (OSError, ValueError) as error:
            raise ValueError(f"{error}\n{_opt_out(repo)}") from None
        _cosign_verify(cosign, ref, version)


def verified_image(repo: str, version: str) -> str:
    """`repo@sha256:...` pobranego i sprawdzonego obrazu."""
    print(tr("Pobieram obraz", "Pulling image"), f"{repo}:{version}", flush=True)
    try:
        # Digest podaje samo pobranie — pozniejsza podmiana tagu niczego juz nie zmieni.
        output = subprocess.check_output(["docker", "pull", f"{repo}:{version}"], text=True)
    except subprocess.CalledProcessError as error:
        raise PullFailed(str(error)) from None
    digests = re.findall(r"^Digest: (sha256:[0-9a-f]{64})\s*$", output, re.MULTILINE)
    if len(digests) != 1:
        raise ValueError(tr("Brak jednoznacznego digestu obrazu", "Missing unambiguous image digest"))
    verify(repo, digests[0], version)
    return f"{repo}@{digests[0]}"


def start(compose: list[str], requested: list[str], remove_orphans: bool) -> None:
    config = json.loads(subprocess.check_output([*compose, "config", "--format", "json"], text=True))["services"]
    selected: set[str] = set()
    pending = list(requested or config)
    while pending:
        name = pending.pop()
        if name not in selected:
            selected.add(name)
            pending.extend(config[name].get("depends_on", {}))

    overrides: dict[str, dict] = {}
    build: list[str] = []
    for name in sorted(selected):
        service = config[name]
        image = service.get("image", "")
        repo = re.split(r"[:@]", image, maxsplit=1)[0]
        if not image:
            build.append(name)
            continue
        try:
            if repo in OFFICIAL:
                version = os.environ.get("PIPE_VERSION", "")
                if image != f"{repo}:{version}" or not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", version):
                    raise ValueError(tr("Nieoczekiwany obraz wydania: ", "Unexpected release reference: ") + image)
                overrides[name] = {"image": verified_image(repo, version)}
            else:
                try:
                    subprocess.run([*compose, "pull", name], check=True)
                except subprocess.CalledProcessError as error:
                    raise PullFailed(str(error)) from None
        except PullFailed:
            if not service.get("build"):
                raise ValueError(tr("Nie udalo sie pobrac obrazu: ", "Could not pull the image: ") + image) from None
            print(tr(f"Nie udalo sie pobrac {image} — buduje lokalnie ze zrodel",
                     f"Could not pull {image} — building locally from sources"), flush=True)
            build.append(name)

    if build:
        subprocess.run([*compose, "build", *build], check=True)
    overlay = None
    if overrides:
        compose = [*compose, "-f", "-"]
        overlay = json.dumps({"services": overrides})
    orphans = ["--remove-orphans"] if remove_orphans else []
    subprocess.run([*compose, "up", "-d", "--no-build", *orphans, *requested], input=overlay, text=True, check=True)


def main(argv: list[str]) -> None:
    separator = argv.index("--")
    try:
        start(argv[1:separator], argv[separator + 1:], argv[0] == "install")
    except (ValueError, KeyError, OSError, subprocess.CalledProcessError) as error:
        sys.exit(str(error))


if __name__ == "__main__":
    main(sys.argv[1:])
