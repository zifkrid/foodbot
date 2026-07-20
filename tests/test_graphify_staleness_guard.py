import importlib.util
from contextlib import redirect_stdout
from io import StringIO
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

try:
    from graphify.detect import save_manifest
except ModuleNotFoundError:
    save_manifest = None


CHECKER_PATH = Path(
    ".codex/skills/graphify-staleness-guard/scripts/check_staleness.py"
)
SPEC = importlib.util.spec_from_file_location(
    "graphify_staleness_checker", CHECKER_PATH
)
checker = importlib.util.module_from_spec(SPEC)
assert SPEC.loader is not None
SPEC.loader.exec_module(checker)


def run_checker_main(root):
    stdout = StringIO()
    with redirect_stdout(stdout):
        exit_code = checker.main(["--root", str(root)])
    return exit_code, json.loads(stdout.getvalue())


def snapshot_tree(root):
    snapshot = {}
    for path in root.rglob("*"):
        relative = path.relative_to(root).as_posix()
        if path.is_dir():
            snapshot[f"{relative}/"] = None
        elif path.is_file():
            snapshot[relative] = path.read_bytes()
    return snapshot


def empty_corpus():
    return {
        "files": {
            "code": [],
            "document": [],
            "paper": [],
            "image": [],
            "video": [],
        },
        "walk_errors": [],
    }


@unittest.skipUnless(save_manifest is not None, "Graphify is required")
class GraphifyStalenessCheckerTests(unittest.TestCase):
    def setUp(self):
        self.temporary = TemporaryDirectory()
        self.root = Path(self.temporary.name)
        self.out = self.root / "graphify-out"
        self.out.mkdir()
        (self.out / "graph.json").write_text(
            '{"nodes": [], "links": []}', encoding="utf-8"
        )
        self.source = self.root / "app.py"
        self.source.write_text("VALUE = 1\n", encoding="utf-8")
        self.manifest = self.out / "manifest.json"
        save_manifest(
            {"code": [str(self.source)]},
            str(self.manifest),
            root=self.root,
        )

    def tearDown(self):
        self.temporary.cleanup()

    def check(self):
        return checker.check(self.root, self.manifest)

    def test_unchanged_corpus_is_fresh(self):
        result = self.check()
        self.assertEqual(result["status"], "fresh")
        self.assertEqual(result["totals"], {
            "added": 0,
            "modified": 0,
            "deleted": 0,
        })

    def test_modified_file_is_stale(self):
        old_mtime = self.source.stat().st_mtime
        self.source.write_text("VALUE = 2\n", encoding="utf-8")
        os.utime(self.source, (old_mtime + 2, old_mtime + 2))
        result = self.check()
        self.assertEqual(result["status"], "stale")
        self.assertEqual(result["counts"]["modified"]["code"], 1)

    def test_modified_file_with_restored_mtime_is_stale(self):
        original = self.source.stat()
        self.source.write_text("VALUE = 9\n", encoding="utf-8")
        os.utime(
            self.source,
            ns=(original.st_atime_ns, original.st_mtime_ns),
        )
        result = self.check()
        self.assertEqual(result["status"], "stale")
        self.assertEqual(result["counts"]["modified"]["code"], 1)

    def test_new_supported_file_is_stale(self):
        (self.root / "new_module.py").write_text("NEW = True\n", encoding="utf-8")
        result = self.check()
        self.assertEqual(result["status"], "stale")
        self.assertEqual(result["counts"]["added"]["code"], 1)

    def test_deleted_manifest_file_is_stale(self):
        self.source.unlink()
        result = self.check()
        self.assertEqual(result["status"], "stale")
        self.assertEqual(result["counts"]["deleted"]["code"], 1)

    def test_graphify_output_changes_are_ignored(self):
        (self.out / "local-note.md").write_text("ignored\n", encoding="utf-8")
        result = self.check()
        self.assertEqual(result["status"], "fresh")

    def test_result_does_not_expose_absolute_paths(self):
        self.source.write_text("VALUE = 3\n", encoding="utf-8")
        os.utime(
            self.source,
            (self.source.stat().st_mtime + 2,) * 2,
        )
        payload = json.dumps(self.check(), ensure_ascii=False)
        self.assertNotIn(str(self.root), payload)

    def test_check_does_not_modify_graph(self):
        graph = self.out / "graph.json"
        before = graph.read_bytes()
        self.check()
        self.assertEqual(graph.read_bytes(), before)

    def test_checker_process_does_not_modify_repository_tree(self):
        before = snapshot_tree(self.root)
        completed = subprocess.run(
            [
                sys.executable,
                "-B",
                str(CHECKER_PATH.resolve()),
                "--root",
                str(self.root),
            ],
            capture_output=True,
            check=False,
            text=True,
        )
        self.assertEqual(completed.returncode, 0, completed.stderr)
        after = snapshot_tree(self.root)
        self.assertEqual(after, before)

    def test_office_input_fails_closed(self):
        (self.root / "brief.docx").write_bytes(b"not-a-real-office-file")
        import graphify.detect as graphify_detect

        original_detect = graphify_detect.detect

        def without_human_diagnostics(*args, **kwargs):
            corpus = original_detect(*args, **kwargs)
            corpus["skipped_sensitive"] = []
            return corpus

        with patch("graphify.detect.detect", side_effect=without_human_diagnostics):
            result = self.check()
        self.assertEqual(result["status"], "error")
        self.assertEqual(result["reason"], "conversion_required")

    def test_google_workspace_input_fails_closed(self):
        (self.root / "brief.gdoc").write_text("{}", encoding="utf-8")
        import graphify.detect as graphify_detect

        original_detect = graphify_detect.detect

        def without_human_diagnostics(*args, **kwargs):
            corpus = original_detect(*args, **kwargs)
            corpus["skipped_sensitive"] = []
            return corpus

        with patch("graphify.detect.detect", side_effect=without_human_diagnostics):
            result = self.check()
        self.assertEqual(result["status"], "error")
        self.assertEqual(result["reason"], "conversion_required")
        self.assertFalse((self.out / "converted").exists())

    def test_conversion_request_takes_priority_over_later_detection_failure(self):
        import graphify.detect as graphify_detect

        def request_conversion_then_fail(*_args, **_kwargs):
            graphify_detect.convert_office_file(
                self.root / "brief.docx",
                self.out / "converted",
            )
            raise RuntimeError("failure after conversion request")

        with patch(
            "graphify.detect.detect",
            side_effect=request_conversion_then_fail,
        ):
            result = self.check()
        self.assertEqual(result["status"], "error")
        self.assertEqual(result["reason"], "conversion_required")


class GraphifyStalenessErrorTests(unittest.TestCase):
    def test_missing_graph_is_error(self):
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "graphify-out").mkdir()
            result = checker.check(root)
        self.assertEqual(result["status"], "error")
        self.assertEqual(result["reason"], "missing_graph")

    def test_invalid_graph_is_error(self):
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            out = root / "graphify-out"
            out.mkdir()
            (out / "graph.json").write_text("{invalid", encoding="utf-8")
            (out / "manifest.json").write_text("{}", encoding="utf-8")
            result = checker.check(root)
        self.assertEqual(result["status"], "error")
        self.assertEqual(result["reason"], "invalid_graph")

    def test_non_utf8_graph_is_safe_error(self):
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            out = root / "graphify-out"
            out.mkdir()
            (out / "graph.json").write_bytes(b"\xff\xfe")
            (out / "manifest.json").write_text("{}", encoding="utf-8")
            exit_code, result = run_checker_main(root)
        self.assertEqual(exit_code, 2)
        self.assertEqual(result["status"], "error")
        self.assertEqual(result["reason"], "invalid_graph")

    def test_parseable_graph_without_required_arrays_is_error(self):
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            out = root / "graphify-out"
            out.mkdir()
            (out / "graph.json").write_text("{}", encoding="utf-8")
            (out / "manifest.json").write_text("{}", encoding="utf-8")
            exit_code, result = run_checker_main(root)
        self.assertEqual(exit_code, 2)
        self.assertEqual(result["status"], "error")
        self.assertEqual(result["reason"], "invalid_graph")

    def test_cache_inside_repository_is_error(self):
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            out = root / "graphify-out"
            out.mkdir()
            (out / "graph.json").write_text(
                '{"nodes": [], "links": []}', encoding="utf-8"
            )
            (out / "manifest.json").write_text("{}", encoding="utf-8")
            unsafe_cache = root / "unsafe-cache"
            with patch.object(checker, "_TEMP_CACHE_ROOT", unsafe_cache):
                exit_code, result = run_checker_main(root)
        self.assertEqual(exit_code, 2)
        self.assertEqual(result["status"], "error")
        self.assertEqual(result["reason"], "unsafe_temp_cache")

    def test_unsafe_system_temp_is_rejected_before_mkdtemp(self):
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            out = root / "graphify-out"
            out.mkdir()
            (out / "graph.json").write_text(
                '{"nodes": [], "links": []}', encoding="utf-8"
            )
            (out / "manifest.json").write_text("{}", encoding="utf-8")
            before = snapshot_tree(root)
            with (
                patch.object(checker, "_TEMP_CACHE_ROOT", None),
                patch.object(
                    checker.tempfile,
                    "gettempdir",
                    return_value=str(root),
                ),
                patch.object(checker.tempfile, "mkdtemp") as make_temp,
            ):
                exit_code, result = run_checker_main(root)
            after = snapshot_tree(root)
        self.assertEqual(exit_code, 2)
        self.assertEqual(result["status"], "error")
        self.assertEqual(result["reason"], "unsafe_temp_cache")
        make_temp.assert_not_called()
        self.assertEqual(after, before)

    def test_missing_manifest_is_error(self):
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            out = root / "graphify-out"
            out.mkdir()
            (out / "graph.json").write_text(
                '{"nodes": [], "links": []}', encoding="utf-8"
            )
            result = checker.check(root)
        self.assertEqual(result["status"], "error")
        self.assertEqual(result["reason"], "missing_manifest")

    def test_invalid_manifest_is_error(self):
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            out = root / "graphify-out"
            out.mkdir()
            (out / "graph.json").write_text(
                '{"nodes": [], "links": []}', encoding="utf-8"
            )
            manifest = out / "manifest.json"
            manifest.write_text("{invalid", encoding="utf-8")
            result = checker.check(root, manifest)
        self.assertEqual(result["status"], "error")
        self.assertEqual(result["reason"], "invalid_manifest")

    def test_non_utf8_manifest_is_safe_error(self):
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            out = root / "graphify-out"
            out.mkdir()
            (out / "graph.json").write_text(
                '{"nodes": [], "links": []}', encoding="utf-8"
            )
            manifest = out / "manifest.json"
            manifest.write_bytes(b"\xff\xfe")
            exit_code, result = run_checker_main(root)
        self.assertEqual(exit_code, 2)
        self.assertEqual(result["status"], "error")
        self.assertEqual(result["reason"], "invalid_manifest")

    @unittest.skipUnless(save_manifest is not None, "Graphify is required")
    def test_missing_converter_attribute_is_safe_error(self):
        import graphify.detect as graphify_detect

        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            out = root / "graphify-out"
            out.mkdir()
            (out / "graph.json").write_text(
                '{"nodes": [], "links": []}', encoding="utf-8"
            )
            source = root / "app.py"
            source.write_text("VALUE = 1\n", encoding="utf-8")
            manifest = out / "manifest.json"
            save_manifest({"code": [str(source)]}, str(manifest), root=root)
            original = graphify_detect.convert_office_file
            del graphify_detect.convert_office_file
            try:
                exit_code, result = run_checker_main(root)
            finally:
                graphify_detect.convert_office_file = original
        self.assertEqual(exit_code, 2)
        self.assertEqual(result["status"], "error")
        self.assertEqual(result["reason"], "graphify_unavailable")

    @unittest.skipUnless(save_manifest is not None, "Graphify is required")
    def test_incompatible_converter_attribute_is_safe_error(self):
        import graphify.detect as graphify_detect

        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            out = root / "graphify-out"
            out.mkdir()
            (out / "graph.json").write_text(
                '{"nodes": [], "links": []}', encoding="utf-8"
            )
            source = root / "app.py"
            source.write_text("VALUE = 1\n", encoding="utf-8")
            manifest = out / "manifest.json"
            save_manifest({"code": [str(source)]}, str(manifest), root=root)
            with patch.object(
                graphify_detect,
                "convert_google_workspace_file",
                None,
            ):
                exit_code, result = run_checker_main(root)
        self.assertEqual(exit_code, 2)
        self.assertEqual(result["status"], "error")
        self.assertEqual(result["reason"], "graphify_unavailable")

    @unittest.skipUnless(save_manifest is not None, "Graphify is required")
    def test_malformed_corpus_shapes_are_safe_errors(self):
        valid_manifest = {}
        cases = {
            "files is empty": {
                "files": {},
                "walk_errors": [],
            },
            "files is incomplete": {
                "files": {"code": []},
                "walk_errors": [],
            },
            "corpus is not a mapping": [],
            "files is missing": {"walk_errors": []},
            "files is not a mapping": {
                "files": [],
                "walk_errors": [],
            },
            "category is not text": {
                "files": {1: []},
                "walk_errors": [],
            },
            "paths are not a collection": {
                "files": {"code": "app.py"},
                "walk_errors": [],
            },
            "path is not text": {
                "files": {"code": [1]},
                "walk_errors": [],
            },
        }
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            out = root / "graphify-out"
            out.mkdir()
            (out / "graph.json").write_text(
                '{"nodes": [], "links": []}', encoding="utf-8"
            )
            manifest = out / "manifest.json"
            manifest.write_text("{}", encoding="utf-8")
            for label, corpus in cases.items():
                with self.subTest(label):
                    with (
                        patch(
                            "graphify.detect.detect",
                            return_value=corpus,
                        ),
                        patch(
                            "graphify.detect.load_manifest",
                            return_value=valid_manifest,
                        ),
                    ):
                        result = checker.check(root, manifest)
                    self.assertEqual(result["status"], "error")
                    self.assertEqual(result["reason"], "detection_failed")

    @unittest.skipUnless(save_manifest is not None, "Graphify is required")
    def test_malformed_loaded_manifest_shapes_are_safe_errors(self):
        valid_corpus = empty_corpus()
        cases = {
            "manifest is not a mapping": [],
            "manifest path is not text": {1: {}},
            "manifest entry is not a mapping": {"app.py": []},
        }
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            out = root / "graphify-out"
            out.mkdir()
            (out / "graph.json").write_text(
                '{"nodes": [], "links": []}', encoding="utf-8"
            )
            manifest = out / "manifest.json"
            manifest.write_text("{}", encoding="utf-8")
            for label, loaded_manifest in cases.items():
                with (
                    self.subTest(label),
                    patch(
                        "graphify.detect.detect",
                        return_value=valid_corpus,
                    ),
                    patch(
                        "graphify.detect.load_manifest",
                        return_value=loaded_manifest,
                    ),
                ):
                    result = checker.check(root, manifest)
                self.assertEqual(result["status"], "error")
                self.assertEqual(result["reason"], "detection_failed")

    @unittest.skipUnless(save_manifest is not None, "Graphify is required")
    def test_malformed_extension_constants_are_safe_errors(self):
        import graphify.detect as graphify_detect

        valid_corpus = empty_corpus()
        constants = (
            "CODE_EXTENSIONS",
            "DOC_EXTENSIONS",
            "PAPER_EXTENSIONS",
            "IMAGE_EXTENSIONS",
            "VIDEO_EXTENSIONS",
        )
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            out = root / "graphify-out"
            out.mkdir()
            (out / "graph.json").write_text(
                '{"nodes": [], "links": []}', encoding="utf-8"
            )
            manifest = out / "manifest.json"
            manifest.write_text("{}", encoding="utf-8")
            for name in constants:
                with (
                    self.subTest(name),
                    patch(
                        "graphify.detect.detect",
                        return_value=valid_corpus,
                    ),
                    patch(
                        "graphify.detect.load_manifest",
                        return_value={},
                    ),
                    patch.object(graphify_detect, name, None),
                ):
                    result = checker.check(root, manifest)
                self.assertEqual(result["status"], "error")
                self.assertEqual(result["reason"], "detection_failed")


if __name__ == "__main__":
    unittest.main()
