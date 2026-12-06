"""Persistence and desktop-only scheduling tests."""

import json
import threading
import unittest
from datetime import UTC, datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory

from core.workflows import WorkflowScheduler
from security.permissions import RiskLevel
from tools.filesystem import WorkspaceFileTools
from tools.registry import build_default_registry


class WorkflowSchedulerTests(unittest.TestCase):
    def test_persists_bounded_steps_and_runs_a_due_workflow(self) -> None:
        with TemporaryDirectory() as temp_dir:
            store = Path(temp_dir) / "workflows.json"
            scheduler = WorkflowScheduler(store)
            workflow = scheduler.add(
                name="Morning check",
                steps="Check the calendar\nSummarize unread mail",
                interval_minutes="60",
            )
            completed = threading.Event()
            results: list[tuple[str, str]] = []

            def execute(due_workflow) -> str:
                self.assertEqual(
                    due_workflow.steps,
                    ("Check the calendar", "Summarize unread mail"),
                )
                return "Routine complete."

            def on_completion(due_workflow, result: str) -> None:
                results.append((due_workflow.workflow_id, result))
                completed.set()

            scheduler.start(execute, on_completion)
            try:
                scheduler.run_now(workflow.workflow_id)
                self.assertTrue(completed.wait(2))
            finally:
                scheduler.stop()

            self.assertEqual(results, [(workflow.workflow_id, "Routine complete.")])
            self.assertEqual(scheduler.list()[0].last_status, "completed")
            restored = WorkflowScheduler(store)
            self.assertEqual(restored.list()[0].steps, workflow.steps)

    def test_enforces_step_and_interval_limits(self) -> None:
        with TemporaryDirectory() as temp_dir:
            scheduler = WorkflowScheduler(Path(temp_dir) / "workflows.json")
            with self.assertRaises(ValueError):
                scheduler.add(
                    name="Too many steps",
                    steps="\n".join(["x"] * 9),
                    interval_minutes=1,
                )
            with self.assertRaises(ValueError):
                scheduler.add(
                    name="Too soon",
                    steps=["Run"],
                    interval_minutes=0,
                )

    def test_marks_interrupted_workflows_failed_on_restart(self) -> None:
        with TemporaryDirectory() as temp_dir:
            store = Path(temp_dir) / "workflows.json"
            due = (datetime.now(UTC) + timedelta(hours=1)).isoformat()
            store.write_text(
                json.dumps(
                    {
                        "version": 1,
                        "workflows": [
                            {
                                "workflow_id": "interrupted1",
                                "name": "Interrupted",
                                "steps": ["Check status"],
                                "interval_minutes": 60,
                                "enabled": True,
                                "next_run_at": due,
                                "last_run_at": datetime.now(UTC).isoformat(),
                                "last_status": "running",
                            }
                        ],
                    }
                ),
                encoding="utf-8",
            )

            scheduler = WorkflowScheduler(store)

            self.assertEqual(scheduler.list()[0].last_status, "failed")
            persisted = json.loads(store.read_text(encoding="utf-8"))
            self.assertEqual(persisted["workflows"][0]["last_status"], "failed")

    def test_workflow_tools_are_desktop_only_and_controlled_actions_require_approval(self) -> None:
        with TemporaryDirectory() as temp_dir:
            files = WorkspaceFileTools(Path(temp_dir) / "workspace")
            terminal_registry = build_default_registry(files)
            with self.assertRaises(KeyError):
                terminal_registry.get("schedule_workflow")

            scheduler = WorkflowScheduler(Path(temp_dir) / "workflows.json")
            desktop_registry = build_default_registry(files, workflow_scheduler=scheduler)
            self.assertEqual(
                desktop_registry.get("schedule_workflow").risk_level,
                RiskLevel.CONTROLLED,
            )
            self.assertEqual(
                desktop_registry.get("list_workflows").risk_level,
                RiskLevel.OBSERVE,
            )
            self.assertEqual(
                desktop_registry.get("remove_workflow").risk_level,
                RiskLevel.CONTROLLED,
            )


if __name__ == "__main__":
    unittest.main()
