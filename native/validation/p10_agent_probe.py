"""Development-only frozen Agent reference runner; compiled test passes only fixture paths."""
import ipaddress
import json
from pathlib import Path
import socket
import sys

from fastapi import FastAPI
from fastapi.testclient import TestClient


def loopback_only(connect):
    def checked(sock, address):
        # Windows asyncio emulates socketpair with a numeric loopback socket.
        if not isinstance(address, tuple) or not ipaddress.ip_address(address[0]).is_loopback:
            raise AssertionError("Agent fixture cannot dial out")
        return connect(sock, address)
    return checked


def main():
    socket.socket.connect = loopback_only(socket.socket.connect)
    socket.socket.connect_ex = loopback_only(socket.socket.connect_ex)
    frozen, lab, active = sys.argv[1:]
    frozen = Path(frozen).resolve()
    lab = Path(lab).resolve()
    if (frozen.name != "source" or not frozen.parent.name.startswith("p0-")
            or json.loads((frozen.parent / "source.json").read_text(encoding="utf-8"))["revision"]
            != "7522ac3aa20f3cfe58eec81697a5934f3568fe8a"):
        raise ValueError("Expected frozen P0 Python source")
    if lab.name != "p5-p10-agent-fixture" or not (lab / ".mathbank-lab").is_file():
        raise ValueError("Expected synthetic Agent fixture")
    sys.path.insert(0, str(frozen))
    from mathbank.agent_api import create_agent_router

    app = FastAPI()
    app.include_router(create_agent_router(
        database_path=lambda: lab / "math_question_bank.db",
        uploads_dir=lambda: lab / "static/uploads",
        metadata_path=lambda: lab / "data_backup/custom_metadata.json",
        active_version_code=lambda: active,
    ))
    with TestClient(app) as client:
        result = []
        for url in json.load(sys.stdin):
            response = client.get(url)
            result.append([response.status_code, response.json()])
    print(json.dumps(result, ensure_ascii=True))


if __name__ == "__main__":
    main()
