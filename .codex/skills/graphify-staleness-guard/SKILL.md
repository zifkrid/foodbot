---
name: graphify-staleness-guard
description: Check whether an existing graphify-out knowledge graph is stale after project files change or before Codex finishes or commits work. Use in FoodBot whenever graphify-out/graph.json exists and project files were modified; warn and offer a rebuild, but never rebuild automatically.
---

# Graphify staleness guard

Run the bundled checker with the interpreter recorded in
`graphify-out/.graphify_python`. Interpret its structured JSON result according
to this skill. Never start `graphify --watch`.
