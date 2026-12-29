output "runtime_arn" {
  value = aws_bedrockagentcore_agent_runtime.this.agent_runtime_arn
}

output "inference_profile_arn" {
  value = aws_bedrock_inference_profile.this.arn
}
