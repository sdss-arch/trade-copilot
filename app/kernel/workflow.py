"""Kernel 3: Durable Checkpointed State Machine with Human-as-Async-API Interrupt/Resume."""

from collections.abc import Awaitable, Callable
from datetime import datetime, timezone
import json
from typing import Literal
from pydantic import BaseModel, Field

from app.kernel.storage import KernelStore, new_uuid, utc_iso

WorkflowStatus = Literal[
    "RUNNING", "WAITING_HUMAN", "WAITING_TIMER", "COMPLETED", "CANCELLED", "FAILED"
]


class Next(BaseModel):
    kind: Literal["next"] = "next"
    node: str
    state: dict


class Interrupt(BaseModel):
    kind: Literal["interrupt"] = "interrupt"
    reason: str
    required_action: str
    resume_node: str
    state: dict


class SleepUntil(BaseModel):
    kind: Literal["sleep"] = "sleep"
    wake_at: datetime
    resume_node: str
    state: dict


class Complete(BaseModel):
    kind: Literal["complete"] = "complete"
    state: dict


class Cancel(BaseModel):
    kind: Literal["cancel"] = "cancel"
    reason: str
    state: dict


Transition = Next | Interrupt | SleepUntil | Complete | Cancel
NodeHandler = Callable[[dict], Awaitable[Transition]]


class WorkflowRun(BaseModel):
    run_id: str
    workflow_name: str
    subject_entity_id: str | None = None
    current_node: str
    state: dict = Field(default_factory=dict)
    status: WorkflowStatus
    interrupt_reason: str | None = None
    required_action: str | None = None
    wake_at: str | None = None
    error_message: str | None = None


class WorkflowDefinition:
    """Declarative graph of named async node handlers."""

    def __init__(
        self,
        name: str,
        entry_node: str,
        nodes: dict[str, NodeHandler],
    ) -> None:
        self.name = name
        self.entry_node = entry_node
        self.nodes = nodes


class DurableWorkflowEngine:
    """Persists checkpoints on every node transition, surviving restarts and HITL pauses."""

    def __init__(self, store: KernelStore) -> None:
        self.store = store
        self._registry: dict[str, WorkflowDefinition] = {}

    def register(self, definition: WorkflowDefinition) -> None:
        self._registry[definition.name] = definition

    async def start(
        self,
        workflow_name: str,
        subject_entity_id: str | None,
        initial_state: dict | None = None,
        *,
        auto_run: bool = True,
    ) -> WorkflowRun:
        if workflow_name not in self._registry:
            raise KeyError(f"Workflow '{workflow_name}' is not registered")

        defn = self._registry[workflow_name]
        run_id = new_uuid()
        now = utc_iso()
        state = dict(initial_state or {})
        self.store.conn.execute(
            """
            INSERT INTO workflow_runs (
                run_id, workflow_name, subject_entity_id, current_node,
                state_json, status, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, 'RUNNING', ?, ?)
            """,
            (
                run_id,
                workflow_name,
                subject_entity_id,
                defn.entry_node,
                self.store.json_dumps(state),
                now,
                now,
            ),
        )
        self.store.conn.commit()
        if auto_run:
            return await self.step_until_pause(run_id)
        return self.get_run(run_id)  # type: ignore[return-value]

    def get_run(self, run_id: str) -> WorkflowRun | None:
        row = self.store.conn.execute(
            "SELECT * FROM workflow_runs WHERE run_id = ?", (run_id,)
        ).fetchone()
        return self._row_to_run(row) if row else None

    def list_checkpoints(self, run_id: str) -> list[dict]:
        rows = self.store.conn.execute(
            "SELECT * FROM workflow_checkpoints WHERE run_id = ? ORDER BY step_seq ASC",
            (run_id,),
        ).fetchall()
        return [
            {
                "step_seq": int(r["step_seq"]),
                "node_name": str(r["node_name"]),
                "state": json.loads(r["state_snapshot_json"]),
                "created_at": str(r["created_at"]),
            }
            for r in rows
        ]

    async def step_until_pause(self, run_id: str, max_steps: int = 30) -> WorkflowRun:
        """Advance state machine until Interrupt, SleepUntil, Complete, Cancel, or max_steps."""
        run = self.get_run(run_id)
        if not run:
            raise KeyError(f"Workflow run '{run_id}' not found")
        if run.workflow_name not in self._registry:
            raise KeyError(f"Workflow '{run.workflow_name}' not registered")

        defn = self._registry[run.workflow_name]
        steps_taken = 0

        while run.status == "RUNNING" and steps_taken < max_steps:
            handler = defn.nodes.get(run.current_node)
            if handler is None:
                self._mark_failed(run_id, f"Unknown node '{run.current_node}'")
                break

            try:
                transition = await handler(run.state)
            except Exception as exc:  # noqa: BLE001
                self._mark_failed(run_id, str(exc))
                break

            self._save_checkpoint(run_id, run.current_node, transition.state)
            steps_taken += 1

            now = utc_iso()
            if isinstance(transition, Next):
                self.store.conn.execute(
                    """
                    UPDATE workflow_runs
                    SET current_node = ?, state_json = ?, status = 'RUNNING',
                        interrupt_reason = NULL, required_action = NULL, wake_at = NULL, updated_at = ?
                    WHERE run_id = ?
                    """,
                    (transition.node, self.store.json_dumps(transition.state), now, run_id),
                )
            elif isinstance(transition, Interrupt):
                self.store.conn.execute(
                    """
                    UPDATE workflow_runs
                    SET current_node = ?, state_json = ?, status = 'WAITING_HUMAN',
                        interrupt_reason = ?, required_action = ?, wake_at = NULL, updated_at = ?
                    WHERE run_id = ?
                    """,
                    (
                        transition.resume_node,
                        self.store.json_dumps(transition.state),
                        transition.reason,
                        transition.required_action,
                        now,
                        run_id,
                    ),
                )
            elif isinstance(transition, SleepUntil):
                self.store.conn.execute(
                    """
                    UPDATE workflow_runs
                    SET current_node = ?, state_json = ?, status = 'WAITING_TIMER',
                        interrupt_reason = NULL, required_action = NULL, wake_at = ?, updated_at = ?
                    WHERE run_id = ?
                    """,
                    (
                        transition.resume_node,
                        self.store.json_dumps(transition.state),
                        utc_iso(transition.wake_at),
                        now,
                        run_id,
                    ),
                )
            elif isinstance(transition, Complete):
                self.store.conn.execute(
                    """
                    UPDATE workflow_runs
                    SET state_json = ?, status = 'COMPLETED',
                        interrupt_reason = NULL, required_action = NULL, wake_at = NULL, updated_at = ?
                    WHERE run_id = ?
                    """,
                    (self.store.json_dumps(transition.state), now, run_id),
                )
            elif isinstance(transition, Cancel):
                self.store.conn.execute(
                    """
                    UPDATE workflow_runs
                    SET state_json = ?, status = 'CANCELLED',
                        interrupt_reason = ?, wake_at = NULL, updated_at = ?
                    WHERE run_id = ?
                    """,
                    (self.store.json_dumps(transition.state), transition.reason, now, run_id),
                )
            self.store.conn.commit()
            run = self.get_run(run_id)  # type: ignore[assignment]

        return self.get_run(run_id)  # type: ignore[return-value]

    async def send_signal(
        self, run_id: str, signal_name: str, payload: dict | None = None
    ) -> WorkflowRun:
        """Deliver an external human or webhook signal and resume a paused workflow."""
        run = self.get_run(run_id)
        if not run:
            raise KeyError(f"Workflow run '{run_id}' not found")
        if run.status in {"COMPLETED", "CANCELLED"}:
            return run

        sig_id = new_uuid()
        now = utc_iso()
        sig_payload = dict(payload or {})
        self.store.conn.execute(
            """
            INSERT INTO workflow_signals (id, run_id, signal_name, payload_json, consumed_at, created_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (sig_id, run_id, signal_name, self.store.json_dumps(sig_payload), now, now),
        )

        new_state = {
            **run.state,
            "_last_signal": {"name": signal_name, "payload": sig_payload, "received_at": now},
        }
        self.store.conn.execute(
            """
            UPDATE workflow_runs
            SET state_json = ?, status = 'RUNNING', interrupt_reason = NULL,
                required_action = NULL, wake_at = NULL, updated_at = ?
            WHERE run_id = ?
            """,
            (self.store.json_dumps(new_state), now, run_id),
        )
        self.store.conn.commit()
        return await self.step_until_pause(run_id)

    async def tick_due_timers(self, now: datetime | None = None) -> list[WorkflowRun]:
        """Resume all WAITING_TIMER workflows whose wake_at timestamp has arrived."""
        now_iso = utc_iso(now or datetime.now(timezone.utc))
        rows = self.store.conn.execute(
            "SELECT run_id FROM workflow_runs WHERE status = 'WAITING_TIMER' AND wake_at <= ?",
            (now_iso,),
        ).fetchall()
        resumed: list[WorkflowRun] = []
        for r in rows:
            resumed.append(await self.send_signal(str(r["run_id"]), "TIMER_FIRED", {"wake_at": now_iso}))
        return resumed

    def cancel_active_for_entity(self, entity_id: str, reason: str) -> int:
        """Atomically cancel all in-flight/sleeping workflows for an entity (e.g., on reply/unsubscribe)."""
        now = utc_iso()
        cur = self.store.conn.execute(
            """
            UPDATE workflow_runs
            SET status = 'CANCELLED', interrupt_reason = ?, wake_at = NULL, updated_at = ?
            WHERE subject_entity_id = ? AND status IN ('RUNNING', 'WAITING_HUMAN', 'WAITING_TIMER')
            """,
            (reason, now, entity_id, ),
        )
        self.store.conn.commit()
        return cur.rowcount

    def _save_checkpoint(self, run_id: str, node_name: str, state: dict) -> None:
        row = self.store.conn.execute(
            "SELECT COALESCE(MAX(step_seq), 0) AS max_seq FROM workflow_checkpoints WHERE run_id = ?",
            (run_id,),
        ).fetchone()
        next_seq = int(row["max_seq"]) + 1
        self.store.conn.execute(
            """
            INSERT INTO workflow_checkpoints (id, run_id, step_seq, node_name, state_snapshot_json, created_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (new_uuid(), run_id, next_seq, node_name, self.store.json_dumps(state), utc_iso()),
        )

    def _mark_failed(self, run_id: str, error_msg: str) -> None:
        self.store.conn.execute(
            "UPDATE workflow_runs SET status = 'FAILED', error_message = ?, updated_at = ? WHERE run_id = ?",
            (error_msg, utc_iso(), run_id),
        )
        self.store.conn.commit()

    @staticmethod
    def _row_to_run(row) -> WorkflowRun:
        return WorkflowRun(
            run_id=str(row["run_id"]),
            workflow_name=str(row["workflow_name"]),
            subject_entity_id=row["subject_entity_id"],
            current_node=str(row["current_node"]),
            state=json.loads(row["state_json"] or "{}"),
            status=row["status"],  # type: ignore[arg-type]
            interrupt_reason=row["interrupt_reason"],
            required_action=row["required_action"],
            wake_at=row["wake_at"],
            error_message=row["error_message"],
        )
