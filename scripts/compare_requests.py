#!/usr/bin/env -S uv run --quiet --script
# /// script
# requires-python = ">=3.11"
# dependencies = ["strands-agents==1.71.0"]
# ///
"""Show what else changes in the request when Strands only sees a profile ARN. Makes no AWS calls.
"""

import difflib
import json
import logging

import boto3
from strands.models import BedrockModel, CacheConfig

ARN = "arn:aws:bedrock:eu-west-3:111122223333:application-inference-profile/abc123def456"
SESSION = boto3.Session(aws_access_key_id="unused", aws_secret_access_key="unused", region_name="eu-west-3")
TOOLS = [{"name": "get_order", "description": "Look up an order", "inputSchema": {"json": {"type": "object", "properties": {}}}}]
MESSAGES = [
    {"role": "user", "content": [{"text": "Can order A-1042 be returned?"}]},
    {"role": "assistant", "content": [{"toolUse": {"toolUseId": "1", "name": "get_order", "input": {}}}]},
    {"role": "user", "content": [{"toolResult": {"toolUseId": "1", "status": "error", "content": [{"text": "timeout"}]}}]},
]


def request(model_id: str, strategy: str) -> list[str]:
    model = BedrockModel(model_id=model_id, boto_session=SESSION, cache_config=CacheConfig(strategy=strategy))
    body = model.format_request(json.loads(json.dumps(MESSAGES)), TOOLS, [{"text": "You are a support agent."}])
    del body["modelId"]
    return json.dumps(body, indent=1, sort_keys=True).splitlines()


logging.disable(logging.CRITICAL)
for model_id in ("eu.anthropic.claude-sonnet-5-5", "eu.amazon.nova-2-lite-v1:0"):
    print(f"\n{model_id}: real model ID (-) compared with the ARN and strategy='anthropic' (+)")
    diff = list(difflib.unified_diff(request(model_id, "auto"), request(ARN, "anthropic"), lineterm="", n=1))[2:]
    print("\n".join(diff) or "no difference")
