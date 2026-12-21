"""Run MathBank MCP via stdio, including from a client's unrelated working directory."""

import os
import sys
from pathlib import Path


def main():
    # Both the isolated interpreter (-I) and embedded Windows Python can omit
    # the source directory. Only bootstrap imports here. Data paths use mathbank.paths.
    if not __package__:
        sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    # A macOS desktop assistant does not normally inherit the terminal's TeX path.
    if sys.platform == "darwin" and Path("/Library/TeX/texbin/xelatex").is_file():
        paths = os.environ.get("PATH", os.defpath).split(os.pathsep)
        if "/Library/TeX/texbin" not in paths:
            os.environ["PATH"] = os.pathsep.join([*paths, "/Library/TeX/texbin"])
    output = sys.stdout.buffer
    sys.stdout = sys.stderr  # reserve the original binary stream for JSON-RPC only
    from mathbank.mcp_server import run_stdio
    try:
        run_stdio(sys.stdin.buffer, output)
    except (BrokenPipeError, KeyboardInterrupt):
        pass


if __name__ == "__main__":
    main()
