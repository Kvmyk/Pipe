import hashlib
import io
import json
from pathlib import Path
import re
import subprocess

import pytest

from backend import release_images as images


ROOT = Path(__file__).resolve().parents[2]
DIGEST = "sha256:" + "1" * 64
REPO = "ghcr.io/kvmyk/pipe"


@pytest.fixture
def deployment(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("PIPE_VERSION", "1.2.3")
    for key in ("PIPE_SKIP_IMAGE_VERIFY", *images.OFFICIAL.values()):
        monkeypatch.delenv(key, raising=False)
    config = {"services": {"agent": {"image": REPO + ":1.2.3", "build": {"context": ".."}},
                           "other": {"image": "example/fork:1"}}}
    calls = []

    def output(args, **kw):
        calls.append(args)
        return "Digest: " + DIGEST + "\n" if args[:2] == ["docker", "pull"] else json.dumps(config)

    monkeypatch.setattr(images.subprocess, "check_output", output)
    def run(args, **kw):
        if kw.get("input"):
            calls.append(json.loads(kw["input"]))
        calls.append(args)

    monkeypatch.setattr(images.subprocess, "run", run)
    monkeypatch.setattr(images.shutil, "which", lambda name: "/bin/cosign")
    return calls


def test_verified_digest_reaches_compose(deployment):
    images.start(["compose", "-f", "base.yml"], ["agent"], True)
    verify = next(call for call in deployment if call[0] == "/bin/cosign")
    assert verify == ["/bin/cosign", "verify", "--certificate-identity",
                      "https://github.com/Kvmyk/Pipe/.github/workflows/release.yml@refs/tags/v1.2.3",
                      "--certificate-oidc-issuer", "https://token.actions.githubusercontent.com", REPO + "@" + DIGEST]
    assert deployment[-1][3:5] == ["-f", "-"]
    assert deployment[-2] == {"services": {"agent": {"image": REPO + "@" + DIGEST}}}
    assert deployment[-1][-5:] == ["up", "-d", "--no-build", "--remove-orphans", "agent"]


def test_invalid_signature_stops_before_up(deployment, monkeypatch):
    def reject(args, **kwargs):
        assert args[0] == "/bin/cosign"          # nic poza weryfikacja: bez budowy i bez `up`
        raise subprocess.CalledProcessError(1, args)

    monkeypatch.setattr(images.subprocess, "run", reject)
    with pytest.raises(ValueError, match="failed|nie powiodla"):
        images.start(["compose"], ["agent"], False)


def test_digest_fallback_requires_matching_trusted_pin(deployment, monkeypatch):
    monkeypatch.setattr(images.shutil, "which", lambda name: None)
    monkeypatch.setenv("PIPE_RELEASE_DIGEST", "sha256:" + "2" * 64)
    with pytest.raises(ValueError, match="PIPE_RELEASE_DIGEST"):
        images.start(["compose"], ["agent"], False)
    assert not any("up" in call for call in deployment if isinstance(call, list))
    monkeypatch.setenv("PIPE_RELEASE_DIGEST", DIGEST)
    images.start(["compose"], ["agent"], False)
    assert deployment[-1][-4:] == ["up", "-d", "--no-build", "agent"]


def test_fork_uses_its_own_image(deployment):
    images.start(["compose"], ["other"], False)
    assert deployment[-2:] == [["compose", "pull", "other"], ["compose", "up", "-d", "--no-build", "other"]]


def test_missing_cosign_is_downloaded_and_checked(deployment, monkeypatch):
    payload = b"fake cosign"
    monkeypatch.setattr(images.shutil, "which", lambda name: None)
    monkeypatch.setattr(images.platform, "machine", lambda: "x86_64")
    monkeypatch.setattr(images.urllib.request, "urlopen", lambda url, timeout: io.BytesIO(payload))
    # zla suma: nic nie jest uruchamiane
    with pytest.raises(ValueError, match="SHA-256"):
        images.start(["compose"], ["agent"], False)
    assert not any("verify" in call or "up" in call for call in deployment if isinstance(call, list))
    monkeypatch.setitem(images.COSIGN_SHA256, "amd64", hashlib.sha256(payload).hexdigest())
    images.start(["compose"], ["agent"], False)
    verify = next(call for call in deployment if "verify" in call)
    assert verify[0].endswith("cosign") and verify[-1] == REPO + "@" + DIGEST
    assert "up" in deployment[-1]


def test_skip_variable_needs_no_cosign(deployment, monkeypatch):
    monkeypatch.setattr(images.shutil, "which", lambda name: None)
    monkeypatch.setenv("PIPE_SKIP_IMAGE_VERIFY", "1")
    images.start(["compose"], ["agent"], False)
    assert deployment[-2] == {"services": {"agent": {"image": REPO + "@" + DIGEST}}}


def test_unpullable_release_is_built_from_sources(deployment, monkeypatch):
    real = images.subprocess.check_output

    def output(args, **kw):
        if args[:2] == ["docker", "pull"]:
            raise subprocess.CalledProcessError(1, args)
        return real(args, **kw)

    monkeypatch.setattr(images.subprocess, "check_output", output)
    images.start(["compose"], ["agent"], False)
    assert deployment[-2:] == [["compose", "build", "agent"], ["compose", "up", "-d", "--no-build", "agent"]]


def test_downloads_and_base_images_are_pinned():
    backend = (ROOT / "backend/Dockerfile").read_text()
    for tool in ("DOCKER", "COMPOSE", "COSIGN", "KUBECTL"):
        for arch in ("AMD64", "ARM64"):
            assert re.search(rf"(?m)^ARG {tool}_SHA256_{arch}=[0-9a-f]{{64}}$", backend)
    assert "stable.txt" not in backend and backend.count('fetch "https://') == 4
    for arch, digest in images.COSIGN_SHA256.items():
        assert f"ARG COSIGN_SHA256_{arch.upper()}={digest}" in backend
    assert f"ARG COSIGN_VERSION={images.COSIGN_VERSION}" in backend
    assert f"cosign-release: {images.COSIGN_VERSION}" in (ROOT / ".github/workflows/release.yml").read_text()
    for name in ("backend/Dockerfile", "clients/telegram/Dockerfile"):
        assert re.search(r"(?m)^FROM python:3\.11-slim@sha256:[0-9a-f]{64}$", (ROOT / name).read_text())


def test_every_workflow_action_is_pinned():
    for path in (ROOT / ".github/workflows").glob("*.yml"):
        refs = re.findall(r"uses: [^@\s]+@(\S+)", path.read_text(encoding="utf-8"))
        assert refs and all(re.fullmatch(r"[a-f0-9]{40}", ref) for ref in refs), path.name


def test_test_jobs_cannot_publish_and_release_actions_are_pinned():
    content = (ROOT / ".github/workflows/release.yml").read_text()
    assert "permissions: {}" in content
    jobs = content.split("jobs:\n")[1]
    tests, images_job = jobs.split("  images:\n")
    assert "write" not in tests
    assert "packages: write" in images_job and "id-token: write" in images_job
    assert all(re.fullmatch(r"[a-f0-9]{40}", ref) for ref in re.findall(r"uses: [^@]+@(\S+)", jobs))


@pytest.mark.parametrize("directory", ["backend", "clients/telegram"])
def test_images_install_only_hashed_runtime_wheels(directory):
    folder = ROOT / directory
    text = (folder / "Dockerfile").read_text()
    assert "--require-hashes --only-binary=:all: -r requirements-lock.txt" in text
    lock = (folder / "requirements-lock.txt").read_text()
    records = re.split(r"(?m)^(?=[\w.-]+==)", lock)[1:]
    assert records and all(re.search(r"--hash=sha256:[0-9a-f]{64}", rec) for rec in records)
    assert not re.search(r"(?m)^(pytest|hypothesis)==", lock)


def test_source_builds_remain_local_on_update():
    from backend.core import selfupdate

    install = selfupdate.Install("local", "pipe", "/opt/pipe/backend", "/opt/pipe",
                                 ["docker-compose.yml"], ["vps-agent"], build_source=True)
    command = selfupdate.script(install)
    assert "io.pipe.build-source" in command
    assert "-f - up -d --build vps-agent" in command
    assert "release_images.py" not in command


def test_update_runs_the_verifier_of_the_running_image():
    from backend.core import selfupdate

    command = selfupdate.script(selfupdate.Install("local", "pipe", "/opt/pipe/backend", "/opt/pipe", [], ["vps-agent"]))
    assert "python3 -I /app/backend/release_images.py update" in command
    assert "-f docker-compose.yml -- vps-agent" in command
