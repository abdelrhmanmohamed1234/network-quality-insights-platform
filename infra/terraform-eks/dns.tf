# Optional. Set var.domain after the domain is registered in Route 53, then
# apply again. Registering creates the hosted zone, so it is only read here.

locals {
  dns = var.domain == "" ? 0 : 1
}

data "aws_route53_zone" "main" {
  count = local.dns
  name  = var.domain
}

# One free certificate for the domain and all its subdomains
resource "aws_acm_certificate" "main" {
  count                     = local.dns
  domain_name               = var.domain
  subject_alternative_names = ["*.${var.domain}"]
  validation_method         = "DNS"

  lifecycle {
    create_before_destroy = true
  }
}

# The domain and the wildcard share one validation record
resource "aws_route53_record" "validation" {
  count           = local.dns
  zone_id         = data.aws_route53_zone.main[0].zone_id
  name            = tolist(aws_acm_certificate.main[0].domain_validation_options)[0].resource_record_name
  type            = tolist(aws_acm_certificate.main[0].domain_validation_options)[0].resource_record_type
  records         = [tolist(aws_acm_certificate.main[0].domain_validation_options)[0].resource_record_value]
  ttl             = 60
  allow_overwrite = true
}

resource "aws_acm_certificate_validation" "main" {
  count                   = local.dns
  certificate_arn         = aws_acm_certificate.main[0].arn
  validation_record_fqdns = [aws_route53_record.validation[0].fqdn]
}

module "external_dns_identity" {
  source  = "terraform-aws-modules/eks-pod-identity/aws"
  version = "~> 2.0"
  count   = local.dns

  name                          = "${var.cluster_name}-external-dns"
  attach_external_dns_policy    = true
  external_dns_hosted_zone_arns = [data.aws_route53_zone.main[0].arn]

  associations = {
    main = {
      cluster_name    = module.eks.cluster_name
      namespace       = "kube-system"
      service_account = "external-dns"
    }
  }
}

# Creates the DNS records from the host names in the Ingress objects
resource "helm_release" "external_dns" {
  count      = local.dns
  name       = "external-dns"
  repository = "https://kubernetes-sigs.github.io/external-dns"
  chart      = "external-dns"
  version    = "1.24.0"
  namespace  = "kube-system"

  values = [yamlencode({
    provider      = { name = "aws" }
    sources       = ["ingress"]
    domainFilters = [var.domain]
    policy        = "sync" # also delete records that are no longer used
    txtOwnerId    = var.cluster_name
    env           = [{ name = "AWS_DEFAULT_REGION", value = var.region }]
  })]

  depends_on = [module.eks, module.external_dns_identity]
}
