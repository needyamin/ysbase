#!/usr/bin/env python3
"""Enforce YSBASE's strict src/platform/ OS and YamOS isolation boundary.

Usage:
  python tools/check_platform_boundary.py            # Check YSBASE repo
  python tools/check_platform_boundary.py --self-test # Teeth proof
"""

from __future__ import annotations

import os
import re
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

SCAN_DIRS = ("src", "tests", "benchmarks")

# Blocked everywhere outside src/platform/
YAMOS_IMPORT_RE = re.compile(
    r"""\bimport\s+["'](?:[^"']*/)?yamos(?:\.matrix|\.mt)?["']"""
)
YAMOS_SYMBOL_RE = re.compile(r"\b(?:yamos|yamring|yam_pal)_[A-Za-z0-9_]*\b")
EXTERN_FN_RE = re.compile(r"\bextern\s+fn\b")

# Direct raw OS / I/O / net / TLS / poller / CSPRNG / process natives blocked in
# src/ (outside src/platform/) and benchmarks/.
RAW_OS_NATIVES = (
    "file_open",
    "file_read",
    "file_read_line",
    "file_write",
    "file_pread",
    "file_pwrite",
    "file_seek",
    "file_tell",
    "file_flush",
    "file_fsync",
    "file_fdatasync",
    "file_truncate",
    "file_lock",
    "file_unlock",
    "file_close",
    "dir_fsync",
    "fs_stat",
    "read_file",
    "write_file",
    "write_file_atomic",
    "read_bytes",
    "write_bytes",
    "file_delete",
    "remove_file",
    "rename",
    "copy_file",
    "dir_create",
    "dir_remove",
    "list_dir",
    "tcp_listen",
    "tcp_listen_opts",
    "tcp_accept",
    "tcp_accept_timeout",
    "tcp_connect",
    "tcp_read",
    "tcp_read_bytes",
    "tcp_read_into",
    "tcp_write",
    "tcp_write_bytes",
    "tcp_write_from",
    "tcp_close",
    "tcp_shutdown",
    "tcp_set_nodelay",
    "tcp_set_timeout",
    "tcp_local_addr",
    "tcp_peer_addr",
    "tls_listen",
    "tls_accept",
    "tls_accept_upgrade",
    "tls_connect",
    "tls_upgrade",
    "tls_peer_cert",
    "poller_open",
    "poller_add",
    "poller_mod",
    "poller_del",
    "poller_wait",
    "poller_close",
    "random_bytes",
    "spawn_process",
    "exec_capture",
    "exec_shell",
)

RAW_NATIVE_RE = re.compile(
    r"(?<![A-Za-z0-9_.])(" + "|".join(re.escape(n) for n in RAW_OS_NATIVES) + r")\s*\("
)


def strip_comments_preserve_lines(source: str) -> str:
    """Strip // and /* */ comments while preserving string literals and line numbers."""
    out: list[str] = []
    i = 0
    n = len(source)
    while i < n:
        ch = source[i]
        nxt = source[i + 1] if i + 1 < n else ""
        # String literal (double or single quoted)
        if ch in ('"', "'"):
            quote = ch
            out.append(ch)
            i += 1
            while i < n:
                c = source[i]
                out.append(c)
                if c == "\\" and i + 1 < n:
                    out.append(source[i + 1])
                    i += 2
                    continue
                if c == quote:
                    i += 1
                    break
                i += 1
            continue
        # Line comment
        if ch == "/" and nxt == "/":
            i += 2
            while i < n and source[i] != "\n":
                i += 1
            continue
        # Block comment
        if ch == "/" and nxt == "*":
            i += 2
            while i < n:
                if source[i] == "\n":
                    out.append("\n")
                if source[i] == "*" and i + 1 < n and source[i + 1] == "/":
                    i += 2
                    break
                i += 1
            continue
        out.append(ch)
        i += 1
    return "".join(out)


def is_in_platform_dir(rel_path: Path) -> bool:
    parts = [p.lower() for p in rel_path.parts]
    return len(parts) >= 2 and parts[0] == "src" and parts[1] == "platform"


def check_file(path: Path, root: Path, check_raw_natives: bool) -> list[str]:
    rel = path.relative_to(root)
    if is_in_platform_dir(rel):
        return []
    text = path.read_text(encoding="utf-8")
    cleaned = strip_comments_preserve_lines(text)
    violations: list[str] = []
    for lineno, line in enumerate(cleaned.splitlines(), start=1):
        if YAMOS_IMPORT_RE.search(line):
            violations.append(
                f"{rel.as_posix()}:{lineno}: forbidden yamos import outside src/platform/: {line.strip()}"
            )
        m_yam = YAMOS_SYMBOL_RE.search(line)
        if m_yam:
            violations.append(
                f"{rel.as_posix()}:{lineno}: forbidden YamOS symbol '{m_yam.group(0)}' outside src/platform/"
            )
        if EXTERN_FN_RE.search(line):
            violations.append(
                f"{rel.as_posix()}:{lineno}: forbidden 'extern fn' outside src/platform/"
            )
        if check_raw_natives:
            m_raw = RAW_NATIVE_RE.search(line)
            if m_raw:
                violations.append(
                    f"{rel.as_posix()}:{lineno}: forbidden raw OS native '{m_raw.group(1)}()' outside src/platform/"
                )
    return violations


def scan_repo(root: Path) -> tuple[int, list[str]]:
    checked = 0
    violations: list[str] = []
    for dname in SCAN_DIRS:
        base = root / dname
        if not base.is_dir():
            continue
        check_raw = dname in ("src", "benchmarks")
        for dirpath, _dirnames, filenames in os.walk(base):
            for fname in sorted(filenames):
                if not (fname.endswith(".matrix") or fname.endswith(".mt")):
                    continue
                fpath = Path(dirpath) / fname
                rel = fpath.relative_to(root)
                if is_in_platform_dir(rel):
                    continue
                checked += 1
                violations.extend(check_file(fpath, root, check_raw_natives=check_raw))
    return checked, violations


def run_self_test() -> int:
    cases = [
        ("yamos_import", 'import "yamos";\n', "src/bad1.matrix", True),
        ("yam_pal_symbol", "let x = yam_pal_pread(1);\n", "src/bad2.matrix", True),
        ("yamos_symbol_in_tests", "let x = yamos_shm_open();\n", "tests/bad3.matrix", True),
        ("yamring_symbol", "let x = yamring_open();\n", "benchmarks/bad4.matrix", True),
        ("raw_file_open", 'let h = file_open("x", "r");\n', "src/bad5.matrix", True),
        ("raw_tcp_listen", 'let l = tcp_listen("127.0.0.1:0");\n', "benchmarks/bad6.matrix", True),
        ("extern_fn", "extern fn foo() -> int;\n", "src/bad7.matrix", True),
        (
            "clean_file_with_comments",
            '// import "yamos"; file_open("x"); extern fn bar();\n'
            '/* yam_pal_test() tcp_listen("x") */\n'
            'import "platform/mod" as platform;\n'
            "let h = platform.file_open(\"x\", \"r\");\n",
            "src/good.matrix",
            False,
        ),
        (
            "platform_allowed",
            'import "yamos";\nlet h = file_open("x", "r");\n',
            "src/platform/yamos.matrix",
            False,
        ),
    ]
    failed = 0
    with tempfile.TemporaryDirectory() as tmp:
        troot = Path(tmp)
        for name, content, rel, expect_violation in cases:
            fpath = troot / rel
            fpath.parent.mkdir(parents=True, exist_ok=True)
            fpath.write_text(content, encoding="utf-8")
            check_raw = rel.startswith("src/") or rel.startswith("benchmarks/")
            found = check_file(fpath, troot, check_raw_natives=check_raw)
            has_v = len(found) > 0
            if has_v != expect_violation:
                print(
                    f"[SELF-TEST FAIL] {name}: expected violation={expect_violation}, got {found}"
                )
                failed += 1
            else:
                state = "caught" if expect_violation else "allowed"
                print(f"[SELF-TEST OK]   {name}: {state}")
    if failed:
        print(f"Boundary linter self-test FAILED ({failed} case(s))")
        return 1
    print(f"Boundary linter self-test PASSED ({len(cases)}/{len(cases)} cases)")
    return 0


def main() -> int:
    if "--self-test" in sys.argv[1:]:
        return run_self_test()
    checked, violations = scan_repo(ROOT)
    if violations:
        print(f"PLATFORM BOUNDARY VIOLATIONS ({len(violations)} found):")
        for v in violations:
            print("  " + v)
        return 1
    print(
        f"Platform boundary check PASSED ({checked} files scanned outside src/platform/, 0 violations)"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
