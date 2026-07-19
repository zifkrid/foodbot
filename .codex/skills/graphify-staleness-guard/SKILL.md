---
name: graphify-staleness-guard
description: Check whether an existing graphify-out knowledge graph is stale after project files change or before Codex finishes or commits work. Use in FoodBot whenever graphify-out/graph.json exists and project files were modified; warn and offer a rebuild, but never rebuild automatically.
---

# Graphify staleness guard

Run this guard only inside an active Codex task. Outside an active Codex task,
do not run it.

1. Resolve the repository root with `git rev-parse --show-toplevel`.
2. If `graphify-out/graph.json` does not exist, stop silently.
3. Read the interpreter path from `graphify-out/.graphify_python`.
4. Treat a missing or unreadable interpreter pointer, or a missing interpreter,
   as `error` with safe reason `interpreter_unavailable`.
5. Run:

   ```powershell
   & $python .codex\skills\graphify-staleness-guard\scripts\check_staleness.py `
     --root $root
   ```

6. Treat a checker execution failure, malformed stdout, a missing status, or
   an unknown status as `error`. Use safe reason `checker_failed` for an
   execution failure and `invalid_checker_output` for malformed or unknown
   output. Treat each condition as `error`; never infer `fresh`.
7. Otherwise, parse the single JSON object from stdout.

## Status handling

- For `fresh`, say nothing unless the user explicitly asked for graph status.
- For `stale`, use the totals to say:

  > Граф устарел: изменено N, добавлено N, удалено N файлов. Пересобрать граф сейчас?

  Wait for the user's answer. Never rebuild without explicit user approval.
- For `error`, name only the safe reason code, explain that freshness could
  not be established, and offer a full Graphify setup or rebuild.

If the user approves a rebuild, invoke the existing `graphify` skill and run
its integrity checks afterward. Never start `graphify --watch`.

Do not print individual changed paths, absolute paths, or skipped-sensitive
file names.
