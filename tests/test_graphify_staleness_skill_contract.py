from pathlib import Path
import unittest


class GraphifyStalenessSkillContractTests(unittest.TestCase):
    def test_skill_description_is_trigger_only(self):
        skill = Path(
            ".codex/skills/graphify-staleness-guard/SKILL.md"
        ).read_text(encoding="utf-8")
        self.assertIn(
            "description: Use when working in FoodBot after project files change",
            skill,
        )

    def test_project_instruction_requires_guard_after_edits_and_before_commit(self):
        instructions = Path("AGENTS.md").read_text(encoding="utf-8")
        self.assertIn("graphify-staleness-guard", instructions)
        self.assertIn("after modifying", instructions)
        self.assertIn("before reporting completion", instructions)
        self.assertIn("before creating a commit", instructions)

    def test_skill_warns_and_requires_approval(self):
        skill = Path(
            ".codex/skills/graphify-staleness-guard/SKILL.md"
        ).read_text(encoding="utf-8")
        self.assertIn("Пересобрать граф сейчас?", skill)
        self.assertIn("Never rebuild without explicit user approval", skill)
        self.assertIn("Never start `graphify --watch`", skill)

    def test_skill_stays_silent_when_fresh(self):
        skill = Path(
            ".codex/skills/graphify-staleness-guard/SKILL.md"
        ).read_text(encoding="utf-8")
        self.assertIn("For `fresh`, say nothing", skill)

    def test_guard_runs_only_in_an_active_codex_task(self):
        skill = Path(
            ".codex/skills/graphify-staleness-guard/SKILL.md"
        ).read_text(encoding="utf-8")
        instructions = Path("AGENTS.md").read_text(encoding="utf-8")
        self.assertIn("only inside an active Codex task", skill)
        self.assertIn("only inside an active Codex task", instructions)

    def test_skill_fails_closed_on_execution_or_output_errors(self):
        skill = Path(
            ".codex/skills/graphify-staleness-guard/SKILL.md"
        ).read_text(encoding="utf-8")
        self.assertIn("unreadable interpreter pointer", skill)
        self.assertIn("checker execution failure", skill)
        self.assertIn("malformed stdout", skill)
        self.assertIn("unknown status", skill)
        self.assertIn("Treat each condition as `error`", skill)

    def test_skill_anchors_all_paths_to_resolved_root_and_uses_no_bytecode(self):
        skill = Path(
            ".codex/skills/graphify-staleness-guard/SKILL.md"
        ).read_text(encoding="utf-8")
        self.assertIn("root_unavailable", skill)
        self.assertIn(
            "$graph = Join-Path $root 'graphify-out\\graph.json'",
            skill,
        )
        self.assertIn(
            "$pointer = Join-Path $root 'graphify-out\\.graphify_python'",
            skill,
        )
        self.assertIn(
            "$checker = Join-Path $root "
            "'.codex\\skills\\graphify-staleness-guard\\scripts\\check_staleness.py'",
            skill,
        )
        self.assertIn("& $python -B $checker --root $root", skill)

    def test_missing_graph_fails_closed_and_offers_initial_build(self):
        skill = Path(
            ".codex/skills/graphify-staleness-guard/SKILL.md"
        ).read_text(encoding="utf-8")
        self.assertIn("missing_graph", skill)
        self.assertIn("project graph is absent", skill)
        self.assertIn("initial Graphify setup or build", skill)
        self.assertNotIn("stop silently", skill)

    def test_checker_exit_codes_are_parsed_without_losing_safe_errors(self):
        skill = Path(
            ".codex/skills/graphify-staleness-guard/SKILL.md"
        ).read_text(encoding="utf-8")
        self.assertIn(
            'exit code `2` accepts only valid JSON with `status: "error"`',
            skill,
        )
        self.assertIn("preserve its safe `reason`", skill)
        self.assertIn("other nonzero exit", skill)
        self.assertIn("checker_failed", skill)
        self.assertIn("invalid_checker_output", skill)

    def test_fresh_and_stale_require_exact_non_negative_integer_totals(self):
        skill = Path(
            ".codex/skills/graphify-staleness-guard/SKILL.md"
        ).read_text(encoding="utf-8")
        self.assertIn(
            "totals object containing exactly `modified`, `added`, and `deleted`",
            skill,
        )
        self.assertIn("non-negative JSON integer", skill)
        self.assertIn("Booleans are not integers", skill)
        self.assertIn(
            "missing, extra, negative, or non-integer total",
            skill,
        )
        self.assertIn("invalid_checker_output", skill)

    def test_project_instruction_runs_guard_even_when_graph_is_absent(self):
        instructions = Path("AGENTS.md").read_text(encoding="utf-8")
        self.assertNotIn("When `graphify-out/graph.json` exists", instructions)
        self.assertIn("even when the project graph is absent", instructions)


if __name__ == "__main__":
    unittest.main()
