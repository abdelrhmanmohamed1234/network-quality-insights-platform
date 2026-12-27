module "eks" {
  source  = "terraform-aws-modules/eks/aws"
  version = "~> 21.0"

  name               = var.cluster_name
  kubernetes_version = "1.36"

  vpc_id     = module.vpc.vpc_id
  subnet_ids = module.vpc.private_subnets

  endpoint_public_access                   = true
  enable_cluster_creator_admin_permissions = true

  addons = {
    vpc-cni                = { before_compute = true }
    eks-pod-identity-agent = { before_compute = true }
    kube-proxy             = {}
    coredns                = {}
    aws-ebs-csi-driver = {
      pod_identity_association = [{
        role_arn        = module.ebs_csi_identity.iam_role_arn
        service_account = "ebs-csi-controller-sa"
      }]
    }
  }

  eks_managed_node_groups = {
    # Argo CD, monitoring, MLflow, Postgres and everything else
    platform = {
      instance_types = ["t3.xlarge"] # 4 vCPU, 16 GB
      min_size       = 1
      desired_size   = 1
      max_size       = 2
      labels         = { workload = "platform" }
    }

    # Only the API and Nginx. The taint keeps all other pods away.
    app = {
      instance_types = ["t3.large"] # 2 vCPU, 8 GB
      min_size       = 2
      desired_size   = 2
      max_size       = 4
      labels         = { workload = "app" }
      taints = {
        app = {
          key    = "workload"
          value  = "app"
          effect = "NO_SCHEDULE"
        }
      }
    }
  }
}
