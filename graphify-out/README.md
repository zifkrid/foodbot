# FoodBot knowledge graph

This directory contains the portable outputs of the FoodBot Graphify build:

- `graph.html` — interactive graph viewer;
- `graph.json` — machine-readable graph;
- `GRAPH_REPORT.md` — generated architecture report;
- `.graphify_labels.json` — community labels;
- `manifest.json` and `cost.json` — extraction metadata.

Local environments, caches, machine-specific pointers, diagnostic scripts, and
intermediate extraction files are intentionally ignored by the directory-local
`.gitignore`.

## Repair and rebuild

From the repository root, after producing a fresh raw AST extraction:

```powershell
& 'graphify-out\.venv\Scripts\python.exe' scripts\repair_graphify_out.py `
  --raw-ast graphify-out\.graphify_ast.json `
  --existing-graph graphify-out\graph.json `
  --labels graphify-out\.graphify_labels.json `
  --output-dir graphify-out `
  --root . `
  --python-root-package recipe_bot `
  --project-name FoodBot
```

The repair step maps internal import aliases to canonical project nodes and
adds explicit external dependency nodes, then rejects any extraction that
still contains missing endpoints, dangling edges, or self-loops.
