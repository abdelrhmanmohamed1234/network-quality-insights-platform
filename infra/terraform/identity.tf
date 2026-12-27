# Pod Identity: each pod gets only the AWS permissions it needs, without keys

module "ebs_csi_identity" {
  source  = "terraform-aws-modules/eks-pod-identity/aws"
  version = "~> 2.0"

  name                      = "${var.cluster_name}-ebs-csi"
  attach_aws_ebs_csi_policy = true
}

module "load_balancer_identity" {
  source  = "terraform-aws-modules/eks-pod-identity/aws"
  version = "~> 2.0"

  name                            = "${var.cluster_name}-load-balancer"
  attach_aws_lb_controller_policy = true

  associations = {
    main = {
      cluster_name    = module.eks.cluster_name
      namespace       = "kube-system"
      service_account = "aws-load-balancer-controller"
    }
  }
}

module "mlflow_identity" {
  source  = "terraform-aws-modules/eks-pod-identity/aws"
  version = "~> 2.0"

  name                 = "${var.cluster_name}-mlflow"
  attach_custom_policy = true

  policy_statements = [
    {
      sid       = "ListBucket"
      actions   = ["s3:ListBucket"]
      resources = [aws_s3_bucket.artifacts.arn]
    },
    {
      sid       = "ReadWriteModels"
      actions   = ["s3:GetObject", "s3:PutObject", "s3:DeleteObject"]
      resources = ["${aws_s3_bucket.artifacts.arn}/*"]
    },
  ]

  associations = {
    main = {
      cluster_name    = module.eks.cluster_name
      namespace       = "netq"
      service_account = "mlflow"
    }
  }
}

resource "aws_s3_bucket" "artifacts" {
  bucket        = var.artifacts_bucket
  force_destroy = true # terraform destroy also deletes the models
}

resource "aws_s3_bucket_public_access_block" "artifacts" {
  bucket                  = aws_s3_bucket.artifacts.id
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

module "runner_identity" {
  source  = "terraform-aws-modules/eks-pod-identity/aws"
  version = "~> 2.0"

  name                 = "${var.cluster_name}-runner"
  attach_custom_policy = true

  policy_statements = [
    {
      sid       = "ListBucket"
      actions   = ["s3:ListBucket"]
      resources = ["arn:aws:s3:::${var.dvc_bucket}"]
    },
    {
      sid       = "ReadWriteData"
      actions   = ["s3:GetObject", "s3:PutObject"]
      resources = ["arn:aws:s3:::${var.dvc_bucket}/*"]
    },
  ]

  associations = {
    main = {
      cluster_name    = module.eks.cluster_name
      namespace       = "arc-runners"
      service_account = "netq-eks-gha-rs-no-permission" # created by the runner chart
    }
  }
}
