---
name: graphify-staleness-guard
description: Use when working in FoodBot after project files change or before Codex finishes or commits work, including when the project graph may be absent.
---

# Graphify staleness guard

Run this guard only inside an active Codex task. Outside an active Codex task,
do not run it.

## Resolve inputs

1. Resolve the repository root with `git rev-parse --show-toplevel`. If the
   command fails or returns an empty path, treat the result as `error` with safe
   reason `root_unavailable`.
2. Build every project path from the resolved root:

   ```powershell
   $graph = Join-Path $root 'graphify-out\graph.json'
   $pointer = Join-Path $root 'graphify-out\.graphify_python'
   $checker = Join-Path $root '.codex\skills\graphify-staleness-guard\scripts\check_staleness.py'
   ```

3. If `$graph` is absent, classify the result as `error` with safe reason
   `missing_graph`. Explain that the project graph is absent and offer an
   initial Graphify setup or build. Do not continue to interpreter discovery.
4. Read the interpreter path from `$pointer`. Treat an unreadable interpreter pointer,
   a missing pointer, an empty pointer, or a missing interpreter as `error` with
   safe reason `interpreter_unavailable`.

## Run and parse the checker

Invoke the checker without bytecode writes and capture stdout and the process
exit code separately:

```powershell
& $python -B $checker --root $root
```

Parse stdout as exactly one JSON object before classifying the result. Apply
this contract:

- exit code `0` accepts only valid JSON with status `fresh` or `stale`;
- exit code `2` accepts only valid JSON with `status: "error"`; preserve its safe `reason`;
- any other nonzero exit is a checker execution failure and becomes `error`
  with safe reason `checker_failed`;
- malformed stdout, missing stdout, a non-object value, a missing status, an
  unknown status, or a status/exit-code mismatch becomes `error` with safe
  reason `invalid_checker_output`.

For `fresh` or `stale`, require a totals object containing exactly `modified`, `added`, and `deleted`.
Each value must be a non-negative JSON integer. Booleans are not integers. A
missing, extra, negative, or non-integer total becomes `error` with safe reason
`invalid_checker_output`.

The checker-safe reasons are `missing_graph`, `invalid_graph`,
`missing_manifest`, `invalid_manifest`, `graphify_unavailable`,
`unsafe_temp_cache`, `detection_failed`, and `conversion_required`. Treat an
unrecognized checker reason as `invalid_checker_output`.
Treat each condition as `error`; never infer `fresh`.

## Status handling

- For `fresh`, say nothing unless the user explicitly asked for graph status.
- For `stale`, use the totals to say:

  > Граф устарел: изменено N, добавлено N, удалено N файлов. Пересобрать граф сейчас?

  Wait for the user's answer. Never rebuild without explicit user approval.
- For `error`, name only the safe reason code and never include raw checker
  output, exceptions, or paths. Explain that freshness could not be
  established. For `missing_graph`, say the project graph is absent and offer
  an initial Graphify setup or build. For other errors, offer a full Graphify
  setup or rebuild.

If the user approves a build or rebuild, invoke the existing `graphify` skill
and run its integrity checks afterward. Never start `graphify --watch`.

Do not print individual changed paths, absolute paths, skipped-sensitive file
names, stack traces, or raw exception text.
