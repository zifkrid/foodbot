from pathlib import Path
import unittest


class GraphifyStalenessSkillContractTests(unittest.TestCase):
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


if __name__ == "__main__":
    unittest.main()
