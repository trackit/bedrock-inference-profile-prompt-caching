/// <reference path="./.sst/platform/config.d.ts" />

const name = "profile-cache-demo";
const region = "eu-west-3";
const modelId = "eu.anthropic.claude-sonnet-5-5";
// "eu.anthropic.claude-sonnet-5-5" -> "anthropic.claude-sonnet-5-5"
const foundationModel = modelId.replace(/^(global|us|eu|apac|jp|au)\./, "");

export default $config({
  app() {
    // For example EXTRA_TAGS='{"Team":"support"}'
    const extraTags = JSON.parse(process.env.EXTRA_TAGS ?? "{}");
    return {
      name,
      home: "aws",
      removal: "remove",
      providers: { aws: { region, defaultTags: { tags: { Project: name, ...extraTags } } } },
    };
  },
  async run() {
    const { accountId } = await aws.getCallerIdentity();
    const { partition } = await aws.getPartition();

    // The tagged profile. This is the resource that carries the cost tags for model usage.
    const profile = new aws.bedrock.InferenceProfile("Profile", {
      name: `${name}-sst`,
      description: "Tagged profile for the prompt caching demo",
      modelSource: {
        copyFrom: `arn:${partition}:bedrock:${region}:${accountId}:inference-profile/${modelId}`,
      },
    });

    const bucket = new aws.s3.Bucket("Code", { forceDestroy: true });
    const code = new aws.s3.BucketObjectv2("Package", {
      bucket: bucket.id,
      key: "agent.zip",
      source: $asset("../dist/agent.zip"),
    });

    const invoke = ["bedrock:InvokeModel", "bedrock:InvokeModelWithResponseStream"];
    const role = new aws.iam.Role("Role", {
      assumeRolePolicy: aws.iam.getPolicyDocumentOutput({
        statements: [
          {
            actions: ["sts:AssumeRole"],
            principals: [{ type: "Service", identifiers: ["bedrock-agentcore.amazonaws.com"] }],
            conditions: [{ test: "StringEquals", variable: "aws:SourceAccount", values: [accountId] }],
          },
        ],
      }).json,
    });
    const policy = new aws.iam.RolePolicy("Policy", {
      role: role.id,
      policy: aws.iam.getPolicyDocumentOutput({
        statements: [
          { actions: invoke, resources: [profile.arn] },
          // The underlying model is only reachable through the tagged profile, so untagged calls are refused.
          {
            actions: invoke,
            resources: [`arn:${partition}:bedrock:*::foundation-model/${foundationModel}*`],
            conditions: [{ test: "StringEquals", variable: "bedrock:InferenceProfileArn", values: [profile.arn] }],
          },
          { actions: ["s3:GetObject"], resources: [$interpolate`${bucket.arn}/*`] },
          {
            actions: ["logs:CreateLogGroup", "logs:CreateLogStream", "logs:PutLogEvents", "logs:DescribeLogStreams", "logs:DescribeLogGroups"],
            resources: [`arn:${partition}:logs:${region}:${accountId}:log-group:*`],
          },
        ],
      }).json,
    });

    const runtime = new aws.bedrock.AgentcoreAgentRuntime(
      "Runtime",
      {
        agentRuntimeName: `${name.replaceAll("-", "_")}_sst`,
        roleArn: role.arn,
        agentRuntimeArtifact: {
          codeConfiguration: {
            code: { s3: { bucket: bucket.id, prefix: code.key } },
            entryPoints: ["main.py"],
            runtime: "PYTHON_3_13",
          },
        },
        networkConfiguration: { networkMode: "PUBLIC" },
        environmentVariables: { MODEL_ID: modelId, INFERENCE_PROFILE_ARN: profile.arn },
      },
      { dependsOn: [policy] },
    );

    return { runtimeArn: runtime.agentRuntimeArn, inferenceProfileArn: profile.arn };
  },
});
