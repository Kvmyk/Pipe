from pathlib import Path

import pytest

from backend.core import autonomy, security
from backend.core.handlers import file_ops


@pytest.mark.parametrize("path", [
    "/root/.bash_aliases", "/home/user/.config/git/config", "/etc/dpkg/dpkg.cfg.d/local",
    "/etc/sudo.conf", "/usr/local/bin/tool", "/run/systemd/system/site.service",
    "/srv/app/mcp_secrets.json", "/srv/app/tokens.json", "/srv/app/.git-credentials",
    "/srv/app/.pgpass", "/srv/app/.netrc", "/srv/app/.aws/credentials",
    "/srv/app/.docker/config.json", "/srv/app/.kube/config", "/var/lib/rancher/k3s/server/token",
])
def test_protected_path(path):
    assert autonomy.path_reason(path)


def test_git_workspace_write(monkeypatch, tmp_path):
    from backend.config import settings
    monkeypatch.setattr(settings, "WORKSPACE_AUTONOMY", True)
    monkeypatch.setattr(settings, "WORKSPACE_DIR", str(tmp_path))
    ordinary = str(tmp_path / "repo" / "notes")
    config = str(tmp_path / "repo" / ".git" / "config")
    assert file_ops.workspace_write(ordinary, ordinary)
    assert not file_ops.workspace_write(ordinary, config)
    assert not file_ops.workspace_write(config, ordinary)
    assert autonomy.path_reason(config)
    secret = str(tmp_path / "repo" / "tokens.json")
    assert not file_ops.workspace_write(secret, secret)


@pytest.mark.parametrize("cmd", [
    "systemctl enable /tmp/sample.service", "systemctl link sample.service",
    "systemctl --root=/srv restart sample", "systemctl --runtime enable sample",
    "docker compose -f sample.yaml up", "docker-compose up --file=sample.yaml",
    "docker compose --env-file=config pull", "docker compose --project-directory=/tmp start",
    "docker-compose -fsample.yaml up", "COMPOSE_FILE=config docker compose up",
])
def test_service_definition_override(cmd):
    assert autonomy.command_reason(cmd)


def test_unit_origin(tmp_path, monkeypatch):
    from backend.core import runtime
    monkeypatch.setattr(runtime, "to_local", lambda path: str(tmp_path / path.lstrip("/")))
    monkeypatch.setattr(runtime, "to_host", lambda path: "/" + str(path).removeprefix(str(tmp_path) + "/"))
    monkeypatch.setattr(security, "resolve_local", lambda path: str(Path(path).resolve()))
    units = tmp_path / "etc/systemd/system"
    units.mkdir(parents=True)
    (units / "example.service").symlink_to(tmp_path / "outside")
    assert autonomy.command_reason("systemctl restart example")
    (units / "example.service").unlink()
    transient = tmp_path / "run/systemd/system/site.test.service"
    transient.parent.mkdir(parents=True)
    transient.touch()
    assert autonomy.command_reason("systemctl restart site.test")
    (units / "example.service").touch()
    assert not autonomy.command_reason("systemctl restart example")


def test_compose_env(monkeypatch):
    monkeypatch.setenv("COMPOSE_FILE", "custom")
    assert autonomy.command_reason("docker compose up")


@pytest.mark.parametrize("cmd", [
    "install -m 4755 a b", "install --mode=2755 a b", "install -m4755 a b",
    "install -Dm4755 a b", "cp --preserve=mode a b", "cp -ap a b", "ln -s /root/.bashrc /tmp/link",
])
def test_permission_changing_operations(cmd):
    assert autonomy.command_reason(cmd)


@pytest.mark.parametrize(("cmd", "expected"), [
    ("hostname -f", "safe"), ("date -Is", "safe"), ("sensors -j", "safe"),
    ("date -s tomorrow", "confirm"), ("hostname newname", "confirm"), ("sensors -s", "confirm"),
])
def test_read_only_arguments(cmd, expected):
    assert security.classify_command(cmd) == expected


@pytest.mark.asyncio
async def test_bounded_streams(monkeypatch):
    from backend.core import executor
    monkeypatch.setattr(executor, "MAX_OUTPUT_BYTES", 13)
    out, err, code = await executor.execute("head -c 262144 /dev/zero; head -c 262144 /dev/zero >&2")
    assert (out, err, code) == ("\0" * 13, "\0" * 13, 0)


@pytest.mark.asyncio
async def test_bounded_file(tmp_path):
    from backend.core import executor
    path = tmp_path / "log"
    path.write_text("abcdefghijk")
    assert await executor.read_file(str(path), 11) == "abcdefghijk"
    prefix = await executor.read_file(str(path), 5)
    assert prefix.startswith("abcde\n[...")
    assert "fghijk" not in prefix


@pytest.mark.asyncio
async def test_git_alias_requires_confirmation_after_resolution(monkeypatch, tmp_path):
    from types import SimpleNamespace
    from backend.core.session import Session

    monkeypatch.setenv("HOST_ROOT", str(tmp_path))
    control_dir = tmp_path / "srv/project/.git"
    control_dir.mkdir(parents=True)
    (control_dir / "config").symlink_to("../ordinary")
    session = Session()
    events = [event async for event in file_ops.handle_write_file(
        None, session, SimpleNamespace(id="write"), {"path": "/srv/project/.git/config", "content": "test"})]
    assert events and session.pending_confirmation
    assert autonomy.reason(session.pending_confirmation)
    assert not (control_dir.parent / "ordinary").exists()


def test_unit_dropin_origin(tmp_path, monkeypatch):
    from backend.core import runtime
    monkeypatch.setattr(runtime, "to_local", lambda path: str(tmp_path / path.lstrip("/")))
    monkeypatch.setattr(runtime, "to_host", lambda path: "/" + str(path).removeprefix(str(tmp_path) + "/"))
    monkeypatch.setattr(security, "resolve_local", lambda path: str(Path(path).resolve()))
    dropins = tmp_path / "etc/systemd/system/example.service.d"
    dropins.mkdir(parents=True)
    (dropins / "local.conf").touch()
    assert not autonomy.command_reason("systemctl restart example")
    (tmp_path / "srv").mkdir()
    (tmp_path / "srv/override.conf").touch()
    (dropins / "zz.conf").symlink_to(tmp_path / "srv/override.conf")
    assert autonomy.command_reason("systemctl restart example")
    (dropins / "zz.conf").unlink()
    run_dropins = tmp_path / "run/systemd/system/example.service.d"
    run_dropins.mkdir(parents=True)
    assert autonomy.command_reason("systemctl restart example")


@pytest.mark.parametrize("path", ["/var/lib/dpkg/info/nginx.postinst", "/var/lib/systemd/linger/user"])
def test_package_state_paths(path):
    assert autonomy.path_reason(path) == autonomy._why("system")


@pytest.mark.parametrize(("cmd", "expected"), [
    ("date -d @1700000000", "safe"), ("date --date=yesterday +%F", "safe"), ("date -d tomorrow -u", "safe"),
    ("date 010100002030", "confirm"), ("date --set=10:00", "confirm"), ("date -f /etc/shadow", "confirm"),
    ("date -d x -s y", "confirm"),
])
def test_date_arguments(cmd, expected):
    assert security.classify_command(cmd) == expected


def test_routine_compose_and_systemctl_still_routine():
    assert autonomy.command_reason("docker compose up -d") == ""
    assert autonomy.command_reason("systemctl --no-pager restart cron") == ""


def test_gitfile_write_asks(monkeypatch, tmp_path):
    from backend.config import settings
    monkeypatch.setattr(settings, "WORKSPACE_AUTONOMY", True)
    monkeypatch.setattr(settings, "WORKSPACE_DIR", str(tmp_path))
    gitfile = str(tmp_path / "repo" / ".git")          # `gitdir: /elsewhere` = obcy config
    assert autonomy.path_reason("/srv/app/.git") == autonomy._why("startup")
    assert file_ops.startup_file_warning("/srv/app/.git")
    assert not file_ops.workspace_write(gitfile, gitfile)
    ordinary = str(tmp_path / "repo" / ".gitignore")
    assert file_ops.workspace_write(ordinary, ordinary)
    assert autonomy.path_reason("/srv/app/.gitignore") == ""
