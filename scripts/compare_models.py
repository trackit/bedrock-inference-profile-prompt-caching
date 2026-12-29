#!/usr/bin/env -S uv run --quiet --script
# /// script
# requires-python = ">=3.11"
# dependencies = ["strands-agents==1.71.0", "bedrock-agentcore==1.30.0"]
# ///
"""Check how prompt caching behaves behind an application inference profile, for models from several providers.

Runs locally with your AWS credentials. Creates one temporary inference profile per model and deletes them at the end.

  AWS_REGION=eu-west-3 scripts/compare_models.py
"""

import json
import os
import sys
import uuid
import warnings
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT / "agent"), str(ROOT / "scripts")]
os.environ.update(MODEL_ID="unused", INFERENCE_PROFILE_ARN="unused")  # agent/main.py reads these on import

import boto3
from botocore.config import Config
from strands import Agent
from strands.models import BedrockModel, CacheConfig

from compare import PROMPTS
from inference_profile import route_through_profile
from main import HANDBOOK, get_order

MODELS = [
    "eu.amazon.nova-pro-v1:0",
    "eu.amazon.nova-2-lite-v1:0",
    "global.amazon.ergo-1.0",
    "global.openai.gpt-6.1-sol",
    "global.openai.gpt-5.5",
    "global.xai.grok-4.7",
    "global.moonshotai.kimi-k3.1",
]
MODES = ["direct", "arn", "hook", "strategy"]
REPEATS = 2

warnings.simplefilter("ignore")
RETRIES = Config(retries={"mode": "adaptive", "max_attempts": 10})
bedrock = boto3.client("bedrock", config=RETRIES)
region = bedrock.meta.region_name
account = boto3.client("sts").get_caller_identity()["Account"]


def converse(job: tuple) -> dict:
    model_id, profile_arn, mode, repeat = job
    model = BedrockModel(
        model_id=profile_arn if mode in ("arn", "strategy") else model_id,
        cache_config=CacheConfig(strategy="anthropic" if mode == "strategy" else "auto"),
        max_tokens=1500,
        boto_client_config=Config(read_timeout=60, retries={"max_attempts": 3}),
    )
    if mode == "hook":
        route_through_profile(model, profile_arn)
    agent = Agent(
        model=model,
        tools=[get_order],
        system_prompt=f"Run {uuid.uuid4().hex}. You are a concise support agent.\n{HANDBOOK}",
        callback_handler=None,
    )
    result = {"model": model_id, "mode": mode, "repeat": repeat}
    try:
        for prompt in PROMPTS:
            agent(prompt)
    except Exception as error:
        code = getattr(error, "response", {}).get("Error", {}).get("Code", type(error).__name__)
        return result | {"error": code}
    usage = [c.usage for i in agent.event_loop_metrics.agent_invocations for c in i.cycles]
    return result | {
        "input": sum(u["inputTokens"] for u in usage),
        "cache_write": sum(u.get("cacheWriteInputTokens", 0) for u in usage),
        "cache_read": sum(u.get("cacheReadInputTokens", 0) for u in usage),
        "output": sum(u["outputTokens"] for u in usage),
    }


def cached_share(runs: list[dict]) -> str:
    if errors := {r["error"] for r in runs if "error" in r}:
        return ", ".join(sorted(errors))
    read = sum(r["cache_read"] for r in runs)
    return f"{read / sum(r['input'] + r['cache_write'] + r['cache_read'] for r in runs):.0%}"


def main() -> None:
    profiles: dict[str, str] = {}
    try:
        for n, model_id in enumerate(MODELS):
            profiles[model_id] = bedrock.create_inference_profile(
                inferenceProfileName=f"compare-models-{uuid.uuid4().hex[:8]}-{n}",
                modelSource={"copyFrom": f"arn:aws:bedrock:{region}:{account}:inference-profile/{model_id}"},
            )["inferenceProfileArn"]
        jobs = [(m, arn, mode, i) for m, arn in profiles.items() for mode in MODES for i in range(REPEATS)]
        with ThreadPoolExecutor(max_workers=14) as pool:
            runs = list(pool.map(converse, jobs))
    finally:
        for arn in profiles.values():
            bedrock.delete_inference_profile(inferenceProfileIdentifier=arn)

    print("Share of input tokens read from cache\n")
    print("| Model | " + " | ".join(MODES) + " |\n|---|" + "---:|" * len(MODES))
    for m in MODELS:
        print(f"| {m} | " + " | ".join(cached_share([r for r in runs if (r["model"], r["mode"]) == (m, x)]) for x in MODES) + " |")
    (ROOT / "results/models.json").write_text(json.dumps(runs, indent=1))


if __name__ == "__main__":
    main()
