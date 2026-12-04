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
