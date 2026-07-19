"""Report whether graphify-out is stale without modifying graph artifacts."""

from __future__ import annotations

import argparse
from collections import defaultdict
import json
import os
from pathlib import Path
from typing import Any


def _blank_counts() -> dict[str, dict[str, int]]:
    return {"added": {}, "modified": {}, "deleted": {}}


def _totals(counts: dict[str, dict[str, int]]) -> dict[str, int]:
    return {
        change: sum(categories.values())
        for change, categories in counts.items()
    }


def _error(reason: str) -> dict[str, Any]:
    counts = _blank_counts()
    return {
        "status": "error",
        "reason": reason,
        "counts": counts,
        "totals": _totals(counts),
    }


def _normal_path(path: str | Path) -> str:
    return os.path.normcase(str(Path(path).resolve()))


def _deleted_category(
    path: str,
    *,
    code_extensions: set[str],
    document_extensions: set[str],
    paper_extensions: set[str],
    image_extensions: set[str],
    video_extensions: set[str],
) -> str:
    suffix = Path(path).suffix.lower()
    groups = (
        ("code", code_extensions),
        ("document", document_extensions),
        ("paper", paper_extensions),
        ("image", image_extensions),
        ("video", video_extensions),
    )
    for category, extensions in groups:
        if suffix in {item.lower() for item in extensions}:
            return category
    return "unknown"


def check(
    root: Path,
    manifest_path: Path | None = None,
) -> dict[str, Any]:
    root = root.resolve()
    out = root / "graphify-out"
    graph_path = out / "graph.json"
    manifest_path = manifest_path or out / "manifest.json"

    if not graph_path.is_file():
        return _error("missing_graph")
    try:
        graph_data = json.loads(graph_path.read_text(encoding="utf-8"))
        if not isinstance(graph_data, dict):
            return _error("invalid_graph")
    except (OSError, json.JSONDecodeError):
        return _error("invalid_graph")

    if not manifest_path.is_file():
        return _error("missing_manifest")
    try:
        manifest_data = json.loads(manifest_path.read_text(encoding="utf-8"))
        if not isinstance(manifest_data, dict):
            return _error("invalid_manifest")
    except (OSError, json.JSONDecodeError):
        return _error("invalid_manifest")

    try:
        from graphify.detect import (
            CODE_EXTENSIONS,
            DOC_EXTENSIONS,
            IMAGE_EXTENSIONS,
            PAPER_EXTENSIONS,
            VIDEO_EXTENSIONS,
            detect_incremental,
            load_manifest,
        )
    except ModuleNotFoundError:
        return _error("graphify_unavailable")

    try:
        incremental = detect_incremental(
            root,
            str(manifest_path),
            kind="ast",
            gitignore=True,
        )
        loaded_manifest = load_manifest(str(manifest_path), root=root)
    except Exception:
        return _error("detection_failed")

    manifest_keys = {_normal_path(path) for path in loaded_manifest}
    counts: dict[str, defaultdict[str, int]] = {
        "added": defaultdict(int),
        "modified": defaultdict(int),
        "deleted": defaultdict(int),
    }

    for category, paths in incremental.get("new_files", {}).items():
        for path in paths:
            change = (
                "modified"
                if _normal_path(path) in manifest_keys
                else "added"
            )
            counts[change][category] += 1

    for path in incremental.get("deleted_files", []):
        category = _deleted_category(
            path,
            code_extensions=CODE_EXTENSIONS,
            document_extensions=DOC_EXTENSIONS,
            paper_extensions=PAPER_EXTENSIONS,
            image_extensions=IMAGE_EXTENSIONS,
            video_extensions=VIDEO_EXTENSIONS,
        )
        counts["deleted"][category] += 1

    plain_counts = {
        change: dict(sorted(categories.items()))
        for change, categories in counts.items()
    }
    totals = _totals(plain_counts)
    status = "stale" if sum(totals.values()) else "fresh"
    return {
        "status": status,
        "reason": None,
        "counts": plain_counts,
        "totals": totals,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Check whether graphify-out is stale."
    )
    parser.add_argument("--root", type=Path, default=Path("."))
    parser.add_argument("--manifest", type=Path)
    args = parser.parse_args(argv)
    result = check(args.root, args.manifest)
    print(json.dumps(result, ensure_ascii=False, sort_keys=True))
    return 2 if result["status"] == "error" else 0


if __name__ == "__main__":
    raise SystemExit(main())
