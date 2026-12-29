provider "aws" {
  region = var.region

  default_tags {
    tags = merge({ Project = var.name }, var.extra_tags)
  }
}

data "aws_caller_identity" "current" {}
data "aws_partition" "current" {}

locals {
  account_id   = data.aws_caller_identity.current.account_id
  partition    = data.aws_partition.current.partition
  profile_name = "${var.name}-terraform"

  # "eu.anthropic.claude-sonnet-5-5" -> "anthropic.claude-sonnet-5-5"
  foundation_model = replace(var.model_id, "/^(global|us|eu|apac|jp|au)\\./", "")
}

# The tagged profile. This is the resource that carries the cost tags for model usage.
resource "aws_bedrock_inference_profile" "this" {
  name        = local.profile_name
  description = var.profile_description

  model_source {
    copy_from = "arn:${local.partition}:bedrock:${var.region}:${local.account_id}:inference-profile/${var.model_id}"
  }

  # Bedrock only checks these patterns when it creates the profile, so without this `plan` passes and `apply` fails.
  lifecycle {
    precondition {
      condition     = length(local.profile_name) <= 64 && can(regex("^([0-9a-zA-Z][ _-]?)+$", local.profile_name))
      error_message = "The profile name allows letters, digits and single spaces, underscores or hyphens, 64 characters at most."
    }
    precondition {
      condition     = can(regex("^([0-9a-zA-Z:.][ _-]?)+$", var.profile_description))
      error_message = "The profile description allows letters, digits, colons, periods and single spaces, underscores or hyphens. No commas or apostrophes."
    }
  }
}

resource "aws_s3_bucket" "code" {
  bucket_prefix = "${substr(var.name, 0, 30)}-tf-"
  force_destroy = true
}

resource "aws_s3_object" "code" {
  bucket      = aws_s3_bucket.code.id
  key         = "agent-${filemd5(var.package)}.zip"
  source      = var.package
  source_hash = filemd5(var.package)
}

data "aws_iam_policy_document" "assume" {
  statement {
    actions = ["sts:AssumeRole"]
    principals {
      type        = "Service"
      identifiers = ["bedrock-agentcore.amazonaws.com"]
    }
    condition {
      test     = "StringEquals"
      variable = "aws:SourceAccount"
      values   = [local.account_id]
    }
  }
}

data "aws_iam_policy_document" "agent" {
  statement {
    sid       = "InvokeTaggedProfile"
    actions   = ["bedrock:InvokeModel", "bedrock:InvokeModelWithResponseStream"]
    resources = [aws_bedrock_inference_profile.this.arn]
  }

  # The underlying model is only reachable through the tagged profile, so untagged calls are refused.
  statement {
    sid       = "InvokeModelOnlyThroughProfile"
    actions   = ["bedrock:InvokeModel", "bedrock:InvokeModelWithResponseStream"]
    resources = ["arn:${local.partition}:bedrock:*::foundation-model/${local.foundation_model}*"]
    condition {
      test     = "StringEquals"
      variable = "bedrock:InferenceProfileArn"
      values   = [aws_bedrock_inference_profile.this.arn]
    }
  }

  statement {
    sid       = "ReadCode"
    actions   = ["s3:GetObject"]
    resources = ["${aws_s3_bucket.code.arn}/*"]
  }

  statement {
    sid       = "WriteLogs"
    actions   = ["logs:CreateLogGroup", "logs:CreateLogStream", "logs:PutLogEvents", "logs:DescribeLogStreams", "logs:DescribeLogGroups"]
    resources = ["arn:${local.partition}:logs:${var.region}:${local.account_id}:log-group:*"]
  }
}

resource "aws_iam_role" "agent" {
  name_prefix        = "${substr(var.name, 0, 30)}-tf-"
  assume_role_policy = data.aws_iam_policy_document.assume.json
}

resource "aws_iam_role_policy" "agent" {
  role   = aws_iam_role.agent.id
  policy = data.aws_iam_policy_document.agent.json
}

resource "aws_bedrockagentcore_agent_runtime" "this" {
  agent_runtime_name = "${replace(var.name, "-", "_")}_terraform"
  role_arn           = aws_iam_role.agent.arn

  agent_runtime_artifact {
    code_configuration {
      entry_point = ["main.py"]
      runtime     = "PYTHON_3_13"
      code {
        s3 {
          bucket = aws_s3_bucket.code.id
          prefix = aws_s3_object.code.key
        }
      }
    }
  }

  network_configuration {
    network_mode = "PUBLIC"
  }

  environment_variables = {
    MODEL_ID              = var.model_id
    INFERENCE_PROFILE_ARN = aws_bedrock_inference_profile.this.arn
  }

  depends_on = [aws_iam_role_policy.agent]
}
