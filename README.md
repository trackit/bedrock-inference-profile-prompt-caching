# Bedrock inference profiles and prompt caching in Strands

When you pass an Amazon Bedrock **application inference profile** ARN to [Strands](https://strandsagents.com), Strands no
longer knows which model it is calling. With Claude and Amazon Nova, that turns off automatic **prompt caching**.

This repository shows the problem, compares two fixes across eight models, and deploys a working agent on Amazon Bedrock
AgentCore with [Terraform](terraform), [AWS CDK](cdk) or [SST](sst).

## The problem

An application inference profile is one way to see what each application spends on Bedrock. You tag the profile and call
the model through its ARN:

```python
BedrockModel(model_id=profile_arn, cache_config=CacheConfig(strategy="auto"))
```

The ARN ends in an opaque ID, such as `application-inference-profile/abc123def456`. Strands picks model-specific settings
from the model ID, so it can't tell which model this is and adds no cache points. The calls still succeed. Strands logs a
warning that the model "does not support automatic caching".

## Which models are affected

Share of input tokens read from cache, over the same five-question conversation:

| Model | ARN as model ID | ARN with `strategy="anthropic"` | ARN through the hook |
|---|---:|---:|---:|
| Claude Sonnet 5.5 | **0%** | 83% | 83% |
| Amazon Nova Pro | **0%** | request rejected | 66% |
| Amazon Nova 2 Lite | **0%** | request rejected | 82% |
| Amazon Ergo 1.0 | 82% | request rejected | 82% |
| OpenAI GPT-6.1 Sol | 83% | request rejected | 83% |
| OpenAI GPT-5.5 | 82% | request rejected | 82% |
| xAI Grok 4.7 | 80% | request rejected | 81% |
| Moonshot Kimi K3.1 | 82% | request rejected | 82% |

Claude and Nova only reported cached tokens when the request had cache points. Bedrock cached the other models without them. Raw data:
[`results/results.json`](results/results.json) for Claude and [`results/models.json`](results/models.json) for the rest.

## Two fixes

### Claude: set the cache strategy

Keep the ARN and choose the strategy yourself. This is the fix in the
[Strands documentation](https://strandsagents.com/docs/user-guide/sdk/model-providers/amazon-bedrock/):

```python
BedrockModel(model_id=profile_arn, cache_config=CacheConfig(strategy="anthropic"))
```

Strands still doesn't know the model, so with Strands 1.71.0 two other things are missing from the request: the error
status of failed tool calls, and the default output limit that Strands sets for Claude. You can set them yourself with
`include_tool_result_status=True` and `max_tokens`. `scripts/compare_requests.py` prints the differences. We haven't
measured their effect on answers.

### Nova, or to keep every model setting: swap the ARN in with a hook

Give Strands the real model ID, and swap in the ARN at the boto3 layer just before the request is sent
([`agent/inference_profile.py`](agent/inference_profile.py)):

```python
model = BedrockModel(model_id="eu.amazon.nova-2-lite-v1:0", cache_config=CacheConfig(strategy="auto"))

def use_profile(params, **_):
    params["modelId"] = profile_arn

for operation in ("Converse", "ConverseStream"):
    model.client.meta.events.register(f"provide-client-params.bedrock-runtime.{operation}", use_profile)
```

This works for all the models above. It relies on boto3 events, not on a Strands feature, so test it when you upgrade.

## What it cost with Claude

We ran the same five-question conversation (six model calls, a system prompt of about 4,800 tokens) three times per mode
on each stack, 27 conversations in all. Token counts are averages per conversation.

| Stack | Mode | Input | Cache write | Cache read | Output | Input-side cost |
|---|---|---:|---:|---:|---:|---:|
| Terraform | ARN as model ID | 30,129 | 0 | 0 | 301 | $0.0663 |
| Terraform | **boto3 hook** | 22 | 5,185 | 24,961 | 324 | **$0.0171** |
| Terraform | `strategy="anthropic"` | 22 | 5,184 | 24,952 | 303 | $0.0170 |
| CDK | ARN as model ID | 30,134 | 0 | 0 | 305 | $0.0663 |
| CDK | **boto3 hook** | 22 | 5,177 | 24,938 | 328 | **$0.0170** |
| CDK | `strategy="anthropic"` | 22 | 5,182 | 24,946 | 318 | $0.0170 |
| SST | ARN as model ID | 30,132 | 0 | 0 | 314 | $0.0663 |
| SST | **boto3 hook** | 22 | 5,178 | 24,944 | 305 | **$0.0170** |
| SST | `strategy="anthropic"` | 22 | 5,178 | 24,946 | 327 | $0.0170 |

Including output tokens, a conversation cost **$0.0697 with the ARN as model ID and $0.0205 with either fix**, or 3.4 times
more without caching. This is a small test agent with a long fixed prompt and short answers, which favors caching. Expect a
different gap with your own prompts.

- Every request in all three modes went to the application inference profile.
- The token totals match the CloudWatch metrics for each profile exactly.
- Raw data: [`results/results.json`](results/results.json).

Measured on 29 December 2026 in `eu-west-3` with Strands 1.71.0 and Claude Sonnet 5.5 (EU cross-region profile), at AWS
list prices per million tokens: $2.20 input, $2.75 cache write, $0.11 cache read, $11.00 output.

Tested with strands-agents 1.71.0, bedrock-agentcore 1.30.0, boto3 1.45.9, Terraform 1.14.3 with AWS provider 6.75.0,
aws-cdk-lib 2.280.0 with CDK CLI 2.1152.0, and SST 4.17.2.

## Run it yourself

You need [uv](https://docs.astral.sh/uv/), `zip`, AWS credentials, and access to Claude Sonnet 5.5 in Bedrock. Terraform
needs version 1.9 or later. CDK and SST need Node.js.

This creates billable resources. Run the matching destroy command when you're done.

Build the agent package once, then deploy one stack or all three. Each takes about five minutes.

```bash
scripts/build.sh
# Optional: your own tags. CDK and SST read EXTRA_TAGS, Terraform reads TF_VAR_extra_tags.
export EXTRA_TAGS='{"Team":"support","Environment":"demo"}'
export TF_VAR_extra_tags="$EXTRA_TAGS"
```

| | Deploy | Destroy |
|---|---|---|
| Terraform | `cd terraform && terraform init && terraform apply` | `terraform destroy` |
| CDK | `cd cdk && npm install && npx cdk bootstrap && npx cdk deploy` | `npx cdk destroy` |
| SST | `cd sst && npm install && npx sst deploy --stage demo` | `npx sst remove --stage demo` |

`cdk bootstrap` is only needed once per account and region. SST also creates its own state and asset buckets on first use.
Neither destroy command removes those.

Compare the modes, using the runtime ARN that each deployment prints. It takes about 40 seconds:

```bash
export AWS_REGION=eu-west-3
scripts/compare.py terraform=<runtime-arn> cdk=<runtime-arn> sst=<runtime-arn>
```

Two more scripts run locally, without deploying anything:

```bash
scripts/compare_models.py     # calls seven more models through temporary inference profiles, then deletes the profiles
scripts/compare_requests.py   # prints how the requests differ, without calling AWS
```

To use another region or model, change `terraform/variables.tf`, `cdk/cdk.json` and `sst/sst.config.ts`, and the prices
in `scripts/compare.py`.

## Good to know

- **Activate your tags.** Tags only show up in Cost Explorer once you activate them as cost allocation tags in the AWS
  Billing console, and [activation is not retroactive](https://docs.aws.amazon.com/bedrock/latest/userguide/cost-mgmt-best-practices.html).
- **Inference profiles aren't the only option.** AWS lists
  [other ways to attribute Bedrock costs](https://docs.aws.amazon.com/bedrock/latest/userguide/cost-management.html), for
  example by the IAM identity that makes the call.
- **Check your own agent.** With Claude, `cacheReadInputTokens` should be above zero from the second model call.
- **Update your dashboards.** Bedrock publishes CloudWatch metrics under the profile ID, not the model ID.
- **Enforce the profile.** The IAM policy here only allows the model through the tagged profile
  (`bedrock:InferenceProfileArn`), so an untagged call gets `AccessDeniedException`.
- **Validate names early in Terraform.** Bedrock checks the profile's name and description only on creation, so a comma
  in the description passes `plan` and fails `apply`. The `precondition` blocks in
  [`terraform/main.tf`](terraform/main.tf) catch it at plan time.

## License

[MIT](LICENSE)
