import copy
import json
import unittest
from tempfile import TemporaryDirectory
from pathlib import Path

try:
    from graphify.diagnostics import diagnose_extraction
except ModuleNotFoundError:
    diagnose_extraction = None

from scripts.repair_graphify_out import (
    carry_forward_community_labels,
    merge_ast_and_semantic,
    rebuild_graph_outputs,
    repair_dangling_imports,
    sanitize_report_text,
    semantic_fragment_from_existing,
)


class RepairDanglingImportsTests(unittest.TestCase):
    def test_internal_import_is_rewired_to_canonical_file_node(self):
        extraction = {
            "nodes": [
                {
                    "id": "recipe_bot_app_config",
                    "label": "config.py",
                    "file_type": "code",
                    "source_file": "recipe_bot/app/config.py",
                },
                {
                    "id": "recipe_bot_app_main",
                    "label": "main.py",
                    "file_type": "code",
                    "source_file": "recipe_bot/app/main.py",
                },
            ],
            "edges": [
                {
                    "source": "recipe_bot_app_main",
                    "target": "app_config",
                    "relation": "imports_from",
                }
            ],
        }

        repaired, stats = repair_dangling_imports(extraction, "recipe_bot")

        self.assertEqual(
            repaired["edges"][0]["target"], "recipe_bot_app_config"
        )
        self.assertEqual(stats.internal_rewired, 1)
        self.assertEqual(stats.external_nodes_added, 0)

    def test_external_import_gets_one_reusable_stub_node(self):
        extraction = {
            "nodes": [
                {
                    "id": "recipe_bot_a",
                    "label": "a.py",
                    "file_type": "code",
                    "source_file": "recipe_bot/a.py",
                },
                {
                    "id": "recipe_bot_b",
                    "label": "b.py",
                    "file_type": "code",
                    "source_file": "recipe_bot/b.py",
                },
            ],
            "edges": [
                {
                    "source": "recipe_bot_a",
                    "target": "pathlib",
                    "relation": "imports_from",
                },
                {
                    "source": "recipe_bot_b",
                    "target": "pathlib",
                    "relation": "imports_from",
                },
            ],
        }

        repaired, stats = repair_dangling_imports(extraction, "recipe_bot")

        self.assertEqual(
            [node["id"] for node in repaired["nodes"]].count("pathlib"), 1
        )
        self.assertEqual(stats.external_nodes_added, 1)
        self.assertEqual(stats.external_edges_preserved, 2)
        pathlib = next(
            node for node in repaired["nodes"] if node["id"] == "pathlib"
        )
        self.assertTrue(pathlib["external"])
        self.assertEqual(pathlib["source_file"], "")

    def test_repair_is_idempotent(self):
        extraction = {
            "nodes": [
                {
                    "id": "recipe_bot_a",
                    "label": "a.py",
                    "file_type": "code",
                    "source_file": "recipe_bot/a.py",
                }
            ],
            "edges": [
                {
                    "source": "recipe_bot_a",
                    "target": "pathlib",
                    "relation": "imports_from",
                }
            ],
        }

        first, _ = repair_dangling_imports(extraction, "recipe_bot")
        second, stats = repair_dangling_imports(first, "recipe_bot")

        self.assertEqual(first, second)
        self.assertEqual(stats.internal_rewired, 0)
        self.assertEqual(stats.external_nodes_added, 0)
        self.assertEqual(stats.external_edges_preserved, 0)

    @unittest.skipUnless(
        diagnose_extraction is not None
        and Path("graphify-out/.diagnostic_ast.json").exists(),
        "local Graphify installation and diagnostic extraction are required",
    )
    def test_foodbot_raw_extraction_has_no_dangling_endpoints_after_repair(self):
        raw_path = Path("graphify-out/.diagnostic_ast.json")
        self.assertTrue(raw_path.exists(), "diagnostic AST fixture is required")
        raw = json.loads(raw_path.read_text(encoding="utf-8"))
        before = diagnose_extraction(copy.deepcopy(raw), directed=False, root=".")
        self.assertEqual(before["dangling_endpoint_edges"], 146)

        repaired, stats = repair_dangling_imports(raw, "recipe_bot")
        after = diagnose_extraction(
            copy.deepcopy(repaired), directed=False, root="."
        )

        self.assertEqual(stats.internal_rewired, 66)
        self.assertEqual(stats.external_nodes_added, 32)
        self.assertEqual(stats.external_edges_preserved, 80)
        self.assertEqual(after["missing_endpoint_edges"], 0)
        self.assertEqual(after["dangling_endpoint_edges"], 0)
        self.assertEqual(after["self_loop_edges"], 0)

    def test_committed_graph_has_no_dangling_endpoints(self):
        graph = json.loads(
            Path("graphify-out/graph.json").read_text(encoding="utf-8")
        )
        node_ids = {node["id"] for node in graph["nodes"]}
        dangling = [
            link
            for link in graph["links"]
            if link["source"] not in node_ids or link["target"] not in node_ids
        ]

        self.assertEqual(dangling, [])

    def test_semantic_fragment_keeps_non_ast_nodes_and_restores_direction(self):
        existing = {
            "nodes": [
                {"id": "ast_node", "_origin": "ast", "label": "AST"},
                {"id": "semantic_node", "file_type": "concept", "label": "Concept"},
            ],
            "links": [
                {
                    "source": "semantic_node",
                    "target": "ast_node",
                    "_src": "ast_node",
                    "_tgt": "semantic_node",
                    "relation": "conceptually_related_to",
                },
                {
                    "source": "ast_node",
                    "target": "other_ast_node",
                    "relation": "calls",
                },
            ],
            "hyperedges": [{"id": "flow", "nodes": ["semantic_node", "ast_node"]}],
        }

        fragment = semantic_fragment_from_existing(existing, {"ast_node", "other_ast_node"})

        self.assertEqual(
            [node["id"] for node in fragment["nodes"]], ["semantic_node"]
        )
        self.assertEqual(len(fragment["edges"]), 1)
        self.assertEqual(fragment["edges"][0]["source"], "ast_node")
        self.assertEqual(fragment["edges"][0]["target"], "semantic_node")
        self.assertNotIn("_src", fragment["edges"][0])
        self.assertNotIn("_tgt", fragment["edges"][0])
        self.assertEqual(fragment["hyperedges"][0]["id"], "flow")

    def test_report_title_is_portable(self):
        report = (
            "# Graph Report - C:\\Users\\name\\project  (2026-07-19)\n"
            "\n## Summary\nPortable content\n"
        )

        sanitized = sanitize_report_text(report, "FoodBot")

        self.assertTrue(sanitized.startswith("# Graph Report - FoodBot  ("))
        self.assertNotIn("C:\\Users\\", sanitized)

    def test_merge_ast_and_semantic_repairs_combined_extraction(self):
        raw_ast = {
            "nodes": [
                {
                    "id": "recipe_bot_app_config",
                    "label": "config.py",
                    "file_type": "code",
                    "source_file": "recipe_bot/app/config.py",
                    "_origin": "ast",
                },
                {
                    "id": "recipe_bot_app_main",
                    "label": "main.py",
                    "file_type": "code",
                    "source_file": "recipe_bot/app/main.py",
                    "_origin": "ast",
                },
            ],
            "edges": [
                {
                    "source": "recipe_bot_app_main",
                    "target": "app_config",
                    "relation": "imports_from",
                }
            ],
        }
        existing = {
            "nodes": raw_ast["nodes"]
            + [
                {
                    "id": "deployment_concept",
                    "label": "Deployment",
                    "file_type": "concept",
                    "source_file": "docs/deployment.md",
                    "community": 7,
                }
            ],
            "links": [
                {
                    "source": "deployment_concept",
                    "target": "recipe_bot_app_main",
                    "_src": "deployment_concept",
                    "_tgt": "recipe_bot_app_main",
                    "relation": "references",
                }
            ],
            "hyperedges": [],
        }

        merged, stats = merge_ast_and_semantic(
            raw_ast, existing, "recipe_bot"
        )

        self.assertEqual(len(merged["nodes"]), 3)
        self.assertEqual(len(merged["edges"]), 2)
        self.assertEqual(
            merged["edges"][0]["target"], "recipe_bot_app_config"
        )
        self.assertEqual(stats.internal_rewired, 1)

    def test_community_labels_follow_majority_of_existing_members(self):
        existing = {
            "nodes": [
                {"id": "a", "community": 2},
                {"id": "b", "community": 2},
                {"id": "c", "community": 9},
            ]
        }
        old_labels = {"2": "Recipe Workflow", "9": "Security"}
        communities = {0: ["a", "b", "external"], 1: ["c"]}

        labels = carry_forward_community_labels(
            existing, old_labels, communities
        )

        self.assertEqual(labels[0], "Recipe Workflow")
        self.assertEqual(labels[1], "Security")

    @unittest.skipUnless(
        diagnose_extraction is not None,
        "local Graphify installation is required",
    )
    def test_rebuild_writes_valid_portable_outputs(self):
        raw_ast = {
            "nodes": [
                {
                    "id": "recipe_bot_app_config",
                    "label": "config.py",
                    "file_type": "code",
                    "source_file": "recipe_bot/app/config.py",
                    "source_location": "L1",
                    "_origin": "ast",
                },
                {
                    "id": "recipe_bot_app_main",
                    "label": "main.py",
                    "file_type": "code",
                    "source_file": "recipe_bot/app/main.py",
                    "source_location": "L1",
                    "_origin": "ast",
                },
            ],
            "edges": [
                {
                    "source": "recipe_bot_app_main",
                    "target": "app_config",
                    "relation": "imports_from",
                    "confidence": "EXTRACTED",
                    "confidence_score": 1.0,
                    "source_file": "recipe_bot/app/main.py",
                    "source_location": "L1",
                    "weight": 1.0,
                },
                {
                    "source": "recipe_bot_app_main",
                    "target": "pathlib",
                    "relation": "imports_from",
                    "confidence": "EXTRACTED",
                    "confidence_score": 1.0,
                    "source_file": "recipe_bot/app/main.py",
                    "source_location": "L2",
                    "weight": 1.0,
                },
            ],
            "hyperedges": [],
        }
        existing = {
            "nodes": [
                dict(raw_ast["nodes"][0], community=0),
                dict(raw_ast["nodes"][1], community=0),
                {
                    "id": "deployment",
                    "label": "Deployment",
                    "file_type": "concept",
                    "source_file": "docs/deployment.md",
                    "community": 1,
                },
            ],
            "links": [
                {
                    "source": "deployment",
                    "target": "recipe_bot_app_main",
                    "_src": "deployment",
                    "_tgt": "recipe_bot_app_main",
                    "relation": "references",
                    "confidence": "EXTRACTED",
                    "confidence_score": 1.0,
                    "source_file": "docs/deployment.md",
                    "source_location": None,
                    "weight": 1.0,
                }
            ],
            "hyperedges": [],
        }

        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "recipe_bot/app").mkdir(parents=True)
            (root / "recipe_bot/app/main.py").write_text(
                "from app import config\nfrom pathlib import Path\n",
                encoding="utf-8",
            )
            output = root / "graphify-out"
            result = rebuild_graph_outputs(
                raw_ast=raw_ast,
                existing_graph=existing,
                old_labels={"0": "Application", "1": "Deployment"},
                output_dir=output,
                root=root,
                python_root_package="recipe_bot",
                project_name="FoodBotTest",
            )

            graph = json.loads(
                (output / "graph.json").read_text(encoding="utf-8")
            )
            node_ids = {node["id"] for node in graph["nodes"]}
            self.assertTrue(
                all(
                    link["source"] in node_ids and link["target"] in node_ids
                    for link in graph["links"]
                )
            )
            self.assertEqual(result["diagnostic"]["dangling_endpoint_edges"], 0)
            self.assertEqual(result["repair"].external_nodes_added, 1)
            self.assertTrue((output / "graph.html").exists())
            report = (output / "GRAPH_REPORT.md").read_text(encoding="utf-8")
            self.assertIn("# Graph Report - FoodBotTest", report)
            self.assertNotIn(str(root), report)


if __name__ == "__main__":
    unittest.main()
