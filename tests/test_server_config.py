import json
import os
from pathlib import Path
import subprocess
import sys

import pytest

from mathbank.server_config import configured_host, probe_host, server_port


@pytest.mark.parametrize("host", ["0.0.0.0", "127.0.0.1", "192.168.1.10", "::", "localhost"])
def test_bind_address_env_and_dotenv_precedence(tmp_path, monkeypatch, host):
    env = tmp_path / ".env"
    env.write_text('MATHBANK_HOST="' + host + '"\nMATHBANK_PORT=9123\n')
    monkeypatch.delenv("MATHBANK_HOST", raising=False)
    monkeypatch.delenv("MATHBANK_PORT", raising=False)
    assert configured_host(env_file=env) == host
    assert server_port(env_file=env) == 9123
    monkeypatch.setenv("MATHBANK_HOST", "127.0.0.1")
    assert configured_host(env_file=env) == "127.0.0.1"


@pytest.mark.parametrize("host", ["", "http://0.0.0.0", "0.0.0.0 --reload", "bad\nvalue"])
def test_invalid_bind_address_is_rejected(tmp_path, monkeypatch, host):
    monkeypatch.setenv("MATHBANK_HOST", host)
    with pytest.raises(ValueError, match="MATHBANK_HOST"):
        configured_host(env_file=tmp_path / ".env")


def test_wildcards_have_usable_local_probe_addresses():
    assert probe_host("0.0.0.0") == "127.0.0.1"
    assert probe_host("::") == "::1"


def test_data_paths_are_persistent_and_resources_stay_in_source(tmp_path):
    root = Path(__file__).resolve().parents[1]
    env = dict(os.environ, PYTHONPATH=str(root), MATHBANK_DATA_DIR=str(tmp_path / "data"))
    result = subprocess.run([sys.executable, "-c", "from mathbank import paths as p; import json; print(json.dumps([str(x) for x in (p.DATABASE_FILE,p.UPLOADS_DIR,p.ENV_FILE,p.SYSTEM_GENERATED_DIR,p.STATIC_DIR,p.TEMPLATES_DIR)]))"],
                            cwd=tmp_path, env=env, capture_output=True, text=True, check=True)
    paths = [Path(x) for x in json.loads(result.stdout)]
    assert all(path.is_relative_to(tmp_path / "data") for path in paths[:4])
    assert paths[4:] == [root / "static", root / "templates"]
