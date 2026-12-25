#!/usr/bin/env python3
"""Prepare the local development environment or start Django."""
import argparse
import os
from pathlib import Path
import secrets
import subprocess
import sys
import venv

ROOT = Path(__file__).resolve().parent
VENV = ROOT / ".venv"
PYTHON = VENV / ("Scripts/python.exe" if os.name == "nt" else "bin/python")


def create_local_settings(path):
    """Never replace an existing file, even on concurrent setup runs."""
    try:
        file = open(
            path, "x", encoding="utf-8", opener=lambda p, flags: os.open(p, flags, 0o600)
        )
    except FileExistsError:
        if not path.is_file():
            raise
        return
    with file:
        file.write("# Local development only. Keep this file private.\n")
        file.write(f"DJANGO_SECRET_KEY={secrets.token_urlsafe(64)}\n")
        file.write("DJANGO_DEBUG=true\n")


def run(*args):
    subprocess.run([PYTHON, *args], cwd=ROOT, check=True)


def setup():
    if not PYTHON.is_file():
        print("Creating .venv...", flush=True)
        venv.create(VENV, with_pip=True)
    run("-m", "pip", "install", "--require-hashes", "-r", "requirements.txt")
    create_local_settings(ROOT / ".env")
    run("manage.py", "migrate", "--noinput")
    run("manage.py", "check")
    print("Setup complete. Start the server with python bootstrap.py dev")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command")
    dev = commands.add_parser("dev", help="Start Django on the loopback interface")
    dev.add_argument("--port", type=int, default=8000)
    args = parser.parse_args()
    if args.command == "dev":
        if not 1 <= args.port <= 65535:
            parser.error("--port must be between 1 and 65535")
        if not PYTHON.is_file():
            parser.error("Run python bootstrap.py first.")
        command = [str(PYTHON), "manage.py", "runserver", f"127.0.0.1:{args.port}"]
        os.environ["DJANGO_DEV_PORT"] = str(args.port)
        os.chdir(ROOT)
        if os.name == "nt":
            subprocess.run(command, check=True)
        else:
            os.execv(command[0], command)
    else:
        if not (3, 12) <= sys.version_info[:2] <= (3, 14):
            parser.error("Use Python 3.12, 3.13 or 3.14.")
        setup()


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        sys.exit(130)
    except subprocess.CalledProcessError as error:
        sys.exit(error.returncode)
    except OSError as error:
        sys.exit(f"Unable to prepare or run the project: {error}")
