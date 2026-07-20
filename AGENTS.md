# Project agent instructions

## Graphify freshness

Run this guard only inside an active Codex task. Outside an active Codex task,
do not run it.

When you modify relevant project files, use the project-local
`graphify-staleness-guard` skill:

- after modifying the files;
- before reporting completion;
- before creating a commit;
- even when the project graph is absent.

The guard owns missing-graph handling.

- If the guard reports `fresh`, continue silently.
- If it reports `stale`, warn with aggregate counts and ask whether to rebuild.
- If it reports `error`, say freshness could not be established and offer a
  full Graphify setup or rebuild.
- Never rebuild without explicit user approval.
- Never start `graphify --watch`.
