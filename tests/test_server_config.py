"""Checks opt-in listening and shared launcher settings without user data."""

import errno

import pytest

from mathbank.server_config import configured_host, probe_host, server_port
from scripts import local_launcher


@pytest.fixture(autouse=True)
def clean_launch_environment(monkeypatch):
    monkeypatch.delenv("MATHBANK_HOST", raising=False)
    monkeypatch.delenv("MATHBANK_PORT", raising=False)


def test_local_only_defaults_when_settings_do_not_exist(tmp_path):
    settings = tmp_path / ".env"
    assert configured_host(env_file=settings) == "127.0.0.1"
    assert server_port(env_file=settings) == 8000


def test_explicit_file_settings_and_process_overrides(tmp_path, monkeypatch):
    settings = tmp_path / ".env"
    settings.write_text('export MATHBANK_HOST="192.168.2.3" # local\nMATHBANK_PORT=8012\n',
                        encoding="utf-8-sig")
    assert configured_host(env_file=settings) == "192.168.2.3"
    assert local_launcher.configured_port(tmp_path) == (8012, True)
    monkeypatch.setenv("MATHBANK_HOST", "0.0.0.0")
    monkeypatch.setenv("MATHBANK_PORT", "8015")
    assert configured_host(env_file=settings) == "0.0.0.0"
    assert local_launcher.configured_port(tmp_path) == (8015, True)


@pytest.mark.parametrize("value", ['"0.0.0.0', '"0.0.0.0 # not an address"', "https://example.com", ""])
def test_malformed_host_cannot_start_lan(tmp_path, value, monkeypatch):
    (tmp_path / ".env").write_text(f"MATHBANK_HOST={value}\n")
    monkeypatch.setattr(local_launcher, "ACTIVE_ROOT", tmp_path)
    with pytest.raises(local_launcher.LauncherError, match="MATHBANK_HOST"):
        local_launcher.run_launcher(tmp_path)


@pytest.mark.parametrize(
    "host,probe,url",
    [("127.0.0.1", "127.0.0.1", "http://127.0.0.1:8003"),
     ("0.0.0.0", "127.0.0.1", "http://127.0.0.1:8003"),
     ("::", "::1", "http://[::1]:8003"),
     ("192.168.1.4", "192.168.1.4", "http://192.168.1.4:8003")],
)
def test_probe_and_browser_use_reachable_addresses(host, probe, url, monkeypatch):
    monkeypatch.setattr(local_launcher, "HOST", host)
    monkeypatch.setattr(local_launcher, "PORT", local_launcher.PORT)
    monkeypatch.setattr(local_launcher, "BASE_URL", local_launcher.BASE_URL)
    local_launcher._set_port(8003)
    assert probe_host(host) == probe
    assert local_launcher.BASE_URL == url


def test_address_unavailable_is_reported_separately_from_port_conflict(monkeypatch):
    def unavailable(*_args):
        raise OSError(errno.EADDRNOTAVAIL, "unassigned address")

    monkeypatch.setattr(local_launcher.socket, "socket", unavailable)
    with pytest.raises(local_launcher.LauncherError, match="MATHBANK_HOST"):
        local_launcher.port_in_use()
