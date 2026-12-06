"""Persistent, interval-based workflows that run while the desktop app is active."""

from __future__ import annotations

import json
import os
import threading
import uuid
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from pathlib import Path


@dataclass(frozen=True)
class Workflow:
    workflow_id: str
    name: str
    steps: tuple[str, ...]
    interval_minutes: int
    enabled: bool
    next_run_at: datetime
    last_run_at: datetime | None = None
    last_status: str | None = None


WorkflowExecutor = Callable[[Workflow], str]
WorkflowCompletion = Callable[[Workflow, str], None]


class WorkflowScheduler:
    """Persist bounded routines and run them sequentially on a daemon worker."""

    MAX_WORKFLOWS = 20
    MAX_STEPS = 8
    MAX_STEP_CHARS = 500
    MIN_INTERVAL_MINUTES = 1
    MAX_INTERVAL_MINUTES = 30 * 24 * 60
    MAX_NAME_CHARS = 60
    MAX_STORE_BYTES = 256_000
    POLL_SECONDS = 30

    def __init__(self, store_path: Path) -> None:
        self._store_path = store_path
        self._lock = threading.RLock()
        self._condition = threading.Condition(self._lock)
        self._workflows: dict[str, Workflow] = {}
        self._executor: WorkflowExecutor | None = None
        self._on_completion: WorkflowCompletion | None = None
        self._worker: threading.Thread | None = None
        self._stopping = False
        self._load()

    def add(
        self,
        *,
        name: str,
        steps: Sequence[str] | str,
        interval_minutes: int | str,
    ) -> Workflow:
        workflow_name = name.strip()
        if not workflow_name or len(workflow_name) > self.MAX_NAME_CHARS:
            raise ValueError(f"Workflow name must contain 1–{self.MAX_NAME_CHARS} characters.")
        if isinstance(steps, str):
            step_list = tuple(line.strip() for line in steps.splitlines() if line.strip())
        else:
            step_list = tuple(
                step.strip()
                for step in steps
                if isinstance(step, str) and step.strip()
            )
        if not step_list or len(step_list) > self.MAX_STEPS:
            raise ValueError(
                f"Provide between 1 and {self.MAX_STEPS} workflow steps, one per line."
            )
        if any(len(step) > self.MAX_STEP_CHARS for step in step_list):
            raise ValueError(
                f"Each workflow step must be {self.MAX_STEP_CHARS} characters or fewer."
            )
        try:
            interval = int(interval_minutes)
        except (TypeError, ValueError) as exc:
            raise ValueError("Workflow interval must be a whole number of minutes.") from exc
        if not self.MIN_INTERVAL_MINUTES <= interval <= self.MAX_INTERVAL_MINUTES:
            raise ValueError(
                f"Workflow interval must be between {self.MIN_INTERVAL_MINUTES} "
                f"and {self.MAX_INTERVAL_MINUTES} minutes."
            )

        with self._condition:
            if len(self._workflows) >= self.MAX_WORKFLOWS:
                raise ValueError(
                    f"JARVIS supports at most {self.MAX_WORKFLOWS} scheduled workflows."
                )
            now = datetime.now(UTC)
            workflow = Workflow(
                workflow_id=uuid.uuid4().hex[:12],
                name=workflow_name,
                steps=step_list,
                interval_minutes=interval,
                enabled=True,
                next_run_at=now + timedelta(minutes=interval),
            )
            self._workflows[workflow.workflow_id] = workflow
            self._save_locked()
            self._condition.notify_all()
            return workflow

    def list(self) -> tuple[Workflow, ...]:
        with self._lock:
            return tuple(
                sorted(
                    self._workflows.values(),
                    key=lambda workflow: (workflow.next_run_at, workflow.workflow_id),
                )
            )

    def pause(self, workflow_id: str) -> Workflow:
        return self._update_enabled(workflow_id, enabled=False)

    def resume(self, workflow_id: str) -> Workflow:
        return self._update_enabled(workflow_id, enabled=True)

    def run_now(self, workflow_id: str) -> Workflow:
        with self._condition:
            workflow = self._get_locked(workflow_id)
            if not workflow.enabled:
                raise ValueError("Resume this workflow before running it.")
            updated = replace(workflow, next_run_at=datetime.now(UTC))
            self._workflows[workflow_id] = updated
            self._save_locked()
            self._condition.notify_all()
            return updated

    def remove(self, workflow_id: str) -> Workflow:
        with self._condition:
            workflow = self._get_locked(workflow_id)
            del self._workflows[workflow_id]
            self._save_locked()
            self._condition.notify_all()
            return workflow

    def start(
        self,
        executor: WorkflowExecutor,
        on_completion: WorkflowCompletion,
    ) -> None:
        with self._condition:
            if self._worker is not None and self._worker.is_alive():
                return
            self._executor = executor
            self._on_completion = on_completion
            self._stopping = False
            self._worker = threading.Thread(
                target=self._run_loop,
                daemon=True,
                name="jarvis-workflow-scheduler",
            )
            self._worker.start()

    def stop(self, timeout: float = 2.0) -> None:
        with self._condition:
            self._stopping = True
            self._condition.notify_all()
            worker = self._worker
        if worker is not None and worker is not threading.current_thread():
            worker.join(timeout=max(0.0, timeout))

    def _update_enabled(self, workflow_id: str, *, enabled: bool) -> Workflow:
        with self._condition:
            workflow = self._get_locked(workflow_id)
            next_run = (
                datetime.now(UTC) + timedelta(minutes=workflow.interval_minutes)
                if enabled and not workflow.enabled
                else workflow.next_run_at
            )
            updated = replace(workflow, enabled=enabled, next_run_at=next_run)
            self._workflows[workflow_id] = updated
            self._save_locked()
            self._condition.notify_all()
            return updated

    def _run_loop(self) -> None:
        while True:
            with self._condition:
                if self._stopping:
                    return
                due = self._next_due_locked()
                if due is None:
                    self._condition.wait(timeout=self.POLL_SECONDS)
                    continue
                now = datetime.now(UTC)
                delay = (due.next_run_at - now).total_seconds()
                if delay > 0:
                    self._condition.wait(timeout=min(delay, self.POLL_SECONDS))
                    continue
                started = replace(
                    due,
                    next_run_at=now + timedelta(minutes=due.interval_minutes),
                    last_run_at=now,
                    last_status="running",
                )
                self._workflows[due.workflow_id] = started
                self._save_locked()
                executor = self._executor
                on_completion = self._on_completion

            try:
                result = (
                    executor(started)
                    if executor is not None
                    else "Workflow executor is unavailable."
                )
            except Exception as exc:
                result = (
                    f"Workflow failed safely: {type(exc).__name__}: {str(exc)[:300]}"
                )

            with self._condition:
                current = self._workflows.get(started.workflow_id)
                if current is not None:
                    status = (
                        "failed"
                        if result.startswith("Workflow failed safely:")
                        else "completed"
                    )
                    current = replace(current, last_status=status)
                    self._workflows[current.workflow_id] = current
                    self._save_locked()
                else:
                    current = started
            if on_completion is not None:
                on_completion(current, result)

    def _next_due_locked(self) -> Workflow | None:
        enabled = [workflow for workflow in self._workflows.values() if workflow.enabled]
        return min(enabled, key=lambda workflow: workflow.next_run_at) if enabled else None

    def _get_locked(self, workflow_id: str) -> Workflow:
        try:
            return self._workflows[workflow_id]
        except KeyError as exc:
            raise ValueError("That workflow does not exist.") from exc

    def _load(self) -> None:
        if not self._store_path.exists():
            return
        if self._store_path.is_symlink() or self._store_path.stat().st_size > self.MAX_STORE_BYTES:
            raise ValueError("The workflow store is unsafe or exceeds its size limit.")
        try:
            data = json.loads(self._store_path.read_text(encoding="utf-8"))
            if not isinstance(data, dict) or data.get("version") != 1:
                raise ValueError("Unsupported workflow store format.")
            raw_workflows = data.get("workflows")
            if not isinstance(raw_workflows, list) or len(raw_workflows) > self.MAX_WORKFLOWS:
                raise ValueError("The workflow store contains an invalid workflow list.")
            interrupted = False
            for item in raw_workflows:
                workflow = self._decode_workflow(item)
                if workflow.workflow_id in self._workflows:
                    raise ValueError("The workflow store contains duplicate workflow IDs.")
                if workflow.last_status == "running":
                    workflow = replace(workflow, last_status="failed")
                    interrupted = True
                self._workflows[workflow.workflow_id] = workflow
            if interrupted:
                self._save_locked()
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ValueError("JARVIS could not read the workflow store.") from exc

    def _decode_workflow(self, item: object) -> Workflow:
        if not isinstance(item, Mapping):
            raise ValueError("The workflow store contains an invalid workflow.")
        try:
            workflow_id = item["workflow_id"]
            name = item["name"]
            steps = item["steps"]
            interval = item["interval_minutes"]
            enabled = item["enabled"]
            next_run = datetime.fromisoformat(item["next_run_at"])
            last_run_raw = item.get("last_run_at")
            last_run = datetime.fromisoformat(last_run_raw) if last_run_raw else None
            last_status = item.get("last_status")
        except (KeyError, TypeError, ValueError) as exc:
            raise ValueError("The workflow store contains an invalid workflow record.") from exc
        if (
            not isinstance(workflow_id, str)
            or not workflow_id.isalnum()
            or not isinstance(name, str)
            or not isinstance(steps, list)
            or not all(isinstance(step, str) for step in steps)
            or type(interval) is not int
            or type(enabled) is not bool
            or next_run.tzinfo is None
            or (last_run is not None and last_run.tzinfo is None)
            or last_status not in (None, "running", "completed", "failed")
        ):
            raise ValueError("The workflow store contains an invalid workflow record.")
        if (
            not name.strip()
            or len(name) > self.MAX_NAME_CHARS
            or not 1 <= len(steps) <= self.MAX_STEPS
            or any(not step.strip() or len(step) > self.MAX_STEP_CHARS for step in steps)
            or not self.MIN_INTERVAL_MINUTES <= interval <= self.MAX_INTERVAL_MINUTES
        ):
            raise ValueError("The workflow store contains out-of-range workflow data.")
        return Workflow(
            workflow_id=workflow_id,
            name=name,
            steps=tuple(steps),
            interval_minutes=interval,
            enabled=enabled,
            next_run_at=next_run.astimezone(UTC),
            last_run_at=last_run.astimezone(UTC) if last_run else None,
            last_status=last_status,
        )

    def _save_locked(self) -> None:
        self._store_path.parent.mkdir(parents=True, exist_ok=True)
        records = [
            {
                "workflow_id": workflow.workflow_id,
                "name": workflow.name,
                "steps": list(workflow.steps),
                "interval_minutes": workflow.interval_minutes,
                "enabled": workflow.enabled,
                "next_run_at": workflow.next_run_at.isoformat(),
                "last_run_at": workflow.last_run_at.isoformat() if workflow.last_run_at else None,
                "last_status": workflow.last_status,
            }
            for workflow in self._workflows.values()
        ]
        payload = json.dumps(
            {"version": 1, "workflows": records},
            ensure_ascii=False,
            indent=2,
        )
        if len(payload.encode("utf-8")) > self.MAX_STORE_BYTES:
            raise ValueError("The workflow store reached its size limit.")
        temporary = self._store_path.with_name(self._store_path.name + ".tmp")
        try:
            with temporary.open("w", encoding="utf-8", newline="\n") as stream:
                stream.write(payload)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, self._store_path)
        except OSError:
            temporary.unlink(missing_ok=True)
            raise
