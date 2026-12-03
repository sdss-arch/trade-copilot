"""Kernel 2: Declarative Waterfall Enrichment Engine with RunConditions, Cost Tracking & Verification Gates."""

from abc import ABC, abstractmethod
from typing import Any
from pydantic import BaseModel, Field

from app.core.rate_limiter import SlidingWindowRateLimiter


class GateResult(BaseModel):
    """Result of validating candidates produced by a waterfall step."""

    passed: bool
    verified_value: Any = None
    reason: str = ""


class StepOutput(BaseModel):
    """Candidates and metadata returned by a single waterfall step."""

    candidates: list[Any] = Field(default_factory=list)
    metadata: dict = Field(default_factory=dict)
    escalation_reason: str | None = None


class WaterfallContext(BaseModel):
    """Mutable shared execution context across waterfall steps."""

    entity_id: str | None = None
    domain: str
    website_url: str
    target_person_name: str | None = None
    target_role_title: str | None = None
    state: dict = Field(default_factory=dict)


class WaterfallStep(ABC):
    """Declarative unit of enrichment executed in cost order unless skipped or short-circuited."""

    name: str
    cost_units: float = 0.0
    rate_limit_key: str | None = None

    def should_run(self, ctx: WaterfallContext) -> bool:
        """Override to define RunCondition (e.g. only run if person_name is known)."""
        return True

    @abstractmethod
    async def execute(self, ctx: WaterfallContext) -> StepOutput:
        """Run provider logic and return candidate values."""


class VerificationGate(ABC):
    """Gate that validates step candidates before accepting and short-circuiting."""

    @abstractmethod
    async def verify(self, candidates: list[Any], ctx: WaterfallContext) -> GateResult:
        """Return GateResult(passed=True, verified_value=...) to accept and stop waterfall."""


class WaterfallTrace(BaseModel):
    """Observability record capturing step execution, skipped steps, and cost savings."""

    verified_value: Any = None
    winning_step: str | None = None
    short_circuited: bool = False
    total_cost_units: float = 0.0
    steps_executed: list[str] = Field(default_factory=list)
    steps_skipped: dict[str, str] = Field(default_factory=dict)
    escalation_reasons: list[str] = Field(default_factory=list)


class WaterfallEngine:
    """Executes ordered WaterfallSteps from lowest cost to highest, short-circuiting on gate pass."""

    def __init__(
        self,
        steps: list[WaterfallStep],
        gate: VerificationGate,
        rate_limiter: SlidingWindowRateLimiter | None = None,
    ) -> None:
        self.steps = sorted(steps, key=lambda s: s.cost_units)
        self.gate = gate
        self.rate_limiter = rate_limiter

    async def run(self, ctx: WaterfallContext) -> WaterfallTrace:
        trace = WaterfallTrace()

        for step in self.steps:
            if not step.should_run(ctx):
                trace.steps_skipped[step.name] = "run_condition_false"
                continue

            if step.rate_limit_key and self.rate_limiter:
                allowed = await self.rate_limiter.acquire(step.rate_limit_key)
                if not allowed:
                    trace.steps_skipped[step.name] = "rate_limited"
                    trace.escalation_reasons.append(f"Rate limit reached on {step.name}")
                    continue

            trace.steps_executed.append(step.name)
            trace.total_cost_units += step.cost_units
            output = await step.execute(ctx)
            ctx.state.update(output.metadata)

            if output.escalation_reason:
                trace.escalation_reasons.append(output.escalation_reason)

            if not output.candidates:
                continue

            gate_res = await self.gate.verify(output.candidates, ctx)
            if gate_res.passed:
                trace.verified_value = gate_res.verified_value
                trace.winning_step = step.name
                trace.short_circuited = True
                return trace

        return trace
