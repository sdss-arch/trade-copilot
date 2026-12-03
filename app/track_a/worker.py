"""Scheduled background tick and daemon loop for delayed workflow wakeups."""

import asyncio
from datetime import datetime, timezone

from app.kernel.workflow import DurableWorkflowEngine


async def run_scheduler_tick(
    engine: DurableWorkflowEngine, now: datetime | None = None
) -> dict[str, int]:
    """Advance all due WAITING_TIMER workflows and return execution summary."""
    current = now or datetime.now(timezone.utc)
    resumed = await engine.tick_due_timers(now=current)
    return {
        "woken_count": len(resumed),
        "completed_count": sum(1 for r in resumed if r.status == "COMPLETED"),
        "cancelled_count": sum(1 for r in resumed if r.status == "CANCELLED"),
    }


async def run_scheduler_loop(
    engine: DurableWorkflowEngine,
    *,
    interval_seconds: float = 60.0,
    max_ticks: int | None = None,
) -> list[dict[str, int]]:
    """Run periodic timer sweeps (set max_ticks for bounded tests; None for daemon worker)."""
    results: list[dict[str, int]] = []
    tick = 0
    while max_ticks is None or tick < max_ticks:
        results.append(await run_scheduler_tick(engine))
        tick += 1
        if max_ticks is not None and tick >= max_ticks:
            break
        await asyncio.sleep(interval_seconds)
    return results
