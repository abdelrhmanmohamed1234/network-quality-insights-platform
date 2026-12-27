# The base that everything else needs. Argo CD installs the rest from Git.

resource "helm_release" "load_balancer_controller" {
  name       = "aws-load-balancer-controller"
  repository = "https://aws.github.io/eks-charts"
  chart      = "aws-load-balancer-controller"
  version    = "3.8.0"
  namespace  = "kube-system"

  values = [yamlencode({
    clusterName  = module.eks.cluster_name
    region       = var.region
    vpcId        = module.vpc.vpc_id
    replicaCount = 1
    # Only Ingress is used, so do not take over Services
    enableServiceMutatorWebhook = false
  })]

  depends_on = [module.eks, module.load_balancer_identity]
}

resource "helm_release" "argocd" {
  name             = "argocd"
  repository       = "https://argoproj.github.io/argo-helm"
  chart            = "argo-cd"
  version          = "8.5.0"
  namespace        = "argocd"
  create_namespace = true
  timeout          = 900

  values = [yamlencode({
    dex           = { enabled = false }
    notifications = { enabled = false }
    configs = {
      cm = {
        # The built-in rule waits forever, because "Stopped" is False on a running model
        "resource.customizations.health.serving.kserve.io_InferenceService" = <<-LUA
          local conditions = obj.status and obj.status.conditions or {}
          for _, condition in ipairs(conditions) do
            if condition.type == "Ready" and condition.status == "True" then
              return {status = "Healthy", message = "The model is ready"}
            elseif condition.type == "Ready" and condition.status == "False" then
              return {status = "Degraded", message = condition.message or "The model is not ready"}
            end
          end
          return {status = "Progressing", message = "Waiting for the model"}
        LUA
      }
    }
  })]

  depends_on = [helm_release.load_balancer_controller]
}

output "kubeconfig_command" {
  value = "aws eks update-kubeconfig --region ${var.region} --name ${module.eks.cluster_name} --alias netq-eks"
}
