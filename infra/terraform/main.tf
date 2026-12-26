terraform {
  required_version = ">= 1.9"

  required_providers {
    kind = {
      source  = "tehcyx/kind"
      version = "~> 0.9"
    }
    helm = {
      source  = "hashicorp/helm"
      version = "~> 3.0"
    }
  }
}

resource "kind_cluster" "netq" {
  name           = "netq"
  wait_for_ready = true

  kind_config {
    kind        = "Cluster"
    api_version = "kind.x-k8s.io/v1alpha4"

    node {
      role = "control-plane"

      # Host ports for the NodePort services, open on this machine only
      extra_port_mappings {
        container_port = 30080 # Nginx
        host_port      = 8080
        listen_address = "127.0.0.1"
      }

      extra_port_mappings {
        container_port = 30443 # Argo CD
        host_port      = 8443
        listen_address = "127.0.0.1"
      }

      extra_port_mappings {
        container_port = 30300 # Grafana
        host_port      = 3000
        listen_address = "127.0.0.1"
      }

      extra_port_mappings {
        container_port = 30686 # Jaeger
        host_port      = 16686
        listen_address = "127.0.0.1"
      }
    }
  }
}

provider "helm" {
  kubernetes = {
    host                   = kind_cluster.netq.endpoint
    client_certificate     = kind_cluster.netq.client_certificate
    client_key             = kind_cluster.netq.client_key
    cluster_ca_certificate = kind_cluster.netq.cluster_ca_certificate
  }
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
    server = {
      service = {
        type          = "NodePort"
        nodePortHttps = 30443
        nodePortHttp  = 30081 # the chart default, 30080, is used by Nginx
      }
    }
    # Not used here, disabled to save memory
    dex           = { enabled = false }
    notifications = { enabled = false }
  })]
}
