"""Report whether graphify-out is stale without modifying graph artifacts."""

from __future__ import annotations

import argparse
import atexit
from collections import defaultdict
from contextlib import redirect_stderr
import hashlib
from io import StringIO
import json
import os
from pathlib import Path
import shutil
import tempfile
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


_TEMP_CACHE_ROOT: Path | None = None


def _temporary_cache_root() -> Path:
    global _TEMP_CACHE_ROOT
    if _TEMP_CACHE_ROOT is None:
        _TEMP_CACHE_ROOT = Path(
            tempfile.mkdtemp(prefix="graphify-staleness-guard-")
        )
        atexit.register(
            shutil.rmtree,
            _TEMP_CACHE_ROOT,
            ignore_errors=True,
        )
    return _TEMP_CACHE_ROOT


def _md5_file(path: Path) -> str:
    digest = hashlib.md5(usedforsecurity=False)
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _manifest_ast_hash(entry: object) -> str:
    if not isinstance(entry, dict):
        return ""
    value = entry.get("ast_hash")
    if not value:
        value = entry.get("hash")
    return value if isinstance(value, str) else ""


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
        import graphify.detect as graphify_detect
    except ModuleNotFoundError:
        return _error("graphify_unavailable")

    original_office_converter = graphify_detect.convert_office_file
    try:
        graphify_detect.convert_office_file = lambda *_args, **_kwargs: None
        stderr = StringIO()
        with redirect_stderr(stderr):
            corpus = graphify_detect.detect(
                root,
                gitignore=True,
                cache_root=_temporary_cache_root(),
                google_workspace=False,
            )
        loaded_manifest = graphify_detect.load_manifest(
            str(manifest_path),
            root=root,
        )
    except Exception:
        return _error("detection_failed")
    finally:
        graphify_detect.convert_office_file = original_office_converter

    if corpus.get("walk_errors"):
        return _error("detection_failed")
    if any(
        "office conversion failed" in item or "Google Workspace" in item
        for item in corpus.get("skipped_sensitive", [])
    ):
        return _error("conversion_required")

    manifest_entries = {
        _normal_path(path): (path, entry)
        for path, entry in loaded_manifest.items()
    }
    current_keys: set[str] = set()
    counts: dict[str, defaultdict[str, int]] = {
        "added": defaultdict(int),
        "modified": defaultdict(int),
        "deleted": defaultdict(int),
    }

    try:
        for category, paths in corpus.get("files", {}).items():
            for path in paths:
                normal = _normal_path(path)
                current_keys.add(normal)
                current_hash = _md5_file(Path(path))
                stored = manifest_entries.get(normal)
                if stored is None:
                    counts["added"][category] += 1
                    continue
                stored_hash = _manifest_ast_hash(stored[1])
                if not stored_hash or current_hash != stored_hash:
                    counts["modified"][category] += 1
    except OSError:
        return _error("detection_failed")

    for normal, (path, _) in manifest_entries.items():
        if normal in current_keys:
            continue
        try:
            if Path(path).exists():
                continue
        except OSError:
            pass
        category = _deleted_category(
            path,
            code_extensions=graphify_detect.CODE_EXTENSIONS,
            document_extensions=graphify_detect.DOC_EXTENSIONS,
            paper_extensions=graphify_detect.PAPER_EXTENSIONS,
            image_extensions=graphify_detect.IMAGE_EXTENSIONS,
            video_extensions=graphify_detect.VIDEO_EXTENSIONS,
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
