#!/usr/bin/env python3
"""Live PHP 8.3 pdo_pgsql Laravel-style E2E gate against ysbased serve."""

from __future__ import annotations

import glob
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
YSBASED = ROOT / "build" / ("ysbased.exe" if os.name == "nt" else "ysbased")
SCRIPT = ROOT / "tests" / "orm" / "laravel_e2e.php"


def find_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def wait_port(host: str, port: int, timeout_s: float = 15.0) -> None:
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        try:
            with socket.create_connection((host, port), timeout=0.5):
                return
        except OSError:
            time.sleep(0.1)
    raise RuntimeError(f"ysbased did not open {host}:{port} within {timeout_s}s")


def find_php() -> tuple[str, list[str]]:
    php = shutil.which("php")
    if not php and os.name == "nt":
        pattern = os.path.expandvars(r"%LOCALAPPDATA%\Microsoft\WinGet\Packages\PHP.PHP.8.3*\php.exe")
        matches = sorted(glob.glob(pattern))
        if matches:
            php = matches[-1]
    if not php:
        raise RuntimeError("PHP executable not found (install PHP 8.3 with pdo_pgsql)")
    php_dir = Path(php).resolve().parent
    ext_dir = php_dir / "ext"
    extra: list[str] = []
    if ext_dir.is_dir():
        try:
            mods = subprocess.run([php, "-m"], capture_output=True, text=True, timeout=10)
            loaded = {ln.strip().lower() for ln in (mods.stdout or "").splitlines()}
        except Exception:
            loaded = set()
        if "pdo_pgsql" not in loaded:
            extra = ["-d", f"extension_dir={ext_dir}", "-d", "extension=pdo_pgsql", "-d", "extension=pgsql"]
    return php, extra


def main() -> int:
    if not YSBASED.exists():
        print(f"ERROR: missing {YSBASED}; build ysbased first", file=sys.stderr)
        return 1
    php, php_args = find_php()
    port = find_free_port()
    with tempfile.TemporaryDirectory(prefix="ysbase_laravel_e2e_") as tmp:
        proc = subprocess.Popen(
            [str(YSBASED), "serve", "--listen", f"127.0.0.1:{port}", "--data-dir", tmp],
            cwd=str(ROOT),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        try:
            wait_port("127.0.0.1", port)
            env = dict(os.environ)
            env["YSBASE_HOST"] = "127.0.0.1"
            env["YSBASE_PORT"] = str(port)
            env["YSBASE_DB"] = "ysbase"
            env["YSBASE_USER"] = "ysbase"
            env["YSBASE_PASS"] = "ysbase"
            r = subprocess.run([php, *php_args, str(SCRIPT)], env=env, capture_output=True, text=True, timeout=60)
            sys.stdout.write(r.stdout)
            if r.stderr:
                sys.stderr.write(r.stderr)
            if r.returncode != 0 or "LARAVEL_PDO_PGSQL_E2E_OK" not in r.stdout:
                return 1
            return 0
        finally:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()


if __name__ == "__main__":
    raise SystemExit(main())
