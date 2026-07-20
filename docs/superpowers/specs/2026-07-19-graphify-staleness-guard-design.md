# Graphify Staleness Guard — Design

## Context

FoodBot stores a generated knowledge graph in `graphify-out/`. The native
Graphify watcher is unsuitable for the project because a wave of filesystem
events can cause repeated no-op rebuild checks. The project needs an
agent-driven guard with no background process.

## Goal

After Codex changes supported project files, and before it finishes or commits
the task, detect whether the checked-in graph is stale. If it is stale, warn the
user and offer to rebuild it. Never rebuild without user approval.

## Non-goals

- Monitor files while Codex is inactive.
- Run a daemon, watcher, scheduled task, or Git hook.
- Replace the Graphify extraction or rebuild pipeline.
- Infer graph freshness from timestamps alone.

## Selected approach

Use Graphify's manifest-backed content hashing while deliberately bypassing
the timestamp fast path in `detect_incremental`. The guard calls
`graphify.detect.detect(root, gitignore=True, cache_root=<temporary>,
google_workspace=True)` to obtain Graphify's supported corpus, categories,
ignore behavior, and sensitive-file exclusions without writing its stat cache
into the repository.
It loads portable entries with `graphify.detect.load_manifest(..., root=root)`,
computes an MD5 digest for every directly readable current corpus file, and
compares that digest with the manifest's `ast_hash` regardless of `mtime`.

Office and Google Workspace conversion are blocked structurally during the
check because Graphify may reuse or rewrite converted sidecars based on
timestamps. The checker temporarily replaces both conversion functions with a
write-free blocker, enables Google Workspace classification, and records
whether either function was requested. It restores both functions in a
`finally` block. A conversion request returns `error` with reason
`conversion_required`; detection never infers this state from human-readable
diagnostic text and never reports such a corpus as `fresh`.

## Components

### Project skill

Create `.codex/skills/graphify-staleness-guard/` with:

- `SKILL.md` containing trigger conditions and the warning workflow;
- `agents/openai.yaml` containing UI metadata;
- `scripts/check_staleness.py` containing the deterministic check.

The skill must trigger when Codex has modified relevant project files and when
Codex is about to finish or commit such work, whether or not the project graph
currently exists.

### Project instruction

Create a root `AGENTS.md` instruction requiring Codex to run the guard:

1. after modifying supported project files;
2. before reporting completion;
3. before creating a commit.

The instruction has no graph-exists precondition. The guard itself handles an
absent graph as a fail-closed error and offers an initial build.

### Staleness checker

`check_staleness.py` accepts a repository root and returns structured JSON.
The skill resolves the repository root first, builds every graph, interpreter
pointer, and checker path from that root, and fails closed with
`root_unavailable` if root resolution fails. It resolves the Graphify
interpreter from `graphify-out/.graphify_python` and invokes the checker with
that interpreter using Python's `-B` option. The checker verifies that the
Graphify package is importable before scanning.

Statuses:

- `fresh`: no new, modified, or deleted corpus inputs;
- `stale`: one or more inputs differ from the manifest;
- `error`: the graph, manifest, interpreter, or Graphify installation is
  missing or unreadable, or the check cannot safely establish freshness.

A parseable graph is valid only when its root is an object and both `nodes` and
`links` are arrays. A missing graph returns `missing_graph`; it is never a
silent no-op.

The checker normalizes current corpus paths and loaded manifest paths to the
same absolute, case-normalized form. A current path absent from the manifest is
`added`. A current path is `modified` when its manifest `ast_hash` (or legacy
`hash`) is missing or differs from the freshly computed MD5 digest. The digest
is always computed, even when the current and stored `mtime` values match.

A manifest path absent from the current corpus is `deleted` only when it no
longer exists on disk. If the path still exists but current ignore rules
exclude it, the checker does not report it as deleted.

For `stale`, output only counts grouped by Graphify category and change type.
Do not print sensitive or absolute file paths.

For `error`, output a concise safe reason code. Do not silently treat an error
as a fresh graph.

## Interaction

When the status is `stale`, Codex says:

> Граф устарел: изменено N, добавлено N, удалено N файлов. Пересобрать граф сейчас?

Codex waits for approval. A negative answer leaves the graph unchanged and
reports the outstanding stale state. A positive answer hands control to the
existing `graphify` skill and verifies graph integrity after rebuilding.

When the status is `fresh`, the guard remains silent unless the user explicitly
asks for graph status.

When the status is `error`, Codex explains that freshness could not be
established. For `missing_graph`, it explains that the project graph is absent
and offers an initial Graphify setup or build. For other safe errors, it offers
a full Graphify setup or rebuild.

## Data flow

1. `AGENTS.md` causes Codex to invoke the guard after relevant edits.
2. The skill resolves the repository root, anchors all project paths to it,
   handles a missing graph, and resolves the local Graphify interpreter.
3. The checker enumerates the current corpus with `detect()`, loads the portable
   manifest, and hashes every directly readable current corpus file. Detection
   uses a verified temporary cache outside the repository and fails closed for
   conversion-backed inputs.
4. The checker converts raw paths into aggregate counts and emits JSON.
5. The skill either stays silent (`fresh`) or warns and offers a rebuild
   (`stale` or `error`).

## Safety

- No background process is created.
- No graph artifact is modified during the check.
- The checker rejects any temporary cache equal to or contained by the
  repository root with safe reason `unsafe_temp_cache`.
- The skill invokes Python with `-B`, preventing interpreter bytecode writes.
- Ignore rules and sensitive-file filtering come from Graphify detection.
- Absolute paths and individual skipped-sensitive paths are never emitted.
- Rebuilds require explicit user approval.
- Existing uncommitted graph artifacts are preserved.

## Testing

Automated tests use temporary repositories and cover:

1. unchanged corpus returns `fresh`;
2. modified supported file returns `stale`;
3. modified supported file with its original `mtime` restored still returns
   `stale`;
4. a complete checker subprocess leaves the complete fixture repository tree
   unchanged;
5. Office and Google Workspace inputs return `error` with reason
   `conversion_required`;
6. new supported file returns `stale`;
7. deleted manifest file returns `stale`;
8. ignored and `graphify-out/` files do not make the graph stale;
9. missing or invalid graph and manifest data returns `error`;
10. an in-repository temporary cache returns `unsafe_temp_cache`;
11. output contains counts but no absolute input paths;
12. the checker does not modify graph artifacts;
13. workflow contracts cover root-anchored paths, `-B`, missing-graph setup
    offers, and exit-code-aware JSON parsing.

Skill validation uses the standard skill validator. A forward test will invoke
the project skill on a representative source edit and verify that it warns and
offers a rebuild without starting one.

## Acceptance criteria

- The guard detects content changes using Graphify hashes, not timestamps
  alone.
- It runs only within an active Codex task.
- It fails closed and offers an initial build when the graph is absent.
- It never starts `--watch`.
- It never rebuilds without user approval.
- It is project-local and committed with FoodBot.
- All checker tests and skill validation pass.
