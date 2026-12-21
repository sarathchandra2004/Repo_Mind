#!/usr/bin/env python3
"""Stand-in for the real `git` binary, used by tests/test_git_clone.py.

Lets us exercise app/services/git_clone.py's real subprocess-monitoring
logic (size/file-count polling, timeout kill, exit-code handling) without
depending on network access or a real git installation's timing. The
scenario to simulate is selected by a substring in the fake clone URL
(not an env var), because clone_repository() replaces the subprocess
environment entirely and does not pass arbitrary variables through.
"""
import pathlib
import sys
import time

args = sys.argv[1:]

if "rev-parse" in args:
    print("deadbeefdeadbeefdeadbeefdeadbeefdeadbeef")
    sys.exit(0)

if "clone" not in args:
    sys.exit(1)

clone_url = args[-2]
destination = pathlib.Path(args[-1])
destination.mkdir(parents=True, exist_ok=True)

if "too-large" in clone_url:
    for _ in range(20):
        with open(destination / "big.bin", "ab") as fh:
            fh.write(b"x" * (1024 * 1024))
        time.sleep(0.2)
    sys.exit(0)

if "slow" in clone_url:
    time.sleep(30)
    sys.exit(0)

if "fail" in clone_url:
    sys.stderr.write("simulated git failure\n")
    sys.exit(128)

(destination / "file.txt").write_bytes(b"hello world\n")
sys.exit(0)
