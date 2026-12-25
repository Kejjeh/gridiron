"""The full test suite, split over processes that run at the same time.

    python scripts/ci/parallel_suite.py [parts]     # default: one per CPU, at most 4

Every `tests/test_*.py` goes to exactly one pytest process, each with its own
temporary directory. A part's output is printed whole when it fails and as its
skips and totals when it passes. Exit 0 only when every part passed; a part
that collects no test fails (pytest's own exit 5), and so does one that stops
before pytest's closing summary, whatever its exit code. Standard library only:
the suite needs no plugin. CI runs this (.github/workflows/tests.yml); one process
is still `python -m pytest`.
"""
from __future__ import annotations

import os
import re
import subprocess
import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
MAX_PARTS = 4
#: pytest's last line. A test that ends the process with code 0 never prints it.
SUMMARY = re.compile(r"^=+ .*\b(passed|skipped)\b.* in [\d.]+s\b.* =+$")


def split(files: list[str], parts: int) -> list[list[str]]:
    """Every file in exactly one group; no group is empty."""
    parts = max(1, min(parts, len(files)))
    return [files[i::parts] for i in range(parts)]


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    parts = int(args[0]) if args else min(MAX_PARTS, os.cpu_count() or 1)
    files = sorted(str(p.relative_to(REPO)) for p in (REPO / "tests").glob("test_*.py"))
    if not files:
        print("[suite] FAIL: no test files found", flush=True)
        return 2
    logs = REPO / ".cache" / "suite"
    logs.mkdir(parents=True, exist_ok=True)
    env = dict(os.environ, PYTHONUTF8="1", PYTHONPATH=os.pathsep.join(
        x for x in (str(REPO / "src"), os.environ.get("PYTHONPATH", "")) if x))
    start, running = time.monotonic(), []
    for i, group in enumerate(split(files, parts)):
        log = logs / f"part{i}.log"
        with open(log, "wb") as fh:
            running.append((i, group, log, subprocess.Popen(
                [sys.executable, "-m", "pytest", "-v", "-rs", "-p", "no:cacheprovider",
                 f"--basetemp={REPO / '.cache' / f'pytest-tmp-{i}'}", *group],
                cwd=REPO, env=env, stdout=fh, stderr=subprocess.STDOUT)))
    failed = []
    for i, group, log, proc in running:
        code = proc.wait()
        text = log.read_text(encoding="utf-8", errors="replace")
        finished = bool(SUMMARY.match((text.rstrip().splitlines() or [""])[-1]))
        print(f"[suite] part {i}: {len(group)} files, exit {code}"
              + ("" if finished or code else ", but it stopped before the end"), flush=True)
        if code or not finished:
            failed.append(i)
            print(text, flush=True)
        else:
            print("\n".join(x for x in text.splitlines()
                            if x.startswith("SKIPPED") or " passed" in x), flush=True)
    print(f"[suite] {'FAIL: part(s) ' + str(failed) if failed else 'PASS'} — {len(files)} files "
          f"in {len(running)} parts, {time.monotonic() - start:.0f} s", flush=True)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
