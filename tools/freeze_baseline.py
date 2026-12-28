#!/usr/bin/env python3
"""Freeze a reproducible YSBASE baseline manifest (M0).

Collects commit, binary hashes, host hardware, toolchain versions, Docker image
digests and source stats, then writes:
  docs/baseline/<tag>.json
  docs/baseline/<tag>.md

This script never commits, pushes or creates git tags. Create the local tag
separately with:
  git tag -a <tag> -m "YSBASE baseline <tag>"
"""

from __future__ import annotations

import argparse
import ctypes
import datetime as dt
import hashlib
import json
import os
import platform
import re
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

RELEASE_BINARIES = [
    "build/ysbased.exe",
    "build/ysbase-console.exe",
    "build/ysbase-console-desktop.exe",
    "build/ysbased.elf",
]

DOCKER_IMAGES = [
    "postgres:16-alpine",
    "redis:7-alpine",
    "golang:1.23-alpine",
    "eclipse-temurin:21-jdk-alpine",
]


def run(cmd: list[str], cwd: Path | None = None, timeout: int = 60) -> tuple[int, str, str]:
    try:
        p = subprocess.run(cmd, cwd=str(cwd or ROOT), capture_output=True, text=True, timeout=timeout)
        return p.returncode, p.stdout.strip(), p.stderr.strip()
    except FileNotFoundError:
        return 127, "", "not found"
    except subprocess.TimeoutExpired:
        return 124, "", "timeout"


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def detect_cpu() -> str:
    if sys.platform == "win32":
        try:
            import winreg  # type: ignore

            with winreg.OpenKey(
                winreg.HKEY_LOCAL_MACHINE,
                r"HARDWARE\DESCRIPTION\System\CentralProcessor\0",
            ) as k:
                return str(winreg.QueryValueEx(k, "ProcessorNameString")[0]).strip()
        except Exception:
            pass
    try:
        txt = Path("/proc/cpuinfo").read_text(encoding="utf-8", errors="replace")
        for line in txt.splitlines():
            if line.lower().startswith("model name"):
                return line.split(":", 1)[1].strip()
    except Exception:
        pass
    return platform.processor() or "unknown"


def detect_ram_gb() -> float:
    if sys.platform == "win32":
        try:
            class MEMORYSTATUSEX(ctypes.Structure):
                _fields_ = [
                    ("dwLength", ctypes.c_ulong),
                    ("dwMemoryLoad", ctypes.c_ulong),
                    ("ullTotalPhys", ctypes.c_ulonglong),
                    ("ullAvailPhys", ctypes.c_ulonglong),
                    ("ullTotalPageFile", ctypes.c_ulonglong),
                    ("ullAvailPageFile", ctypes.c_ulonglong),
                    ("ullTotalVirtual", ctypes.c_ulonglong),
                    ("ullAvailVirtual", ctypes.c_ulonglong),
                    ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
                ]

            st = MEMORYSTATUSEX()
            st.dwLength = ctypes.sizeof(MEMORYSTATUSEX)
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(st)):
                return round(st.ullTotalPhys / (1024 ** 3), 1)
        except Exception:
            pass
    try:
        return round(os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES") / (1024 ** 3), 1)
    except Exception:
        return 0.0


def detect_disks() -> list[str]:
    if sys.platform == "win32":
        code, out, _ = run(
            [
                "powershell", "-NoProfile", "-Command",
                "Get-PhysicalDisk | ForEach-Object { \"$($_.FriendlyName)|$($_.MediaType)|$([math]::Round($_.Size/1GB,1))\" }",
            ],
            timeout=30,
        )
        if code == 0 and out:
            return [ln.strip() for ln in out.splitlines() if ln.strip()]
    else:
        disks: list[str] = []
        base = Path("/sys/block")
        if base.is_dir():
            for dev in sorted(base.iterdir()):
                model = dev / "device" / "model"
                if model.is_file():
                    size = dev / "size"
                    gb = 0.0
                    if size.is_file():
                        try:
                            gb = round(int(size.read_text().strip()) * 512 / (1024 ** 3), 1)
                        except Exception:
                            pass
                    disks.append(f"{model.read_text().strip()}|{gb}GB")
        return disks
    return []


def detect_spid3r_version() -> tuple[str, str]:
    candidates = [
        ROOT.parent / "spid3r" / "target" / "release" / "spid3r.exe",
        ROOT.parent / "spid3r" / "target" / "release" / "spid3r",
        Path(shutil.which("spid3r") or ""),
    ]
    for cand in candidates:
        if cand and Path(cand).is_file():
            code, out, _ = run([str(cand), "version"], timeout=30)
            if code == 0:
                m = re.search(r"Version\s+([0-9][^\s]*)", out)
                return (m.group(1) if m else "unknown"), str(cand)
    return "unknown", "not found"


def detect_docker_images() -> dict:
    images: dict = {}
    if not shutil.which("docker"):
        return {"available": False, "images": images}
    code, out, _ = run(["docker", "version", "--format", "{{.Server.Version}}"], timeout=20)
    server = out if code == 0 else ""
    for img in DOCKER_IMAGES:
        rc, iout, _ = run(["docker", "image", "inspect", img, "--format", "{{.Id}}|{{index .RepoDigests 0}}"], timeout=20)
        if rc == 0 and iout:
            parts = iout.split("|", 1)
            images[img] = {
                "id": parts[0],
                "repo_digest": parts[1] if len(parts) > 1 else "",
            }
    return {"available": bool(server), "server_version": server, "images": images}


def parse_engine_version() -> str:
    try:
        txt = (ROOT / "spider.toml").read_text(encoding="utf-8")
        m = re.search(r'(?m)^version\s*=\s*"([^"]+)"', txt)
        return m.group(1) if m else "unknown"
    except Exception:
        return "unknown"


def source_stats() -> dict:
    src_files = sorted((ROOT / "src").rglob("*.matrix"))
    src_lines = sum(len(p.read_text(encoding="utf-8", errors="replace").splitlines()) for p in src_files)
    tests = sorted((ROOT / "tests").glob("test_*.matrix"))
    tools = sorted((ROOT / "tools").glob("*.py"))
    return {
        "src_matrix_files": len(src_files),
        "src_lines": src_lines,
        "test_suites": len(tests),
        "test_suite_names": [p.stem for p in tests],
        "tool_scripts": len(tools),
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--tag", default="v0.1.0-baseline")
    ap.add_argument("--out-dir", default=str(ROOT / "docs" / "baseline"))
    args = ap.parse_args()

    now = dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat()
    rc, head, _ = run(["git", "rev-parse", "HEAD"])
    commit = head if rc == 0 else "unknown"
    rc, commit_date, _ = run(["git", "log", "-1", "--format=%cI"])
    rc, status, _ = run(["git", "status", "--porcelain", "--untracked-files=no"])
    rc, branch, _ = run(["git", "rev-parse", "--abbrev-ref", "HEAD"])

    spid3r_version, spid3r_bin = detect_spid3r_version()
    rc, rustc_out, _ = run(["rustc", "-vV"], timeout=20)
    rustc = {}
    for line in rustc_out.splitlines():
        if ":" in line:
            k, v = line.split(":", 1)
            rustc[k.strip()] = v.strip()

    rc, pyver, _ = run([sys.executable, "--version"])
    rc, bound_out, _ = run([sys.executable, "tools/check_platform_boundary.py"])

    binaries = []
    for rel in RELEASE_BINARIES:
        p = ROOT / rel
        if p.is_file():
            binaries.append({"path": rel, "bytes": p.stat().st_size, "sha256": sha256_file(p)})

    manifest = {
        "tag": args.tag,
        "created_at_utc": now,
        "engine": {
            "name": "ysbase",
            "version": parse_engine_version(),
            "spid3r_version": spid3r_version,
            "spid3r_binary": spid3r_bin,
            "build_command": "spid3r build <entry> --release (AOT, YamLLVM)",
            "compiler_flags": "spid3r build --release (default release flags; no custom CFLAGS)",
            "rustc": rustc,
        },
        "git": {
            "commit": commit,
            "commit_date": commit_date,
            "branch": branch,
            "tracked_worktree_clean": status == "",
            "tracked_changes": status.splitlines() if status else [],
            "note": "Tag v0.1.0-baseline points at this commit. M0 artifacts are added to the worktree after the tag and are not part of the tagged tree until the owner commits.",
        },
        "host": {
            "hostname": platform.node(),
            "os": platform.platform(),
            "system": platform.system(),
            "release": platform.release(),
            "version": platform.version(),
            "cpu_model": detect_cpu(),
            "physical_cores": os.cpu_count(),
            "logical_cpus": os.cpu_count(),
            "ram_gb": detect_ram_gb(),
            "disks": detect_disks(),
            "python": pyver.replace("Python ", ""),
        },
        "docker": detect_docker_images(),
        "binaries": binaries,
        "source": source_stats(),
        "platform_boundary": {
            "command": "python tools/check_platform_boundary.py",
            "exit_code": rc,
            "summary": bound_out.splitlines()[-1] if bound_out else "",
        },
    }

    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    json_path = out_dir / f"{args.tag}.json"
    md_path = out_dir / f"{args.tag}.md"
    json_path.write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    lines = [
        f"# YSBASE Baseline Manifest — `{args.tag}`",
        "",
        f"- **Frozen at (UTC):** `{now}`",
        f"- **Git commit:** `{commit}` ({commit_date}, branch `{branch}`)",
        f"- **Engine:** `ysbase {manifest['engine']['version']}` · Spid3r `{spid3r_version}` · {manifest['engine']['build_command']}",
        f"- **Compiler flags:** {manifest['engine']['compiler_flags']}",
        f"- **Host:** {manifest['host']['cpu_model']} · {manifest['host']['logical_cpus']} logical CPUs · {manifest['host']['ram_gb']} GB RAM",
        f"- **OS:** {manifest['host']['os']}",
        f"- **Python:** {manifest['host']['python']}",
        f"- **Platform boundary:** `{manifest['platform_boundary']['summary']}`",
        "",
        "## Release binaries (SHA-256)",
        "",
        "| Binary | Bytes | SHA-256 |",
        "| :--- | ---: | :--- |",
    ]
    for b in binaries:
        lines.append(f"| `{b['path']}` | {b['bytes']:,} | `{b['sha256']}` |")

    lines.extend(["", "## Docker images (benchmark peers)", ""])
    if manifest["docker"]["available"]:
        lines.append(f"Docker server `{manifest['docker']['server_version']}`")
        lines.append("")
        lines.append("| Image | Image ID | Repo digest |")
        lines.append("| :--- | :--- | :--- |")
        for img, info in manifest["docker"]["images"].items():
            lines.append(f"| `{img}` | `{info['id']}` | `{info['repo_digest']}` |")
    else:
        lines.append("Docker was not available at freeze time.")

    lines.extend(["", "## Source snapshot", ""])
    s = manifest["source"]
    lines.append(f"- `src/**/*.matrix`: **{s['src_matrix_files']}** files, **{s['src_lines']:,}** lines")
    lines.append(f"- `tests/test_*.matrix`: **{s['test_suites']}** suites")
    lines.append(f"- `tools/*.py`: **{s['tool_scripts']}** scripts")
    lines.append("")
    lines.append("## Reproduction")
    lines.append("")
    lines.append("```bash")
    lines.append("python tools/freeze_baseline.py --tag " + args.tag)
    lines.append("python tools/check_platform_boundary.py")
    lines.append("for f in build/test_*.exe; do ./\"$f\" || echo \"FAILED: $f\"; done   # run from repo root")
    lines.append("```")
    lines.append("")
    lines.append("> This manifest records facts only. It does not claim ISO certification, FIPS 140-3 validation, Common Criteria evaluation or official TPC results.")
    lines.append("")
    md_path.write_text("\n".join(lines), encoding="utf-8")

    print(f"[OK] wrote {json_path}")
    print(f"[OK] wrote {md_path}")
    print(f"[INFO] commit={commit} spid3r={spid3r_version} binaries={len(binaries)} boundary_rc={rc}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
