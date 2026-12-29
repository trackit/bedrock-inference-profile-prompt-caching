"""Send Bedrock calls through an application inference profile without hiding the model id from Strands."""

from strands.models import BedrockModel


def route_through_profile(model: BedrockModel, profile_arn: str) -> BedrockModel:
    """Swap the profile ARN in at the boto3 layer, after Strands has built the request."""

    def use_profile(params, **_):
        params["modelId"] = profile_arn

    for operation in ("Converse", "ConverseStream"):
        model.client.meta.events.register(f"provide-client-params.bedrock-runtime.{operation}", use_profile)
    return model
