from __future__ import annotations

import argparse
from collections import Counter
import json
from pathlib import Path
import re
import subprocess
import sys


ROOT = Path(__file__).resolve().parents[1]
BASELINE_PATH = ROOT / "mypy-debt-baseline.json"
ERROR_PATTERN = re.compile(
    r"^(.+?\.pyi?):\d+(?::\d+)?: error: .*\[([a-z0-9-]+)\]$"
)
SUMMARY_PATTERN = re.compile(r"^Found (\d+) errors? in .+$")


def parse_error_counts(output: str) -> Counter[str]:
    counts: Counter[str] = Counter()
    error_lines: list[str] = []
    summaries: list[int] = []
    for line in output.splitlines():
        stripped = line.strip()
        if ": error:" in stripped:
            error_lines.append(stripped)
        match = ERROR_PATTERN.match(stripped)
        if match:
            path = match.group(1).replace("\\", "/")
            counts[f"{path}::{match.group(2)}"] += 1
        summary = SUMMARY_PATTERN.match(stripped)
        if summary:
            summaries.append(int(summary.group(1)))
    parsed = sum(counts.values())
    if parsed != len(error_lines):
        unmatched = [line for line in error_lines if ERROR_PATTERN.match(line) is None]
        raise ValueError("unclassified Mypy error line(s):\n" + "\n".join(unmatched))
    if len(summaries) > 1:
        raise ValueError(f"multiple Mypy error summaries found: {summaries}")
    if summaries and summaries[0] != parsed:
        raise ValueError(f"Mypy summary reports {summaries[0]} errors but parsed {parsed}")
    return counts


def compare_baseline(baseline: Counter[str], current: Counter[str]) -> None:
    failures: list[str] = []
    for key, count in sorted(current.items()):
        if key not in baseline:
            failures.append(f"new error category: {key} ({count})")
        elif count > baseline[key]:
            failures.append(f"{key} grew by {count - baseline[key]} ({baseline[key]} -> {count})")
    if failures:
        raise ValueError("Mypy debt baseline failed:\n" + "\n".join(failures))


def _run_mypy() -> tuple[int, str]:
    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "mypy",
            "--config-file",
            str(ROOT / "mypy-debt.ini"),
            "--no-pretty",
            "app",
            "tests",
        ],
        cwd=ROOT,
        check=False,
        capture_output=True,
        text=True,
    )
    return result.returncode, result.stdout + result.stderr


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Reject growth in the recorded Mypy debt")
    parser.add_argument("--write-baseline", action="store_true")
    args = parser.parse_args(argv)
    returncode, output = _run_mypy()
    if returncode not in {0, 1}:
        print(output, file=sys.stderr)
        return returncode

    try:
        current = parse_error_counts(output)
        if returncode == 1 and not current:
            raise ValueError("Mypy returned 1 without parsed errors")
        if returncode == 0 and current:
            raise ValueError("Mypy returned 0 while reporting errors")
    except ValueError as error:
        print(error, file=sys.stderr)
        return 1
    if args.write_baseline:
        BASELINE_PATH.write_text(
            json.dumps(dict(sorted(current.items())), indent=2) + "\n",
            encoding="utf-8",
        )
        print(f"Recorded {sum(current.values())} errors in {BASELINE_PATH.name}")
        return 0

    baseline = Counter(json.loads(BASELINE_PATH.read_text(encoding="utf-8")))
    try:
        compare_baseline(baseline, current)
    except ValueError as error:
        print(error, file=sys.stderr)
        return 1
    print(
        f"Mypy debt did not grow: {sum(current.values())} current / "
        f"{sum(baseline.values())} baseline errors"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
