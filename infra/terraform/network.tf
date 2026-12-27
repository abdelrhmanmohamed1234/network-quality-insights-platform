data "aws_availability_zones" "available" {
  state = "available"
}

module "vpc" {
  source  = "terraform-aws-modules/vpc/aws"
  version = "~> 6.0"

  name = "${var.cluster_name}-vpc"
  cidr = "10.0.0.0/16"
  azs  = slice(data.aws_availability_zones.available.names, 0, 2)

  private_subnets = ["10.0.0.0/20", "10.0.16.0/20"]    # nodes and pods
  public_subnets  = ["10.0.101.0/24", "10.0.102.0/24"] # load balancer and NAT

  enable_nat_gateway = true
  single_nat_gateway = true # one is enough here, and it is cheaper

  # The load balancer controller finds the subnets by these tags
  public_subnet_tags  = { "kubernetes.io/role/elb" = 1 }
  private_subnet_tags = { "kubernetes.io/role/internal-elb" = 1 }
}
