#!/usr/bin/env -S uv run --quiet --script
# /// script
# requires-python = ">=3.11"
# dependencies = ["boto3>=1.42"]
# ///
"""Run the same conversation against each deployed runtime in each mode and compare token usage.

  scripts/compare.py terraform=<runtime-arn> cdk=<runtime-arn> sst=<runtime-arn>
"""

import argparse
import json
import statistics
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import boto3
from botocore.config import Config
from botocore.exceptions import ClientError

PROMPTS = [
    "Can order A-1042 still be returned?",
    "How long would the refund take?",
    "What is the return window for category 40?",
    "And for category 75?",
    "Which of those two categories refunds faster?",
]
MODES = ["arn", "hook", "strategy"]
# USD per million tokens: Claude Sonnet 5.5 on Bedrock, EU cross-region profile. Check the current prices for your setup.
PRICES = {"input": 2.20, "cache_write": 2.75, "cache_read": 0.11, "output": 11.00}


def cost(tokens: dict, kinds=PRICES) -> float:
    return sum(tokens[k] * PRICES[k] for k in kinds) / 1e6


def invoke(arn: str, mode: str, prompts: list[str]) -> dict:
    client = boto3.client(
        "bedrock-agentcore", region_name=arn.split(":")[3], config=Config(read_timeout=180, retries={"max_attempts": 1})
    )
    run_id = uuid.uuid4().hex
    response = client.invoke_agent_runtime(
        agentRuntimeArn=arn,
        runtimeSessionId=f"compare-{mode}-{run_id}",
        payload=json.dumps({"mode": mode, "run_id": run_id, "prompts": prompts}).encode(),
    )
    return json.loads(response["response"].read())


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("targets", nargs="+", metavar="name=runtime-arn")
    parser.add_argument("--repeats", type=int, default=3)
    parser.add_argument("--output", type=Path, default=Path("results/results.json"))
    args = parser.parse_args()
    targets = dict(t.split("=", 1) for t in args.targets)

    jobs = [(name, mode, i) for name in targets for mode in MODES for i in range(args.repeats)]
    with ThreadPoolExecutor(max_workers=9) as pool:
        replies = list(pool.map(lambda j: invoke(targets[j[0]], j[1], PROMPTS), jobs))

    runs = []
    print("| Stack | Mode | Model calls | Input | Cache write | Cache read | Output | Input-side cost |")
    print("|---|---|---:|---:|---:|---:|---:|---:|")
    for name in targets:
        for mode in MODES:
            group = []
            for (n, m, i), reply in zip(jobs, replies):
                if (n, m) != (name, mode):
                    continue
                # Keep account ids and profile ids out of anything you might publish.
                sent = ["application-inference-profile" if ":application-inference-profile/" in s else s
                        for s in reply["model_ids_sent"]]
                totals = {k: sum(c[k] for c in reply["calls"]) for k in PRICES}
                group.append({"stack": n, "mode": m, "repeat": i, "sent_to": sent, "calls": reply["calls"],
                              "totals": totals, "warned": bool(reply["warnings"]),
                              "input_side_usd": cost(totals, ("input", "cache_write", "cache_read")),
                              "total_usd": cost(totals)})
            runs += group
            mean = {k: statistics.mean(r["totals"][k] for r in group) for k in PRICES}
            calls = statistics.mean(len(r["calls"]) for r in group)
            print(f"| {name} | {mode} | {calls:.1f} | {mean['input']:,.0f} | {mean['cache_write']:,.0f} | "
                  f"{mean['cache_read']:,.0f} | {mean['output']:,.0f} | "
                  f"${statistics.mean(r['input_side_usd'] for r in group):.4f} |")

    for name, arn in targets.items():
        try:
            invoke(arn, "untagged", PROMPTS[:1])
            print(f"{name}: a call without the profile was ALLOWED")
        except ClientError as error:
            # The runtime hides the cause. Look for AccessDeniedException in its CloudWatch log group.
            print(f"{name}: a call without the profile failed ({type(error).__name__})")

    args.output.parent.mkdir(exist_ok=True)
    args.output.write_text(json.dumps(runs, indent=1))


if __name__ == "__main__":
    main()
