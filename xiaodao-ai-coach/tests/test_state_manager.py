from __future__ import annotations

import copy
import json
import os
import subprocess
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path


SKILL_ROOT = Path(__file__).resolve().parents[1]
SCRIPT = SKILL_ROOT / "scripts" / "state_manager.py"
sys.path.insert(0, str(SCRIPT.parent))
import state_manager  # noqa: E402


class StateManagerTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.workspace = Path(self.temporary.name)
        self.learner_id = "learner-a"
        self.environment = os.environ.copy()
        self.environment["PYTHONUTF8"] = "1"

    def tearDown(self) -> None:
        self.temporary.cleanup()

    def run_cli(self, *arguments: str, expected: int = 0) -> subprocess.CompletedProcess[str]:
        command = [
            sys.executable,
            str(SCRIPT),
            "--workspace",
            str(self.workspace),
            "--learner-id",
            self.learner_id,
            *arguments,
        ]
        result = subprocess.run(
            command,
            capture_output=True,
            text=True,
            encoding="utf-8",
            env=self.environment,
            check=False,
        )
        self.assertEqual(
            result.returncode,
            expected,
            msg=f"stdout:\n{result.stdout}\nstderr:\n{result.stderr}",
        )
        return result

    def write_payload(self, name: str, value: dict) -> Path:
        path = self.workspace / name
        path.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")
        return path

    def initialize(self) -> dict:
        payload = state_manager.template_init(self.learner_id)
        input_path = self.write_payload("init.json", payload)
        self.run_cli("init", "--input", str(input_path))
        return payload

    @property
    def profile_root(self) -> Path:
        return self.workspace / ".xiaodao-learning" / "profiles" / self.learner_id

    def read_state(self) -> dict:
        return json.loads((self.profile_root / "state.json").read_text(encoding="utf-8"))

    def session_event(self, **updates: object) -> dict:
        event = {
            "node_id": "core-boundaries",
            "date": date.today().isoformat(),
            "score": 75,
            "confidence": 70,
            "productive_output": True,
            "feynman_summary": "模型根据上下文生成可能的答案，因此流畅不等于真实。",
            "transfer_level": 1,
            "hint_level_used": 1,
            "evidence_paths": ["evidence/core.md"],
            "critical_errors": [],
            "remediation_tasks": [],
            "rollback_node_ids": [],
            "notes": "能够说明主要边界。",
        }
        event.update(updates)
        return event

    def assessment_event(self, chapter_id: str, **updates: object) -> dict:
        event = {
            "chapter_id": chapter_id,
            "date": date.today().isoformat(),
            "scores": {
                "accuracy": 25,
                "application": 25,
                "feynman": 17,
                "verification": 17,
            },
            "confidence": 80,
            "transfer_level": 2 if chapter_id == "core-foundation" else 3,
            "decision_rationale": "先核验事实，再保留人工负责的最终判断。",
            "evidence_paths": ["evidence/capstone.md"],
            "critical_errors": [],
            "remediation_tasks": [],
            "rollback_node_ids": [],
            "notes": "",
        }
        event.update(updates)
        return event

    def test_complete_learning_flow_and_gates(self) -> None:
        self.initialize()
        state = self.read_state()
        self.assertEqual(state["nodes"]["core-boundaries"]["status"], "可学习")
        self.assertEqual(state["nodes"]["workflow-design"]["status"], "锁定")
        plan = json.loads((self.profile_root / "plan.json").read_text(encoding="utf-8"))
        first_due = plan["chapters"][0]["nodes"][0]["due_date"]
        second_due = plan["chapters"][1]["nodes"][0]["due_date"]
        self.assertIsNotNone(first_due)
        self.assertIsNotNone(second_due)
        self.assertLess(first_due, second_due)
        self.assertIn(date.fromisoformat(first_due).isoweekday(), {1, 2, 3, 4, 5})
        self.assertIn(date.fromisoformat(second_due).isoweekday(), {1, 2, 3, 4, 5})

        session_path = self.write_payload("session.json", self.session_event())
        self.run_cli("record-session", "--input", str(session_path))
        state = self.read_state()
        self.assertEqual(state["nodes"]["core-boundaries"]["status"], "已完成")
        self.assertEqual(len(state["reviews"]), 5)
        self.assertEqual(state["next_action"]["type"], "chapter_assessment")

        failed = self.assessment_event(
            "core-foundation",
            scores={"accuracy": 23, "application": 23, "feynman": 16, "verification": 16},
            remediation_tasks=["补充两条独立来源并解释冲突。"],
        )
        failed_path = self.write_payload("assessment-failed.json", failed)
        self.run_cli("record-assessment", "--input", str(failed_path))
        state = self.read_state()
        self.assertEqual(state["chapters"]["core-foundation"]["status"], "补救中")
        self.assertEqual(state["nodes"]["workflow-design"]["status"], "锁定")
        self.assertEqual(state["next_action"]["type"], "chapter_remediation")

        passed_path = self.write_payload(
            "assessment-passed.json", self.assessment_event("core-foundation")
        )
        self.run_cli("record-assessment", "--input", str(passed_path))
        state = self.read_state()
        self.assertEqual(state["chapters"]["core-foundation"]["status"], "已掌握")
        self.assertEqual(state["nodes"]["workflow-design"]["status"], "可学习")

        low_session = self.session_event(
            node_id="workflow-design",
            score=55,
            confidence=90,
            feynman_summary="我没有说明异常处理。",
            transfer_level=1,
            remediation_tasks=["补充失败处理并重新解释。"],
            rollback_node_ids=["workflow-design"],
        )
        low_path = self.write_payload("session-low.json", low_session)
        self.run_cli("record-session", "--input", str(low_path))
        state = self.read_state()
        self.assertEqual(state["nodes"]["workflow-design"]["status"], "补救中")
        self.assertEqual(len(state["misconceptions"]), 1)

        route_session = self.session_event(
            node_id="workflow-design",
            score=82,
            confidence=75,
            feynman_summary="工作流必须定义输入、处理、输出、核验和失败时的人工接管。",
            transfer_level=3,
            hint_level_used=2,
            evidence_paths=["evidence/workflow.md"],
        )
        route_path = self.write_payload("session-route.json", route_session)
        self.run_cli("record-session", "--input", str(route_path))
        final_assessment = self.assessment_event("primary-workflow")
        final_path = self.write_payload("assessment-final.json", final_assessment)
        self.run_cli("record-assessment", "--input", str(final_path))
        state = self.read_state()
        self.assertEqual(state["next_action"]["type"], "complete")

        result = self.run_cli("status", "--json")
        status = json.loads(result.stdout)
        self.assertEqual(status["metrics"]["completion"], 100.0)
        self.assertEqual(status["metrics"]["transfer_level"], 3)
        self.assertTrue((self.profile_root / "progress.md").is_file())
        self.assertIn(
            "## 技能树节点",
            (self.profile_root / "progress.md").read_text(encoding="utf-8"),
        )
        self.assertGreaterEqual(len(list((self.profile_root / "logs").glob("*.md"))), 6)

    def test_validation_rejects_passive_node_and_missing_plain_explanation(self) -> None:
        payload = state_manager.template_init(self.learner_id)
        payload["plan"]["chapters"][0]["nodes"][0]["engagement_level"] = "被动"
        payload["plan"]["chapters"][0]["nodes"][0]["concepts"][0]["plain"] = ""
        input_path = self.write_payload("invalid.json", payload)
        result = self.run_cli("init", "--input", str(input_path), expected=2)
        self.assertIn("必须使用建构或互动参与层级", result.stderr)
        self.assertFalse((self.profile_root / "state.json").exists())

    def test_low_score_requires_rollback_and_remediation(self) -> None:
        self.initialize()
        invalid = self.session_event(score=50, confidence=90)
        invalid_path = self.write_payload("invalid-session.json", invalid)
        result = self.run_cli("record-session", "--input", str(invalid_path), expected=2)
        self.assertIn("补救任务", result.stderr)
        state = self.read_state()
        self.assertEqual(state["nodes"]["core-boundaries"]["attempts"], 0)

    def test_replace_plan_preserves_matching_nodes_and_archives_removed_nodes(self) -> None:
        payload = self.initialize()
        session_path = self.write_payload("session.json", self.session_event())
        self.run_cli("record-session", "--input", str(session_path))

        new_plan = copy.deepcopy(payload["plan"])
        new_plan["title"] = "调整后的计划"
        new_plan["revision_reason"] = "每章重新诊断"
        new_plan["chapters"][1]["nodes"][0]["id"] = "workflow-revised"
        new_plan["chapters"][1]["nodes"][0]["prerequisites"] = ["core-boundaries"]
        plan_path = self.write_payload("new-plan.json", new_plan)
        self.run_cli("replace-plan", "--input", str(plan_path))
        state = self.read_state()
        self.assertEqual(state["nodes"]["core-boundaries"]["status"], "已完成")
        self.assertIn("workflow-revised", state["nodes"])
        self.assertNotIn("workflow-design", state["nodes"])
        self.assertTrue(
            any(item["node_id"] == "workflow-design" for item in state["archived_nodes"])
        )
        self.assertTrue((self.profile_root / "plan.json.bak").is_file())
        self.assertTrue((self.profile_root / "state.json.bak").is_file())

    def test_failed_review_reopens_node_and_updates_mastery(self) -> None:
        self.initialize()
        session_path = self.write_payload("session.json", self.session_event())
        self.run_cli("record-session", "--input", str(session_path))
        review = {
            "node_id": "core-boundaries",
            "date": date.today().isoformat(),
            "score": 65,
            "confidence": 90,
            "remediation_tasks": ["重新脱稿解释能力边界并完成一个变式判断。"],
            "notes": "把流畅程度误当成真实性。",
        }
        review_path = self.write_payload("review.json", review)
        self.run_cli("record-review", "--input", str(review_path))
        state = self.read_state()
        self.assertEqual(state["nodes"]["core-boundaries"]["status"], "补救中")
        self.assertEqual(state["nodes"]["core-boundaries"]["latest_score"], 65.0)
        self.assertEqual(state["next_action"]["type"], "remediation")
        self.assertGreaterEqual(len(state["misconceptions"]), 1)

    def test_reschedule_and_restore_previous_state(self) -> None:
        payload = self.initialize()
        payload["plan"]["chapters"][0]["nodes"][0]["due_date"] = "2026-08-10"
        plan_path = self.write_payload("dated-plan.json", payload["plan"])
        self.run_cli("replace-plan", "--input", str(plan_path))
        self.run_cli("reschedule", "--from-date", "2026-08-10", "--days", "2")
        plan = json.loads((self.profile_root / "plan.json").read_text(encoding="utf-8"))
        self.assertEqual(plan["chapters"][0]["nodes"][0]["due_date"], "2026-08-12")

        session_path = self.write_payload("session.json", self.session_event())
        self.run_cli("record-session", "--input", str(session_path))
        self.assertEqual(self.read_state()["nodes"]["core-boundaries"]["status"], "已完成")
        self.run_cli("restore", "--file", "state")
        self.assertEqual(self.read_state()["nodes"]["core-boundaries"]["status"], "可学习")


if __name__ == "__main__":
    unittest.main()
