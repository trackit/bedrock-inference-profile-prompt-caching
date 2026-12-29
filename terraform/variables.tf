variable "name" {
  description = "Prefix for resource names."
  type        = string
  default     = "profile-cache-demo"
}

variable "region" {
  type    = string
  default = "eu-west-3"
}

variable "model_id" {
  description = "System inference profile to copy. Strands also uses this id to work out what the model supports."
  type        = string
  default     = "eu.anthropic.claude-sonnet-5-5"
}

variable "profile_description" {
  type    = string
  default = "Tagged profile for the prompt caching demo"
}

variable "extra_tags" {
  description = "Extra tags for every resource, for example your cost allocation tags."
  type        = map(string)
  default     = {}
}

variable "package" {
  description = "Agent package made by scripts/build.sh."
  type        = string
  default     = "../dist/agent.zip"
}
