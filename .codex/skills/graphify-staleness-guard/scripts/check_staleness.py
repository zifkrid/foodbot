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


def _is_within(path: Path, parent: Path) -> bool:
    try:
        path.relative_to(parent)
    except ValueError:
        return False
    return True


def _temporary_cache_root(root: Path) -> Path | None:
    global _TEMP_CACHE_ROOT
    created = False
    if _TEMP_CACHE_ROOT is None:
        try:
            _TEMP_CACHE_ROOT = Path(
                tempfile.mkdtemp(prefix="graphify-staleness-guard-")
            )
        except OSError:
            return None
        created = True
    try:
        resolved_cache = _TEMP_CACHE_ROOT.resolve()
        resolved_root = root.resolve()
    except OSError:
        resolved_cache = None
    if (
        resolved_cache is None
        or _is_within(resolved_cache, resolved_root)
    ):
        if created:
            shutil.rmtree(_TEMP_CACHE_ROOT, ignore_errors=True)
            _TEMP_CACHE_ROOT = None
        return None
    if created:
        atexit.register(
            shutil.rmtree,
            _TEMP_CACHE_ROOT,
            ignore_errors=True,
        )
    return resolved_cache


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
        if (
            not isinstance(graph_data, dict)
            or not isinstance(graph_data.get("nodes"), list)
            or not isinstance(graph_data.get("links"), list)
        ):
            return _error("invalid_graph")
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return _error("invalid_graph")

    if not manifest_path.is_file():
        return _error("missing_manifest")
    try:
        manifest_data = json.loads(manifest_path.read_text(encoding="utf-8"))
        if not isinstance(manifest_data, dict):
            return _error("invalid_manifest")
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return _error("invalid_manifest")

    try:
        import graphify.detect as graphify_detect
    except ModuleNotFoundError:
        return _error("graphify_unavailable")

    cache_root = _temporary_cache_root(root)
    if cache_root is None:
        return _error("unsafe_temp_cache")

    try:
        original_office_converter = getattr(
            graphify_detect,
            "convert_office_file",
        )
        original_workspace_converter = getattr(
            graphify_detect,
            "convert_google_workspace_file",
        )
    except Exception:
        return _error("graphify_unavailable")
    if (
        not callable(original_office_converter)
        or not callable(original_workspace_converter)
    ):
        return _error("graphify_unavailable")
    conversion_requested = False

    def block_conversion(*_args: object, **_kwargs: object) -> None:
        nonlocal conversion_requested
        conversion_requested = True
        return None

    corpus = None
    loaded_manifest = None
    detection_failed = False
    attempted_patches: list[tuple[str, object]] = []
    try:
        attempted_patches.append(
            ("convert_office_file", original_office_converter)
        )
        setattr(
            graphify_detect,
            "convert_office_file",
            block_conversion,
        )
        attempted_patches.append(
            (
                "convert_google_workspace_file",
                original_workspace_converter,
            )
        )
        setattr(
            graphify_detect,
            "convert_google_workspace_file",
            block_conversion,
        )
        stderr = StringIO()
        with redirect_stderr(stderr):
            corpus = graphify_detect.detect(
                root,
                gitignore=True,
                cache_root=cache_root,
                google_workspace=True,
            )
        loaded_manifest = graphify_detect.load_manifest(
            str(manifest_path),
            root=root,
        )
    except Exception:
        detection_failed = True
    finally:
        for name, original in reversed(attempted_patches):
            try:
                setattr(graphify_detect, name, original)
            except Exception:
                detection_failed = True

    if conversion_requested:
        return _error("conversion_required")
    if detection_failed or corpus is None or loaded_manifest is None:
        return _error("detection_failed")
    if corpus.get("walk_errors"):
        return _error("detection_failed")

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
