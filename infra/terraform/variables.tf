variable "region" {
  type    = string
  default = "us-east-1"
}

variable "cluster_name" {
  type    = string
  default = "netq"
}

variable "artifacts_bucket" {
  description = "S3 bucket for the MLflow models, also used in k8s/app/mlflow.yaml"
  type        = string
  default     = "netq-mlflow-cd5c62c3"
}

variable "dvc_bucket" {
  description = "Existing S3 bucket with the training data. It is not created or deleted here."
  type        = string
  default     = "netq-dvc-cd5c62c3"
}
