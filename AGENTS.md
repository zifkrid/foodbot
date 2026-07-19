# Project agent instructions

## Graphify freshness

Run this guard only inside an active Codex task. Outside an active Codex task,
do not run it.

When `graphify-out/graph.json` exists and you modify project files, use the
project-local `graphify-staleness-guard` skill after modifying the files,
before reporting completion, and before creating a commit.

- If the guard reports `fresh`, continue silently.
- If it reports `stale`, warn with aggregate counts and ask whether to rebuild.
- If it reports `error`, say freshness could not be established and offer a
  full Graphify setup or rebuild.
- Never rebuild without explicit user approval.
- Never start `graphify --watch`.
