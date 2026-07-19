# Graphify Dangling Links and Safe Artifacts Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Eliminate every dangling import endpoint from the FoodBot Graphify extraction and make `graphify-out/` safe to add with a normal `git add graphify-out`.

**Architecture:** A small repository script repairs raw Graphify extraction data before the NetworkX build. Internal Python module aliases are re-pointed to canonical file nodes; unresolved standard-library and third-party imports become explicit external concept nodes. The repaired graph is rebuilt and its report/HTML are regenerated, while a directory-local `.gitignore` exposes only portable deliverables.

**Tech Stack:** Python 3.11+, Graphify/NetworkX, `unittest`, Git ignore rules.

## Global Constraints

- Preserve every import edge; do not hide the warning by deleting edges.
- Do not invent relationships: only existing raw extraction edges may be rewired.
- All committed paths and report content must be portable and contain no `C:\Users\...` paths.
- `graphify-out/.venv`, caches, interpreter pointers, diagnostic files, and temporary extraction files must remain ignored.
- The final raw extraction integrity check must report zero missing endpoints, zero dangling endpoints, and zero self-loops.

---

### Task 1: Repair behavior tests

**Files:**
- Create: `tests/test_graphify_out_repair.py`
- Test: `tests/test_graphify_out_repair.py`

**Interfaces:**
- Consumes: `repair_dangling_imports(extraction, python_root_package)`
- Produces: regression coverage for internal aliases, external stubs, and idempotence.

- [ ] **Step 1: Write the failing tests**

```python
from scripts.repair_graphify_out import repair_dangling_imports


def test_internal_import_is_rewired_to_canonical_file_node():
    extraction = {
        "nodes": [{
            "id": "recipe_bot_app_config",
            "label": "config.py",
            "file_type": "code",
            "source_file": "recipe_bot/app/config.py",
        }, {
            "id": "recipe_bot_app_main",
            "label": "main.py",
            "file_type": "code",
            "source_file": "recipe_bot/app/main.py",
        }],
        "edges": [{
            "source": "recipe_bot_app_main",
            "target": "app_config",
            "relation": "imports_from",
        }],
    }

    repaired, stats = repair_dangling_imports(extraction, "recipe_bot")

    assert repaired["edges"][0]["target"] == "recipe_bot_app_config"
    assert stats.internal_rewired == 1
    assert stats.external_nodes_added == 0


def test_external_import_gets_one_reusable_stub_node():
    extraction = {
        "nodes": [
            {"id": "a", "label": "a.py", "file_type": "code", "source_file": "recipe_bot/a.py"},
            {"id": "b", "label": "b.py", "file_type": "code", "source_file": "recipe_bot/b.py"},
        ],
        "edges": [
            {"source": "a", "target": "pathlib", "relation": "imports_from"},
            {"source": "b", "target": "pathlib", "relation": "imports_from"},
        ],
    }

    repaired, stats = repair_dangling_imports(extraction, "recipe_bot")

    assert [node["id"] for node in repaired["nodes"]].count("pathlib") == 1
    assert stats.external_nodes_added == 1
    assert stats.external_edges_preserved == 2
```

- [ ] **Step 2: Run tests to verify RED**

Run:

```powershell
graphify-out\.venv\Scripts\python.exe -m unittest discover -s tests -p "test_graphify_out_repair.py" -v
```

Expected: import failure because `scripts.repair_graphify_out` does not exist.

### Task 2: Minimal extraction repair

**Files:**
- Create: `scripts/__init__.py`
- Create: `scripts/repair_graphify_out.py`
- Modify: `tests/test_graphify_out_repair.py`

**Interfaces:**
- Produces: `RepairStats`, `module_aliases(nodes, python_root_package)`, `repair_dangling_imports(extraction, python_root_package)`, and a CLI that rebuilds `graphify-out/`.
- Consumes: raw AST JSON, existing `graph.json`, existing community labels.

- [ ] **Step 1: Implement internal alias derivation**

```python
def module_aliases(nodes, python_root_package):
    aliases = {}
    for node in nodes:
        source = Path(node.get("source_file", ""))
        if source.suffix != ".py" or node.get("label") != source.name:
            continue
        parts = list(source.with_suffix("").parts)
        if parts and parts[0] == python_root_package:
            parts = parts[1:]
        if parts and parts[-1] == "__init__":
            parts.pop()
        if parts:
            aliases["_".join(parts).lower()] = node["id"]
    return aliases
```

- [ ] **Step 2: Implement dangling endpoint repair**

```python
for edge in repaired["edges"]:
    for endpoint in ("source", "target"):
        value = edge.get(endpoint)
        if value in node_ids:
            continue
        if value in aliases:
            edge[endpoint] = aliases[value]
            stats.internal_rewired += 1
        else:
            external_ids.add(value)
```

Each external ID is added once with `file_type="concept"`, `external=True`, `_origin="external_stub"`, and an empty portable `source_file`.

- [ ] **Step 3: Run tests to verify GREEN**

Run:

```powershell
graphify-out\.venv\Scripts\python.exe -m unittest discover -s tests -p "test_graphify_out_repair.py" -v
```

Expected: all repair tests pass.

### Task 3: Rebuild and integrity validation

**Files:**
- Modify: `graphify-out/graph.json`
- Modify: `graphify-out/GRAPH_REPORT.md`
- Modify: `graphify-out/graph.html`
- Modify: `graphify-out/.graphify_labels.json`

**Interfaces:**
- Consumes: `graphify-out/.diagnostic_ast.json`, previous `graph.json`, previous labels.
- Produces: rebuilt graph with explicit external dependencies and no dangling endpoints.

- [ ] **Step 1: Add a corpus-level failing integrity test**

The test loads `.diagnostic_ast.json`, runs `diagnose_extraction`, and asserts the unrepaired fixture has `dangling_endpoint_edges == 146`.

- [ ] **Step 2: Verify the corpus test fails against unrepaired data**

Expected: the zero-dangling assertion fails with `146`.

- [ ] **Step 3: Run the repair CLI**

```powershell
graphify-out\.venv\Scripts\python.exe scripts\repair_graphify_out.py `
  --raw-ast graphify-out\.diagnostic_ast.json `
  --existing-graph graphify-out\graph.json `
  --labels graphify-out\.graphify_labels.json `
  --output-dir graphify-out `
  --python-root-package recipe_bot
```

- [ ] **Step 4: Verify integrity**

Expected:

```text
missing_endpoint_edges: 0
dangling_endpoint_edges: 0
self_loop_edges: 0
```

### Task 4: Git-safe artifact boundary

**Files:**
- Create: `graphify-out/.gitignore`
- Create: `graphify-out/.gitattributes`
- Create: `graphify-out/README.md`
- Modify: `graphify-out/GRAPH_REPORT.md`

**Interfaces:**
- Produces: a whitelist of portable graph artifacts.

- [ ] **Step 1: Add failing packaging assertions**

```python
assert ".venv/" not in git_dry_run_paths
assert "cache/" not in git_dry_run_paths
assert ".graphify_python" not in git_dry_run_paths
assert "graph.json" in git_dry_run_paths
assert "graph.html" in git_dry_run_paths
assert "GRAPH_REPORT.md" in git_dry_run_paths
```

- [ ] **Step 2: Add directory-local ignore rules**

```gitignore
*
!.gitignore
!.gitattributes
!.graphify_labels.json
!README.md
!GRAPH_REPORT.md
!cost.json
!graph.html
!graph.json
!manifest.json
```

- [ ] **Step 3: Mark generated assets**

```gitattributes
graph.html linguist-generated=true
graph.json linguist-generated=true
manifest.json linguist-generated=true
```

- [ ] **Step 4: Sanitize the report title**

Replace the absolute workspace path with `FoodBot` and assert that no commit candidate contains `C:\Users\`.

### Task 5: Final verification

**Files:**
- Verify: all files above

**Interfaces:**
- Produces: evidence that the graph is valid and safe to stage.

- [ ] **Step 1: Run unit and corpus tests**

```powershell
graphify-out\.venv\Scripts\python.exe -m unittest discover -s tests -p "test_graphify_out_repair.py" -v
```

- [ ] **Step 2: Run a live graph query**

```powershell
graphify-out\.venv\Scripts\graphify.exe query "How does ingredient normalization connect to shopping list generation?" --budget 300
```

- [ ] **Step 3: Verify the Git boundary**

```powershell
git add --dry-run graphify-out
git check-ignore -v graphify-out/.venv graphify-out/cache graphify-out/.graphify_python graphify-out/.graphify_root
```

- [ ] **Step 4: Scan commit candidates**

Confirm that no candidate contains absolute home paths or credential-shaped values and that every JSON file parses successfully.
