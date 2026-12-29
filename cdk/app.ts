import { App, CfnOutput, Stack, Tags } from "aws-cdk-lib";
import { CfnApplicationInferenceProfile } from "aws-cdk-lib/aws-bedrock";
import { CfnRuntime } from "aws-cdk-lib/aws-bedrockagentcore";
import { PolicyDocument, PolicyStatement, Role, ServicePrincipal } from "aws-cdk-lib/aws-iam";
import { Asset } from "aws-cdk-lib/aws-s3-assets";

const app = new App();
const name: string = app.node.getContext("name");
const modelId: string = app.node.getContext("modelId");
// "eu.anthropic.claude-sonnet-5-5" -> "anthropic.claude-sonnet-5-5"
const foundationModel = modelId.replace(/^(global|us|eu|apac|jp|au)\./, "");

const stack = new Stack(app, "ProfileCacheDemo", { env: { region: app.node.getContext("region") } });

Tags.of(app).add("Project", name);
// For example EXTRA_TAGS='{"Team":"support"}'
for (const [key, value] of Object.entries<string>(JSON.parse(process.env.EXTRA_TAGS ?? "{}"))) {
  Tags.of(app).add(key, value);
}

// The tagged profile. This is the resource that carries the cost tags for model usage.
const profile = new CfnApplicationInferenceProfile(stack, "Profile", {
  inferenceProfileName: `${name}-cdk`,
  description: "Tagged profile for the prompt caching demo",
  modelSource: {
    copyFrom: `arn:${stack.partition}:bedrock:${stack.region}:${stack.account}:inference-profile/${modelId}`,
  },
});

const code = new Asset(stack, "Code", { path: "../dist/agent.zip" });

const invoke = ["bedrock:InvokeModel", "bedrock:InvokeModelWithResponseStream"];
const role = new Role(stack, "Role", {
  assumedBy: new ServicePrincipal("bedrock-agentcore.amazonaws.com", {
    conditions: { StringEquals: { "aws:SourceAccount": stack.account } },
  }),
  // Inline policies are created with the role, so they exist before the runtime does.
  inlinePolicies: {
    agent: new PolicyDocument({
      statements: [
        new PolicyStatement({ actions: invoke, resources: [profile.attrInferenceProfileArn] }),
        // The underlying model is only reachable through the tagged profile, so untagged calls are refused.
        new PolicyStatement({
          actions: invoke,
          resources: [`arn:${stack.partition}:bedrock:*::foundation-model/${foundationModel}*`],
          conditions: { StringEquals: { "bedrock:InferenceProfileArn": profile.attrInferenceProfileArn } },
        }),
        new PolicyStatement({ actions: ["s3:GetObject"], resources: [code.bucket.arnForObjects(code.s3ObjectKey)] }),
        new PolicyStatement({
          actions: ["logs:CreateLogGroup", "logs:CreateLogStream", "logs:PutLogEvents", "logs:DescribeLogStreams", "logs:DescribeLogGroups"],
          resources: [`arn:${stack.partition}:logs:${stack.region}:${stack.account}:log-group:*`],
        }),
      ],
    }),
  },
});

const runtime = new CfnRuntime(stack, "Runtime", {
  agentRuntimeName: `${name.replaceAll("-", "_")}_cdk`,
  roleArn: role.roleArn,
  agentRuntimeArtifact: {
    codeConfiguration: {
      code: { s3: { bucket: code.s3BucketName, prefix: code.s3ObjectKey } },
      entryPoint: ["main.py"],
      runtime: "PYTHON_3_13",
    },
  },
  networkConfiguration: { networkMode: "PUBLIC" },
  environmentVariables: { MODEL_ID: modelId, INFERENCE_PROFILE_ARN: profile.attrInferenceProfileArn },
});

new CfnOutput(stack, "RuntimeArn", { value: runtime.attrAgentRuntimeArn });
new CfnOutput(stack, "InferenceProfileArn", { value: profile.attrInferenceProfileArn });
