variable "region" {
  type    = string
  default = "us-east-1"
}

variable "cluster_name" {
  type    = string
  default = "netq"
}

variable "artifacts_bucket" {
  description = "S3 bucket for the MLflow models, also used in k8s/overlays/eks"
  type        = string
  default     = "netq-mlflow-cd5c62c3"
}

variable "domain" {
  description = "Domain registered in Route 53, empty to use the load balancer address"
  type        = string
  default     = ""
}
