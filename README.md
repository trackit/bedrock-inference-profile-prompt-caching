# Bedrock inference profiles without losing prompt caching

A [Strands](https://strandsagents.com) agent on Amazon Bedrock AgentCore that calls Claude through a tagged
**application inference profile** and still gets **prompt caching**. The same example is deployed three ways:
[Terraform](terraform), [AWS CDK](cdk) and [SST](sst).

## The problem

You can't tag a Bedrock model call. To split your Bedrock bill by team, application, environment or customer, you create
an application inference profile, tag it, and call the model through the profile's ARN.

The obvious way to do that in Strands turns prompt caching off:

```python
BedrockModel(model_id=profile_arn, cache_config=CacheConfig(strategy="auto"))
```

`strategy="auto"` uses the model ID to decide whether the model supports caching. A profile ARN ends in an opaque ID,
such as `application-inference-profile/abc123def456`, so Strands can't tell that Claude is behind it and adds no cache
points. The calls still succeed. The only sign is a logged warning that the model "does not support automatic caching".

## The fix

Give Strands the real model ID, and swap in the ARN at the boto3 layer just before the request is sent
([`agent/inference_profile.py`](agent/inference_profile.py)):

```python
model = BedrockModel(model_id="eu.anthropic.claude-sonnet-5-5", cache_config=CacheConfig(strategy="auto"))

def use_profile(params, **_):
    params["modelId"] = profile_arn

for operation in ("Converse", "ConverseStream"):
    model.client.meta.events.register(f"provide-client-params.bedrock-runtime.{operation}", use_profile)
```

If you only use Claude and only need caching, `CacheConfig(strategy="anthropic")` with the ARN as `model_id` also works.
We prefer the hook because Strands uses the model ID for other decisions too, such as how it formats tool results.

## Results

We ran the same five-question conversation (six model calls, a system prompt of about 4,800 tokens) three times per mode
on each stack, 27 conversations in all. Token counts are averages per conversation.

| Stack | Mode | Input | Cache write | Cache read | Output | Input-side cost |
|---|---|---:|---:|---:|---:|---:|
| Terraform | ARN as model ID | 30,129 | 0 | 0 | 301 | $0.0663 |
| Terraform | **boto3 hook** | 22 | 5,185 | 24,961 | 324 | **$0.0171** |
| Terraform | forced strategy | 22 | 5,184 | 24,952 | 303 | $0.0170 |
| CDK | ARN as model ID | 30,134 | 0 | 0 | 305 | $0.0663 |
| CDK | **boto3 hook** | 22 | 5,177 | 24,938 | 328 | **$0.0170** |
| CDK | forced strategy | 22 | 5,182 | 24,946 | 318 | $0.0170 |
| SST | ARN as model ID | 30,132 | 0 | 0 | 314 | $0.0663 |
| SST | **boto3 hook** | 22 | 5,178 | 24,944 | 305 | **$0.0170** |
| SST | forced strategy | 22 | 5,178 | 24,946 | 327 | $0.0170 |

Including output tokens, a conversation cost **$0.0697 with the ARN as model ID and $0.0205 with the hook: 3.4 times
more for the same questions**. Your ratio depends on your prompt: a long, stable system prompt and
many turns widen the gap, and short prompts or long answers narrow it.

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

To use another region or model, change `terraform/variables.tf`, `cdk/cdk.json` and `sst/sst.config.ts`, and the prices
in `scripts/compare.py`.

## Good to know

- **Check your own agent.** `cacheReadInputTokens` should be above zero from the second model call.
- **Update your dashboards.** Bedrock publishes CloudWatch metrics under the profile ID, not the model ID.
- **Enforce the profile.** The IAM policy here only allows the model through the tagged profile
  (`bedrock:InferenceProfileArn`), so an untagged call gets `AccessDeniedException`.
- **Validate names early in Terraform.** Bedrock checks the profile's name and description only on creation, so a comma
  in the description passes `plan` and fails `apply`. The `precondition` blocks in
  [`terraform/main.tf`](terraform/main.tf) catch it at plan time.
- **Which models are affected.** Models that need explicit cache points: we also saw Amazon Nova Pro and Nova 2 Lite
  lose all caching with the ARN as model ID, and the hook fixed it. GPT-6.1 Sol, GPT-5.5, Grok 4.7, Kimi K3.1 and Amazon
  Ergo 1.0 kept their caching either way, because Bedrock caches them automatically. Don't use the forced
  `strategy="anthropic"` outside Claude: all seven of these models rejected the request.

## License

[MIT](LICENSE)
