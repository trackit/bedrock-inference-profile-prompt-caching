"""Strands agent on AgentCore that shows how the model id you give Strands affects prompt caching.

Each request picks a `mode`:
  arn       the application inference profile ARN is the Strands model_id, which turns automatic caching off
  strategy  the documented fix for Claude: ARN as model_id, with the cache strategy set explicitly
  hook      Strands keeps the real model id, the ARN is swapped in just before the request leaves
  untagged  no profile at all, to show that the IAM policy refuses calls that skip the tagged profile
"""

import logging
import os
from urllib.parse import unquote

from bedrock_agentcore.runtime import BedrockAgentCoreApp
from strands import Agent, tool
from strands.models import BedrockModel, CacheConfig

from inference_profile import route_through_profile

MODEL_ID = os.environ["MODEL_ID"]
PROFILE_ARN = os.environ["INFERENCE_PROFILE_ARN"]
MODES = ("arn", "hook", "strategy", "untagged")

# A stand-in for a real system prompt: long enough to pass the minimum size for a cache entry.
HANDBOOK = "\n".join(
    f"Policy {n}: orders in category {n} can be returned within {10 + n} days of delivery. "
    f"The item must be unused, and the refund is issued to the original payment method within {2 + n % 5} business days."
    for n in range(1, 81)
)

app = BedrockAgentCoreApp()


@tool
def get_order(order_id: str) -> dict:
    """Look up an order by its id."""
    return {"order_id": order_id, "category": 12, "days_since_delivery": 9, "unused": True}


def build_model(mode: str) -> BedrockModel:
    if mode not in MODES:
        raise ValueError(f"mode must be one of {MODES}")
    model = BedrockModel(
        model_id=PROFILE_ARN if mode in ("arn", "strategy") else MODEL_ID,
        cache_config=CacheConfig(strategy="anthropic" if mode == "strategy" else "auto"),
        max_tokens=300,
    )
    if mode == "hook":
        route_through_profile(model, PROFILE_ARN)
    return model


class _Warnings(logging.Handler):
    def __init__(self):
        super().__init__(logging.WARNING)
        self.messages: set[str] = set()

    def emit(self, record):
        self.messages.add(record.getMessage())


@app.entrypoint
def invoke(payload: dict) -> dict:
    model = build_model(payload.get("mode", "hook"))

    # Record the model id that is really in each request, after every hook has run.
    sent: list[str] = []
    model.client.meta.events.register_last(
        "before-call.bedrock-runtime",
        lambda params, **_: sent.append(unquote(params["url_path"]).removeprefix("/model/").rsplit("/", 1)[0]),
    )
    warnings = _Warnings()
    logging.getLogger("strands").addHandler(warnings)

    # run_id makes the prompt unique, so one test can never read a cache entry written by another.
    agent = Agent(
        model=model,
        tools=[get_order],
        system_prompt=f"Run {payload.get('run_id', '-')}. You are a concise support agent.\n{HANDBOOK}",
        callback_handler=None,
    )
    try:
        for prompt in payload["prompts"]:
            answer = str(agent(prompt))
    finally:
        logging.getLogger("strands").removeHandler(warnings)

    return {
        "answer": answer,
        "model_ids_sent": sorted(set(sent)),
        "warnings": sorted(warnings.messages),
        "calls": [
            {
                "input": c.usage["inputTokens"],
                "cache_write": c.usage.get("cacheWriteInputTokens", 0),
                "cache_read": c.usage.get("cacheReadInputTokens", 0),
                "output": c.usage["outputTokens"],
            }
            for invocation in agent.event_loop_metrics.agent_invocations
            for c in invocation.cycles
        ],
    }


if __name__ == "__main__":
    app.run()
