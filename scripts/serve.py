"""Foreground single-worker server for Docker and unattended deployments."""
from dotenv import load_dotenv

from mathbank.paths import ENV_FILE
from mathbank.server_config import configured_host, server_port


def main():
    load_dotenv(ENV_FILE)
    import uvicorn
    uvicorn.run("main:app", host=configured_host(), port=server_port(), workers=1)


if __name__ == "__main__":
    main()
