#!/usr/bin/env bash
# Create the secrets that must never be in Git. Safe to run again.
set -euo pipefail

GITHUB_USER=abdelrhmanmohamed1234
REPO_URL=https://github.com/$GITHUB_USER/network-quality-insights-platform.git
kubectl config use-context netq-eks

# Fine-grained token for this repository, with read and write access to:
#   Contents   (Argo CD reads the manifests)
#   Actions    (the drift check starts the training)
#   Administration (registers the runners)
read -rsp "Fine-grained token for the repository: " REPO_TOKEN; echo
read -rsp "Classic token with read:packages: " PACKAGES_TOKEN; echo

kubectl create namespace netq --dry-run=client -o yaml | kubectl apply -f -

# Keep the existing password, because Postgres stores it in its volume
if ! kubectl -n netq get secret netq-db >/dev/null 2>&1; then
  kubectl -n netq create secret generic netq-db \
    --from-file=POSTGRES_PASSWORD=<(openssl rand -hex 16 | tr -d '\n')
fi

kubectl -n netq create secret docker-registry ghcr \
  --docker-server=ghcr.io --docker-username="$GITHUB_USER" \
  --docker-password="$PACKAGES_TOKEN" --dry-run=client -o yaml | kubectl apply -f -

# Lets Argo CD read the private repository
kubectl -n argocd create secret generic netq-repo \
  --from-literal=type=git --from-literal=url="$REPO_URL" \
  --from-literal=username="$GITHUB_USER" --from-literal=password="$REPO_TOKEN" \
  --dry-run=client -o yaml | kubectl apply -f -
kubectl -n argocd label secret netq-repo \
  argocd.argoproj.io/secret-type=repository --overwrite

# Random Grafana password, kept if it already exists
kubectl create namespace monitoring --dry-run=client -o yaml | kubectl apply -f -
if ! kubectl -n monitoring get secret grafana-admin >/dev/null 2>&1; then
  kubectl -n monitoring create secret generic grafana-admin --from-literal=user=admin \
    --from-file=password=<(openssl rand -hex 12 | tr -d '\n')
fi

# Lets the drift check start the training workflow
kubectl -n netq create secret generic github-dispatch \
  --from-literal=token="$REPO_TOKEN" --dry-run=client -o yaml | kubectl apply -f -

# Lets the runner controller register runners
kubectl create namespace arc-runners --dry-run=client -o yaml | kubectl apply -f -
kubectl -n arc-runners create secret generic github-runner \
  --from-literal=github_token="$REPO_TOKEN" --dry-run=client -o yaml | kubectl apply -f -

echo "Secrets are ready."
