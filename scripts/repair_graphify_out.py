"""Repair unresolved Graphify import endpoints before building graph.json."""

from __future__ import annotations

import argparse
from copy import deepcopy
from collections import Counter
from dataclasses import dataclass
import json
from pathlib import Path
import re
from typing import Any


@dataclass
class RepairStats:
    internal_rewired: int = 0
    external_nodes_added: int = 0
    external_edges_preserved: int = 0


def module_aliases(
    nodes: list[dict[str, Any]], python_root_package: str
) -> dict[str, str]:
    """Map Python import-style module IDs to canonical Graphify file nodes."""
    aliases: dict[str, str] = {}
    for node in nodes:
        source = Path(str(node.get("source_file", "")))
        if (
            source.suffix.lower() != ".py"
            or node.get("label") != source.name
        ):
            continue
        parts = list(source.with_suffix("").parts)
        if parts and parts[0] == python_root_package:
            parts = parts[1:]
        if parts and parts[-1] == "__init__":
            parts.pop()
        if parts:
            aliases["_".join(parts).lower()] = str(node["id"])
    return aliases


def repair_dangling_imports(
    extraction: dict[str, Any], python_root_package: str
) -> tuple[dict[str, Any], RepairStats]:
    """Rewire internal module aliases and materialize external import nodes."""
    repaired = deepcopy(extraction)
    nodes = repaired.setdefault("nodes", [])
    edges = repaired.setdefault("edges", repaired.get("links", []))
    node_ids = {
        str(node["id"])
        for node in nodes
        if isinstance(node, dict) and node.get("id") is not None
    }
    aliases = module_aliases(nodes, python_root_package)
    stats = RepairStats()
    external_ids: set[str] = set()

    for edge in edges:
        if not isinstance(edge, dict):
            continue
        edge_had_external = False
        for endpoint_key in ("source", "target"):
            endpoint = edge.get(endpoint_key)
            if not isinstance(endpoint, str) or not endpoint:
                continue
            if endpoint in node_ids:
                continue
            canonical = aliases.get(endpoint)
            if canonical is not None:
                edge[endpoint_key] = canonical
                stats.internal_rewired += 1
                continue
            external_ids.add(endpoint)
            edge_had_external = True
        if edge_had_external:
            stats.external_edges_preserved += 1

    for external_id in sorted(external_ids):
        if external_id in node_ids:
            continue
        nodes.append(
            {
                "id": external_id,
                "label": external_id.replace("_", "."),
                "file_type": "concept",
                "source_file": "",
                "source_location": None,
                "_origin": "external_stub",
                "external": True,
                "verification": "external",
            }
        )
        node_ids.add(external_id)
        stats.external_nodes_added += 1

    return repaired, stats


def semantic_fragment_from_existing(
    existing_graph: dict[str, Any], ast_node_ids: set[str]
) -> dict[str, Any]:
    """Recover semantic nodes and their edges from a previously built graph."""
    semantic_nodes = [
        deepcopy(node)
        for node in existing_graph.get("nodes", [])
        if node.get("id") not in ast_node_ids
    ]
    semantic_ids = {str(node["id"]) for node in semantic_nodes}
    semantic_edges = []
    for raw_edge in existing_graph.get(
        "links", existing_graph.get("edges", [])
    ):
        source = raw_edge.get("_src", raw_edge.get("source"))
        target = raw_edge.get("_tgt", raw_edge.get("target"))
        if source not in semantic_ids and target not in semantic_ids:
            continue
        edge = {
            key: deepcopy(value)
            for key, value in raw_edge.items()
            if key not in {"source", "target", "_src", "_tgt"}
        }
        edge["source"] = source
        edge["target"] = target
        semantic_edges.append(edge)
    return {
        "nodes": semantic_nodes,
        "edges": semantic_edges,
        "hyperedges": deepcopy(existing_graph.get("hyperedges", [])),
        "input_tokens": 0,
        "output_tokens": 0,
    }


def sanitize_report_text(report: str, project_name: str) -> str:
    """Replace the machine-specific report title path with a project name."""
    return re.sub(
        r"^# Graph Report - .*?  \(",
        f"# Graph Report - {project_name}  (",
        report,
        count=1,
    )


def merge_ast_and_semantic(
    raw_ast: dict[str, Any],
    existing_graph: dict[str, Any],
    python_root_package: str,
) -> tuple[dict[str, Any], RepairStats]:
    """Combine fresh AST data with the previous graph's semantic fragment."""
    ast_node_ids = {
        str(node["id"])
        for node in raw_ast.get("nodes", [])
        if isinstance(node, dict) and node.get("id") is not None
    }
    semantic = semantic_fragment_from_existing(existing_graph, ast_node_ids)
    merged = deepcopy(raw_ast)
    merged["nodes"] = list(merged.get("nodes", [])) + semantic["nodes"]
    merged["edges"] = list(merged.get("edges", [])) + semantic["edges"]
    merged["hyperedges"] = semantic["hyperedges"]
    merged["input_tokens"] = semantic.get("input_tokens", 0)
    merged["output_tokens"] = semantic.get("output_tokens", 0)
    return repair_dangling_imports(merged, python_root_package)


def carry_forward_community_labels(
    existing_graph: dict[str, Any],
    old_labels: dict[str, str],
    communities: dict[int, list[str]],
) -> dict[int, str]:
    """Name new communities from the majority label of their old members."""
    node_labels = {}
    for node in existing_graph.get("nodes", []):
        old_community = node.get("community")
        label = old_labels.get(str(old_community))
        if node.get("id") is not None and label:
            node_labels[str(node["id"])] = label

    result = {}
    for community_id, members in communities.items():
        counts = Counter(
            node_labels[member] for member in members if member in node_labels
        )
        if counts:
            result[community_id] = sorted(
                counts.items(), key=lambda item: (-item[1], item[0])
            )[0][0]
        else:
            result[community_id] = "External Dependencies"
    return result


def rebuild_graph_outputs(
    *,
    raw_ast: dict[str, Any],
    existing_graph: dict[str, Any],
    old_labels: dict[str, str],
    output_dir: Path,
    root: Path,
    python_root_package: str,
    project_name: str,
) -> dict[str, Any]:
    """Repair an extraction and regenerate the portable Graphify deliverables."""
    from graphify.analyze import (
        god_nodes,
        suggest_questions,
        surprising_connections,
    )
    from graphify.build import build_from_json
    from graphify.cluster import cluster, score_all
    from graphify.detect import detect
    from graphify.diagnostics import diagnose_extraction
    from graphify.export import to_json
    from graphify.exporters.html import to_html
    from graphify.report import generate

    root = root.resolve()
    output_dir.mkdir(parents=True, exist_ok=True)
    repaired, repair_stats = merge_ast_and_semantic(
        raw_ast, existing_graph, python_root_package
    )
    diagnostic = diagnose_extraction(
        deepcopy(repaired), directed=False, root=root
    )
    if (
        diagnostic["missing_endpoint_edges"]
        or diagnostic["dangling_endpoint_edges"]
        or diagnostic["self_loop_edges"]
    ):
        raise RuntimeError(
            "Repaired extraction still has invalid endpoints: "
            f"missing={diagnostic['missing_endpoint_edges']} "
            f"dangling={diagnostic['dangling_endpoint_edges']} "
            f"self_loops={diagnostic['self_loop_edges']}"
        )

    repaired_path = output_dir / ".graphify_repaired_extract.json"
    repaired_path.write_text(
        json.dumps(repaired, indent=2, ensure_ascii=False), encoding="utf-8"
    )
    graph = build_from_json(deepcopy(repaired), root=root, directed=False)
    communities = cluster(graph)
    cohesion = score_all(graph, communities)
    labels = carry_forward_community_labels(
        existing_graph, old_labels, communities
    )
    gods = god_nodes(graph)
    surprises = surprising_connections(graph, communities)
    questions = suggest_questions(graph, communities, labels)
    tokens = {
        "input": repaired.get("input_tokens", 0),
        "output": repaired.get("output_tokens", 0),
    }
    detection = detect(root)

    graph_path = output_dir / "graph.json"
    if not to_json(graph, communities, str(graph_path)):
        raise RuntimeError(f"Graphify refused to overwrite {graph_path}")
    report = generate(
        graph,
        communities,
        cohesion,
        labels,
        gods,
        surprises,
        detection,
        tokens,
        project_name,
        suggested_questions=questions,
    )
    report = sanitize_report_text(
        report.replace(str(root), project_name), project_name
    )
    (output_dir / "GRAPH_REPORT.md").write_text(report, encoding="utf-8")
    (output_dir / ".graphify_labels.json").write_text(
        json.dumps(
            {str(key): value for key, value in labels.items()},
            indent=2,
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    to_html(
        graph,
        communities,
        str(output_dir / "graph.html"),
        community_labels=labels,
    )
    return {
        "repair": repair_stats,
        "diagnostic": diagnostic,
        "nodes": graph.number_of_nodes(),
        "edges": graph.number_of_edges(),
        "communities": len(communities),
    }


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Repair Graphify dangling imports and rebuild artifacts."
    )
    parser.add_argument("--raw-ast", type=Path, required=True)
    parser.add_argument("--existing-graph", type=Path, required=True)
    parser.add_argument("--labels", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--root", type=Path, default=Path("."))
    parser.add_argument("--python-root-package", default="recipe_bot")
    parser.add_argument("--project-name", default="FoodBot")
    args = parser.parse_args()

    raw_ast = json.loads(args.raw_ast.read_text(encoding="utf-8"))
    existing_graph = json.loads(
        args.existing_graph.read_text(encoding="utf-8")
    )
    old_labels = json.loads(args.labels.read_text(encoding="utf-8"))
    result = rebuild_graph_outputs(
        raw_ast=raw_ast,
        existing_graph=existing_graph,
        old_labels=old_labels,
        output_dir=args.output_dir,
        root=args.root,
        python_root_package=args.python_root_package,
        project_name=args.project_name,
    )
    stats = result["repair"]
    diagnostic = result["diagnostic"]
    print(
        f"Repaired: {stats.internal_rewired} internal endpoints, "
        f"{stats.external_nodes_added} external nodes, "
        f"{stats.external_edges_preserved} external edges"
    )
    print(
        f"Graph: {result['nodes']} nodes, {result['edges']} edges, "
        f"{result['communities']} communities"
    )
    print(
        "Integrity: "
        f"missing={diagnostic['missing_endpoint_edges']} "
        f"dangling={diagnostic['dangling_endpoint_edges']} "
        f"self_loops={diagnostic['self_loop_edges']}"
    )


if __name__ == "__main__":
    main()
