"""Configurable Tool-Calling Agent Runtime with Assertion Self-Repair & Prompt Calibration."""

from abc import ABC, abstractmethod
from collections.abc import Awaitable, Callable
from difflib import SequenceMatcher
import json
import httpx
from pydantic import BaseModel, Field

from app.kernel.ontology import OntologyService


class AgentConfig(BaseModel):
    """Declarative Agent configuration enabling prompt versioning, tool whitelisting & budgets."""

    name: str
    prompt_version: str = "v1"
    system_prompt: str
    allowed_tools: list[str] = Field(default_factory=list)
    max_tool_steps: int = 4
    max_repair_attempts: int = 2
    temperature: float = 0.2
    model: str = "gpt-4o-mini"


class AgentTool(BaseModel):
    """Tool exposed to an Agent inside its allowed_tools sandbox."""

    name: str
    description: str
    parameters_schema: dict = Field(default_factory=lambda: {"type": "object", "properties": {}})
    handler: Callable[[dict], Awaitable[str]] = Field(exclude=True)

    model_config = {"arbitrary_types_allowed": True}

    def to_openai_tool(self) -> dict:
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": self.description,
                "parameters": self.parameters_schema,
            },
        }


class LlmMessageResponse(BaseModel):
    content: str | None = None
    tool_calls: list[dict] = Field(default_factory=list)  # [{id, name, arguments}]


class LlmChatDriver(ABC):
    @abstractmethod
    async def complete(
        self,
        *,
        model: str,
        temperature: float,
        messages: list[dict],
        tools: list[dict] | None = None,
    ) -> LlmMessageResponse:
        """Execute one chat-completion turn with optional tool definitions."""


class OpenAICompatibleLlmDriver(LlmChatDriver):
    """OpenAI-compatible /chat/completions driver supporting tool calls."""

    def __init__(self, api_key: str, base_url: str, timeout: float = 25.0) -> None:
        self.api_key = api_key
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout

    async def complete(self, *, model, temperature, messages, tools=None) -> LlmMessageResponse:
        payload: dict = {"model": model, "temperature": temperature, "messages": messages}
        if tools:
            payload["tools"] = tools
        async with httpx.AsyncClient(timeout=self.timeout) as client:
            resp = await client.post(
                f"{self.base_url}/chat/completions",
                headers={"Authorization": f"Bearer {self.api_key}"},
                json=payload,
            )
            resp.raise_for_status()
            msg = resp.json()["choices"][0]["message"]

        parsed_calls: list[dict] = []
        for tc in msg.get("tool_calls") or []:
            fn = tc.get("function") or {}
            raw_args = fn.get("arguments") or "{}"
            args = json.loads(raw_args) if isinstance(raw_args, str) else dict(raw_args)
            parsed_calls.append(
                {
                    "id": str(tc.get("id", f"call_{len(parsed_calls)}")),
                    "name": str(fn.get("name", "")),
                    "arguments": args,
                }
            )
        return LlmMessageResponse(content=msg.get("content"), tool_calls=parsed_calls)


class AgentExecutionTrace(BaseModel):
    agent_name: str
    prompt_version: str
    tool_calls: list[str] = Field(default_factory=list)
    repair_attempts: int = 0
    violations_encountered: list[str] = Field(default_factory=list)
    passed_validation: bool = False
    raw_output: str = ""


class ConfigurableAgentRunner:
    """Runs bounded Tool-Calling + Assertion-driven Self-Repair loop."""

    def __init__(self, driver: LlmChatDriver) -> None:
        self.driver = driver

    async def run_with_repair(
        self,
        config: AgentConfig,
        user_prompt: str,
        tools: list[AgentTool],
        validator: Callable[[str], list[str]],
    ) -> tuple[str, AgentExecutionTrace]:
        """Run tool loop and automatically feed assertion violations back for self-repair."""
        tool_map = {t.name: t for t in tools if t.name in set(config.allowed_tools)}
        openai_tools = [t.to_openai_tool() for t in tool_map.values()] or None
        messages: list[dict] = [
            {"role": "system", "content": config.system_prompt},
            {"role": "user", "content": user_prompt},
        ]
        trace = AgentExecutionTrace(agent_name=config.name, prompt_version=config.prompt_version)

        # Phase A: Bounded Tool-Calling Research Loop
        candidate_text = ""
        for _ in range(config.max_tool_steps):
            resp = await self.driver.complete(
                model=config.model,
                temperature=config.temperature,
                messages=messages,
                tools=openai_tools,
            )
            if resp.tool_calls:
                assistant_calls = []
                tool_results = []
                for tc in resp.tool_calls:
                    t_name = tc["name"]
                    trace.tool_calls.append(t_name)
                    assistant_calls.append(
                        {
                            "id": tc["id"],
                            "type": "function",
                            "function": {"name": t_name, "arguments": json.dumps(tc["arguments"])},
                        }
                    )
                    if t_name not in tool_map:
                        result_str = f"Error: tool '{t_name}' not permitted by AgentConfig."
                    else:
                        result_str = await tool_map[t_name].handler(tc["arguments"])
                    tool_results.append(
                        {"role": "tool", "tool_call_id": tc["id"], "content": result_str}
                    )
                messages.append({"role": "assistant", "content": resp.content or "", "tool_calls": assistant_calls})
                messages.extend(tool_results)
                continue

            candidate_text = resp.content or ""
            break

        # Phase B: Assertion-Driven Self-Repair Loop
        for attempt in range(config.max_repair_attempts + 1):
            violations = validator(candidate_text)
            if not violations:
                trace.passed_validation = True
                trace.raw_output = candidate_text
                return candidate_text, trace

            trace.violations_encountered.extend(violations)
            if attempt >= config.max_repair_attempts:
                break

            trace.repair_attempts += 1
            messages.append({"role": "assistant", "content": candidate_text})
            messages.append(
                {
                    "role": "user",
                    "content": (
                        "Your previous draft failed deterministic compliance/fact checks:\n- "
                        + "\n- ".join(violations)
                        + "\nRewrite cleanly fixing ONLY these violations without inventing facts."
                    ),
                }
            )
            repaired = await self.driver.complete(
                model=config.model,
                temperature=config.temperature,
                messages=messages,
                tools=None,
            )
            candidate_text = repaired.content or candidate_text

        trace.raw_output = candidate_text
        trace.passed_validation = not validator(candidate_text)
        return candidate_text, trace


def compute_human_edit_ratio(original_body: str, edited_body: str | None) -> float:
    """Measure how heavily a human Copilot modified the Agent draft (0.0=accepted as-is, 1.0=rewritten)."""
    if not edited_body or edited_body.strip() == original_body.strip():
        return 0.0
    similarity = SequenceMatcher(None, original_body.strip(), edited_body.strip()).ratio()
    return round(1.0 - similarity, 4)


def record_prompt_calibration(
    ontology: OntologyService,
    factory_entity_id: str,
    prompt_version: str,
    *,
    approved: bool,
    edit_ratio: float = 0.0,
) -> None:
    """Persist human acceptance & edit-distance telemetry into PROCEDURAL memory for prompt tuning."""
    key = f"prompt_eval:{prompt_version}"
    existing = next(
        (
            f
            for f in ontology.get_facts(factory_entity_id, memory_kind="PROCEDURAL")
            if f.fact_key == key
        ),
        None,
    )
    stats = (
        json.loads(existing.fact_value)
        if existing
        else {"runs": 0, "approved": 0, "rejected": 0, "total_edit_ratio": 0.0}
    )
    stats["runs"] += 1
    if approved:
        stats["approved"] += 1
        stats["total_edit_ratio"] = round(stats["total_edit_ratio"] + edit_ratio, 4)
    else:
        stats["rejected"] += 1
    ontology.put_fact(factory_entity_id, "PROCEDURAL", key, json.dumps(stats))
