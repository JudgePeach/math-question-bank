"""Foreground single-worker server using the configured host and port."""

from mathbank.server_config import configured_host, server_port


def main():
    import uvicorn

    try:
        host, port = configured_host(), server_port()
    except ValueError as exc:
        raise SystemExit(str(exc)) from exc
    uvicorn.run("main:app", host=host, port=port, workers=1)


if __name__ == "__main__":
    main()
