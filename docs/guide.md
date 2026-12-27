# Step-by-step guide

How the project was built, in order, and how to work on it. For each step: the goal, how it works, the files, and how to check it.

**Build:** [1. Data](#1-data) · [2. Training](#2-training-and-the-model-registry) · [3. API](#3-api) · [4. Containers](#4-containers) · [5. AWS](#5-aws-and-eks) · [6. Argo CD](#6-gitops-with-argo-cd) · [7. Model serving](#7-model-serving-with-kserve) · [8. CI/CD](#8-cicd-with-runners-in-the-cluster) · [9. Monitoring](#9-monitoring-and-tracing) · [10. Drift](#10-drift-and-retraining)

**Work on it:** [Daily work](#daily-work) · [Load test](#load-test) · [Drift demo](#drift-demo) · [Failure drill](#failure-drill) · [Problems and solutions](#problems-and-solutions)

---

## 1. Data

**Goal:** realistic sessions with a pattern that a model can learn.

1. `generate_data.py` creates 50,000 sessions over 180 days. Latency and throughput follow the distributions of a real dataset, and are related: high latency often comes with low throughput.
2. A formula gives each session a drop probability. High latency, low throughput and peak hours (19 to 23) raise it. The result is then drawn at random, so no model can be perfect.
3. The script adds errors on purpose: 1% missing latency, 0.5% negative throughput, 1% duplicates.
4. `clean_data.py` removes duplicates, turns impossible values into missing ones, and adds the `hour`. Missing values are filled later, inside the training pipeline, so the test data does not influence training.

**DVC** connects the steps in `dvc.yaml` and stores the data in S3. Git keeps `dvc.lock`, with the hash of each file.

```bash
cd data_stack
dvc repro      # runs only the steps whose inputs changed
dvc push       # uploads the data to S3
dvc pull       # downloads the data of the current commit
```

**Check:** `rows=50500 drop_rate=0.080`, and 50,000 rows after cleaning.

## 2. Training and the model registry

**Goal:** choose the best model fairly, and store it with its history.

`train.py` does this:

1. **Split by time.** The oldest 80% is for training, the newest 20% for the final test.
2. **Tune four models.** Optuna tries 25 settings for each one, scored by PR-AUC on four time-based folds.
3. **Choose the threshold** with the best F1 on the validation folds, not on the test data.
4. **Export to ONNX**, and stop if its output differs from the original model.
5. **Register** the model in MLflow with its parameters, metrics and threshold.
6. **Promote only if better.** The new model and the champion are scored on the same test data. The alias `champion` moves only if the new PR-AUC is higher by more than 0.001.
7. **Save the training profile.** `reference.json` describes the data, for the drift check.

```bash
MLFLOW_TRACKING_URI=http://localhost:5000 python train.py
```

**Check:** in MLflow, `netq-drop` has a version with the alias `champion`.

## 3. API

**Goal:** return a prediction, and keep a record of it.

| File | Job |
|---|---|
| `main.py` | The endpoints and the input checks |
| `model.py` | Finds the `champion` in MLflow, downloads it, and runs it with ONNX Runtime |
| `store.py` | Saves predictions in Postgres, and counts them for `/stats` |
| `telemetry.py` | Metrics for Prometheus and traces for Jaeger |
| `drift.py` | The drift check, a separate job in the same image |

- The model loads once, at the start. Without a model the API does not start, so Kubernetes never sends it traffic.
- If the database fails, `/predict` still answers. Only the record is lost.

```bash
cd serving_stack/api
pip install -r requirements-dev.txt
python -m pytest
```

The tests use a fake model and a fake database, so they need neither MLflow nor Postgres.

## 4. Containers

**Goal:** a small image that is safe to run.

- It starts from `python:3.13-slim` and contains only the serving libraries.
- `pip` is removed after the installation. The API does not need it, and it brought five vulnerable libraries.
- It runs as user `10001`, not root.

`docker-compose.yml` starts Postgres, MLflow, the API and Nginx in the right order. This is the way to run the project on a laptop. The steps are in the [README](../README.md#on-a-laptop).

## 5. AWS and EKS

**Goal:** create and delete all infrastructure with one command.

| File in `infra/terraform/` | Creates |
|---|---|
| `network.tf` | The VPC, with public and private subnets |
| `eks.tf` | The cluster and its nodes |
| `identity.tf` | AWS access for each pod, and the bucket for the models |
| `platform.tf` | The load balancer controller, and Argo CD |

There are two groups of nodes:

| Group | Nodes | Runs |
|---|---|---|
| `platform` | 1 × t3.xlarge | MLflow, Postgres, Istio, Argo CD, monitoring, runners |
| `app` | 2 × t3.large | Only the API and Nginx. A taint keeps other pods away |

Terraform describes the infrastructure. Ansible runs the steps in order: check the login, apply, connect `kubectl`, wait for Argo CD. In `down.yml` the order matters more: Kubernetes created the load balancer and the disks, so they must go before Terraform deletes the cluster.

```bash
ansible-playbook infra/ansible/up.yml
```

**Check:** `kubectl get nodes` shows three nodes that are `Ready`.

## 6. GitOps with Argo CD

**Goal:** the cluster is always equal to Git.

| Application | Installs |
|---|---|
| `cert-manager`, `knative`, `kserve` | The model serving platform |
| `prometheus`, `monitoring` | Prometheus and Grafana, then our alerts, dashboard and Jaeger |
| `arc-controller`, `arc-runners` | The GitHub Actions runners |
| `netq` | The application, from `k8s/app/` |

- **Self-heal:** a manual change in the cluster is undone.
- **Prune:** a resource removed from Git is removed from the cluster.
- Secrets are the exception. `create-secrets.sh` creates them, and they stay out of Git.

```bash
bash k8s/create-secrets.sh
kubectl apply -f k8s/argocd/
```

**Check:** all applications are `Healthy`.

![Argo CD](images/argocd.png)

## 7. Model serving with KServe

**Goal:** scale with the traffic, and change versions without downtime.

| Tool | Job |
|---|---|
| **KServe** | One resource, `InferenceService`, describes the whole service |
| **Knative** | Adds and removes pods, and keeps a revision for each version |
| **Istio** | Sends the requests to the right revision |
| **cert-manager** | Creates the internal certificates that KServe needs |

FastAPI and KServe do different jobs: FastAPI is the program that answers, and KServe runs and scales it.

`inferenceservice.yaml` asks for 2 to 6 pods, with a target of 50 requests per second for each one. A new version gets traffic only after its pods pass the health check.

The path of a request: ALB, Nginx, Istio, API.

**Check:** `kubectl -n netq get inferenceservice` shows `READY True`.

## 8. CI/CD with runners in the cluster

**Goal:** a tested and scanned release, with no manual step.

ARC (Actions Runner Controller) waits for jobs from GitHub. It creates one pod for each job and deletes it at the end. With no jobs, no runner runs.

| Step | Stops the release if |
|---|---|
| Lint | `ruff` finds a problem |
| Test API | A test fails |
| Build, scan and push | Trivy finds a HIGH or CRITICAL vulnerability that has a fix |
| Update image tag in Git | (last step: Argo CD deploys the new tag) |

The image tag is the commit SHA, so each running pod can be traced to its code.

![Pipeline](images/ci-pass.png)

**Check:** the pipeline is green, and the pods use the new SHA.

## 9. Monitoring and tracing

**Goal:** know that something is wrong, and find where.

- **Metrics:** each API pod has `/metrics`. Prometheus reads it every 15 seconds, through a `PodMonitor`, because Knative pods come and go.
- **Dashboard and alerts:** both are files in `k8s/monitoring/`, so they are in Git too.
- **Traces:** OpenTelemetry records each `/predict` and sends it to Jaeger, with one span for the model and one for the database.

Use Grafana to see *that* the API is slow, and Jaeger to see *why*.

| All requests in Jaeger | Prometheus reads both API pods |
|---|---|
| ![Jaeger](images/jaeger-search.png) | ![Prometheus](images/prometheus-query.png) |

## 10. Drift and retraining

**Goal:** the model follows the network when it changes.

1. Each day, `drift.py` reads the last 2,000 predictions from Postgres and the training profile from MLflow.
2. It calculates the PSI of each feature. Below 0.1 is normal, above 0.2 is drift.
3. It sends the scores to Pushgateway, because the job ends before Prometheus could read it.
4. On drift, it starts **Continuous training** through the GitHub API.
5. The workflow creates new data, trains, and compares. If the model is better, it commits the new version to `inferenceservice.yaml`.
6. Argo CD applies the change, and new pods load the new champion.

---

## Daily work

**Change the API**

```bash
git switch -c my-change
# edit serving_stack/api/, then:
cd serving_stack/api && python -m pytest && cd ../..
git add -A && git commit -m "Describe the change"
git push -u origin my-change
```

Open a pull request. The checks run without deploying. After the merge, the release is automatic.

**Before you push to `main`,** run `git pull --rebase`. The pipelines also commit there: image tags and model versions.

**Train a new model:** in GitHub, **Actions**, **Continuous training**, **Run workflow**.

| Option | New data |
|---|---|
| `none` | Same behaviour as before |
| `data` | The network became slower |
| `concept` | The reasons for a drop changed |

`Promoted: False` is not an error. It means that the champion is still better.

## Load test

```bash
URL=http://$(kubectl -n netq get ingress nginx -o jsonpath='{.status.loadBalancer.ingress[0].hostname}')
python serving_stack/traffic.py --url $URL --seconds 60 --workers 30
```

Watch Grafana, and the pods with `kubectl -n netq get pods -w`. From a laptop, the internet connection limits the traffic. The test that reached 6 pods ran inside the cluster.

## Drift demo

```bash
# Normal traffic: no drift
python serving_stack/traffic.py --url $URL --seconds 60 --workers 30
kubectl -n netq create job drift-normal --from=cronjob/drift-check
kubectl -n netq logs -f job/drift-normal

# Slower network: drift, alert, retraining
python serving_stack/traffic.py --url $URL --seconds 60 --workers 30 --drift
kubectl -n netq create job drift-slow --from=cronjob/drift-check
kubectl -n netq logs -f job/drift-slow
```

Each run must send at least 2,000 requests. If the job names exist already, use new ones. If the log command says that the container is still starting, run it again.

## Failure drill

Shows that the service survives the loss of a pod. Terminal 1 sends traffic for one minute:

```bash
python serving_stack/traffic.py --url $URL --seconds 60 --workers 10
```

Terminal 2 deletes one API pod after about 20 seconds:

```bash
pod=$(kubectl -n netq get pods -l serving.kserve.io/inferenceservice=netq-api -o name | head -1)
kubectl -n netq delete $pod --wait=false
kubectl -n netq get pods -w
```

**Expected:** a new pod starts by itself, the other pod keeps answering, and terminal 1 ends with `failed=0` or very few failures.

## Problems and solutions

| Problem | Cause | Solution |
|---|---|---|
| The scan stopped the release: 5 HIGH vulnerabilities | Libraries inside `pip`, not ours | Remove `pip` from the image |
| Training failed with `RemoteDisconnected` | The runner was on a laptop and lost its connection to MLflow | Run the runners in the cluster, next to MLflow |
| No API metrics in Prometheus after moving to KServe | Prometheus selected only `PodMonitor` objects with its own label | Set `podMonitorSelectorNilUsesHelmValues: false` |
| `netq` stayed `Progressing` in Argo CD | Its rule waits while any condition is `False`, but `Stopped` is `False` on a healthy model | A custom health rule that reads only `Ready` |
| Two replicas could create the table together | Both start at the same time | A Postgres lock around the creation |
