# Network Quality Insights

A machine learning service that predicts whether a mobile network session will drop, and the complete platform around it: training, model registry, API, CI/CD, GitOps on Kubernetes, monitoring, tracing, and automatic retraining when the data changes.

![Architecture](docs/architecture.png)

*Editable version: [`docs/architecture.drawio`](docs/architecture.drawio), open it in [draw.io](https://app.diagrams.net).*

| Document | Read it to |
|---|---|
| This README | Understand the project, run it, and see why it is built this way |
| [Step-by-step guide](docs/guide.md) | See how each part was built, how it works, and how to work on it |
| [Runbook](docs/runbook.md) | Deploy, roll back, and handle an alert |

**Contents:** [Requirements](#requirements-covered) · [How it works](#how-it-works) · [Tools](#tools) · [Repository](#repository) · [Run it](#run-it) · [API](#api) · [Model](#the-model) · [CI/CD](#cicd) · [Drift and retraining](#drift-and-automatic-retraining) · [Monitoring](#monitoring-and-tracing) · [Security](#security) · [Design decisions](#design-decisions) · [Limits](#assumptions-and-limits)

## Requirements covered

| Core requirement | How | Where |
|---|---|---|
| 1. Data and model | 50,000 synthetic sessions, four models compared | `data_stack/` |
| 2. MLOps | MLflow stores parameters, metrics and models. The API loads the model from the registry | `data_stack/train.py`, `serving_stack/api/app/model.py` |
| 3. Serving | FastAPI with `/predict`, `/stats`, `/health` | `serving_stack/api/` |
| 4. Containers | Slim image, non-root user, no `pip` at runtime | `serving_stack/api/Dockerfile` |
| 5. CI/CD | GitHub Actions: lint, test, build, scan, push | `.github/workflows/ci.yml` |
| 6. Deployment | Kubernetes with at least 2 replicas, probes, limits, secrets outside Git | `k8s/app/` |
| 7. Front door | Nginx reverse proxy and a page with a form | `serving_stack/nginx/`, `k8s/app/nginx.yaml` |
| 8. Monitoring | Prometheus and Grafana: request rate, latency, errors | `k8s/monitoring/` |
| 9. Tracing | OpenTelemetry to Jaeger, for each prediction | `serving_stack/api/app/telemetry.py` |

| Bonus | How |
|---|---|
| Infrastructure as code | Terraform for AWS, Ansible to run it with one command |
| GitOps | Argo CD manages all 8 applications |
| Retraining | Starts by itself on drift, and promotes a model only if it is better |
| Failure drill | [Steps in the guide](docs/guide.md#failure-drill) |
| Security | Image and secret scanning, least-privilege access, restricted containers |

## How it works

**1. A user asks for a prediction.** The browser calls the AWS load balancer, then Nginx. Nginx shows the page and forwards `/predict` to the Istio gateway, which sends it to an API pod. The API runs the model, saves the prediction in Postgres, and returns the probability.

**2. New code goes live.** A push to `main` starts the pipeline on a new runner pod in the cluster. If the tests and the vulnerability scan pass, it pushes the image and commits the new tag to Git. Argo CD sees the commit and updates the cluster.

**3. The model retrains itself.** A daily job compares recent requests with the training data. If they are too different, it raises an alert and starts training. A better model becomes `champion`, and new pods load it.

| The network is fine | The network is bad |
|---|---|
| ![Session stays up](docs/images/website-ok.png) | ![Session drops](docs/images/website-drop.png) |

## Tools

| Area | Tool | Its job here |
|---|---|---|
| Data | DVC, Amazon S3 | Versions the data. Git keeps only the hash |
| Training | scikit-learn, XGBoost, Optuna | Trains and tunes the models |
| Model format | ONNX | Runs the model without the training libraries |
| Registry | MLflow | Stores each run and model, and marks the `champion` |
| API | FastAPI, ONNX Runtime | Checks the input and returns the prediction |
| Database | Postgres | Predictions, and the MLflow metadata |
| Model serving | KServe | Turns the API into one resource: `InferenceService` |
| Autoscaling | Knative | 2 to 6 pods, based on requests per second |
| Traffic | ALB, Nginx, Istio | Public entry, page and proxy, routing to the pods |
| CI/CD | GitHub Actions, ARC, Trivy, GHCR | Runs jobs in the cluster, scans, stores images |
| GitOps | Argo CD | Keeps the cluster equal to Git |
| Infrastructure | Terraform, Ansible, Amazon EKS | Creates and deletes everything in AWS |
| Monitoring | Prometheus, Alertmanager, Grafana | Metrics, alerts, dashboard |
| Tracing | OpenTelemetry, Jaeger | Shows where the time of a request goes |

## Repository

```text
.
├── data_stack/              Data and training
│   ├── generate_data.py     Create synthetic sessions, with or without drift
│   ├── clean_data.py        Remove duplicates and invalid values
│   ├── train.py             Tune, compare, export to ONNX, register, promote
│   ├── dvc.yaml             The pipeline: generate, clean, train
│   └── params.yaml          Its settings
├── serving_stack/           What runs in production
│   ├── api/app/main.py      Endpoints
│   ├── api/app/model.py     Load the champion and predict
│   ├── api/app/store.py     Save and count predictions
│   ├── api/app/telemetry.py Metrics and traces
│   ├── api/app/drift.py     Drift check
│   ├── nginx/               Web page
│   ├── mlflow_server/       MLflow image
│   ├── docker-compose.yml   Run it on a laptop
│   └── traffic.py           Load and drift test
├── k8s/
│   ├── app/                 The application
│   ├── monitoring/          Alerts, dashboard, Jaeger, Pushgateway
│   ├── platform/            cert-manager, Knative, KServe
│   ├── argocd/              Argo CD applications
│   └── create-secrets.sh    Creates the secrets, outside Git
├── infra/
│   ├── terraform/           VPC, EKS, IAM, S3, Argo CD
│   └── ansible/             up.yml and down.yml
├── .github/workflows/       CI, continuous training, secret scan
└── docs/                    Guide, runbook, diagram, screenshots
```

## Run it

### On a laptop

Needs Docker and Python 3.14. No cloud account is needed.

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt

# 1. Start the database and the model registry
cd serving_stack
cp .env.example .env        # change the password
docker compose up -d --build postgres mlflow

# 2. Create the data, train, and register the first model
cd ../data_stack
mkdir -p data
python generate_data.py --output data/sessions.csv
python clean_data.py --input data/sessions.csv --output data/clean_sessions.csv
MLFLOW_TRACKING_URI=http://localhost:5000 python train.py

# 3. Start the API and the web page
cd ../serving_stack
docker compose up -d --build
```

Open http://localhost:8081. Step 2 must finish before step 3, because the API does not start without a model. To stop: `docker compose down`.

This runs the application. The full platform, with autoscaling, GitOps, monitoring and retraining, runs on EKS.

### On Amazon EKS

```bash
ansible-playbook infra/ansible/up.yml
bash k8s/create-secrets.sh
kubectl apply -f k8s/argocd/
```

Read the [deployment steps](docs/runbook.md#1-deploy) first: they list the tokens you need and how to register the first model. It costs about $0.60 per hour.

**Why EKS, when a laptop is enough?** A local cluster was the first version. The complete platform (KServe, Istio, Knative, Argo CD, monitoring and runners) needs more memory than my laptop has, and I wanted to show real nodes, a real load balancer and cloud identity. Everything required still runs with free tools through Docker Compose, except Kubernetes itself.

## API

| Endpoint | Returns |
|---|---|
| `POST /predict` | Drop probability, decision, threshold, model version |
| `GET /stats` | Number of predictions and predicted drops, in total and by region |
| `GET /health` | Status and model version |
| `GET /docs` | Interactive documentation |

```bash
curl -X POST localhost:8081/predict -H 'Content-Type: application/json' \
  -d '{"region":"canal","operator":"operator_a","latency_ms":280,"throughput_mbps":1.2,"hour":21}'
```

The API rejects impossible values, such as a negative latency or hour 25, with a 422 error.

## The model

**Data.** Latency and throughput follow the distributions of a real public dataset ([NordicDat](https://zenodo.org/records/10964584), CC BY 4.0). The drop label comes from a known rule plus randomness, at a rate of about 8%. The generator also adds missing values, invalid values and duplicates, so that cleaning has real work.

**Training.** Optuna tunes logistic regression, random forest, gradient boosting and XGBoost. Cross-validation follows time: train on the past, score on the future. The best model is trained on the oldest 80% of the sessions, tested on the newest 20%, and exported to ONNX.

**Main metric: PR-AUC.** Only 8% of sessions drop, so a model that always answers "no drop" is already 92% accurate. Accuracy alone says very little.

| Version | Trained on | PR-AUC | Precision | Recall | F1 | Accuracy | Result |
|---|---|---|---|---|---|---|---|
| v2 | New normal data | 0.570 | 0.50 | 0.57 | 0.54 | 0.92 | Not promoted: v1 scored 0.573 on the same test data |
| **v3** | Data after drift | **0.625** | 0.54 | 0.65 | 0.59 | 0.88 | **Promoted, now in production:** v1 scored 0.623 on the same test data |

Compare a version only with the champion on the same test data. The two rows use different data, so they do not show that v3 is better than v2 in general.

The model registry keeps all three versions. The API loads the one with the alias `champion`, and reads its decision threshold from the tag:

![MLflow registry](docs/images/mlflow-registry.png)

<details><summary>All training runs</summary>

![MLflow runs](docs/images/mlflow-runs.png)
</details>

<details><summary>Model version 3 in MLflow</summary>

![MLflow model](docs/images/mlflow-model-v3.png)
</details>

## CI/CD

![Pipeline](docs/images/ci-pass.png)

| Workflow | Runs when | Does |
|---|---|---|
| API CI | The API changes | Lint, test, build, scan, push, update the tag in Git |
| Data CI | The data code changes | Lint, test |
| MLflow image | The MLflow image changes | Build, scan, push |
| Secret scan | Every push and pull request | Looks for secrets in the repository |
| Continuous training | Drift, or by hand | Trains, compares, promotes, deploys |

- A pull request runs the checks but never pushes or deploys.
- A HIGH or CRITICAL vulnerability with a known fix stops the release. This happened: the scan found 5 in the libraries of `pip`, the image was not pushed, and production stayed on the old version until `pip` was removed.

<details><summary>The scan that stopped a release</summary>

![Blocked release](docs/images/ci-scan-blocked.png)
</details>

Argo CD then deploys what is in Git:

![Argo CD](docs/images/argocd.png)

## Drift and automatic retraining

1. A daily job compares the last 2,000 requests with the training data of the champion. It uses PSI, a score of how much a distribution moved, for each feature.
2. Above 0.2, the `DataDrift` alert fires and the job starts the training workflow.
3. The new model and the champion are scored on the same new test data.
4. The new model is promoted only if its PR-AUC is higher by more than 0.001. The workflow then commits the version to Git, and Argo CD starts new pods.

**Tested on the cluster.** I sent traffic with 60% higher latency and 30% lower throughput. The check found drift in `latency_ms` (PSI 0.53) and started the training by itself. The new model, version 3, scored 0.625 against 0.623 for version 1, so it was promoted, and the website now answers with version 3.

![Drift check log](docs/images/drift-log.png)

![DataDrift alert](docs/images/alert-datadrift.png)

## Monitoring and tracing

Grafana shows request rate, errors, latency (p50, p95, p99), predictions, pods, memory and drift. Here are the two test runs:

![Grafana](docs/images/grafana.png)

| Alert | Fires when |
|---|---|
| `ApiDown` | No API pod is available |
| `ApiReplicasLow` | Only one pod is available |
| `ApiHighErrorRate` | More than 5% of requests fail |
| `ApiSlow` | p95 of `/predict` is above 0.5 seconds |
| `DataDrift` | PSI of a feature is above 0.2 |

Jaeger shows where the time goes. In this request of 7.7 ms, the model took 0.2 ms and saving to the database took 3.9 ms:

![Jaeger trace](docs/images/jaeger-trace.png)

**Load test** from inside the cluster: 6,160 requests in 20 seconds, 0 failed, p95 of 136 ms, and Knative went from 2 to 6 pods.

## Security

- The application containers run as a non-root user, without Linux capabilities. The API also has a read-only file system.
- `create-secrets.sh` creates the secrets in the cluster. They never enter Git, and each push is scanned.
- Pods get AWS access through EKS Pod Identity, with no stored keys: MLflow reaches only the model bucket, and the runners only the data bucket.
- CI cannot change the cluster directly. It only commits to Git.
- Only the web page and the API are public. MLflow, Grafana, Jaeger and Argo CD need `kubectl port-forward`.

## Design decisions

| Decision | Why | The cost |
|---|---|---|
| **The API reads the model from the registry** | A new model needs no new image, and rolling back means moving an alias | A new pod needs MLflow to start. Running pods do not |
| **ONNX** | A smaller API image that does not depend on the training libraries | One more step. Training checks that the ONNX output equals the original |
| **KServe and Knative**, not HPA | Scales on requests per second, because CPU rises late for such a light model. A new version gets traffic only when it is ready | Istio, cert-manager and Knative to maintain. For one small model, HPA would be enough |
| **At least 2 pods**, no scale to zero | The service survives the loss of one pod, and no request waits for a start | Two pods always run |
| **Argo CD** | The cluster always equals Git, and each change can be reverted | A change takes up to about 3 minutes |
| **Runners as pods in the cluster** | A clean pod for each job, and training reaches MLflow without exposing it | CI depends on the cluster, and Docker-in-Docker needs a privileged container |
| **Predictions in Postgres** | `/stats` is the same from every pod, and the drift check reads real requests | One more thing to run. If it fails, predictions still work but are not saved |
| **Separate nodes for the application** | Training or monitoring cannot take its CPU | More nodes to pay for |
| **DVC** | Each model can be traced to its exact data | One more tool |

## Assumptions and limits

- **The promotion margin is small.** Version 3 won by 0.002, which can be partly luck on 10,000 test sessions. In production I would send it 10% of the traffic first.
- **The data is synthetic.** The scores show that the pipeline works, not how it would perform on a real network.
- **The new data for retraining is generated too.** In production, this step would read real sessions with their real result.
- **Only the inputs are checked for drift.** Finding a change in the relation between inputs and drops needs the real result of each session.
- **HTTP only, and no login on the API,** because the project has no domain. Production needs both.
- **Postgres is one pod with no backup.** In production I would use Amazon RDS.
- **There is one platform node.** If it fails, MLflow, Postgres and the gateway stop until it is replaced.
- **Alerts appear in Prometheus and Alertmanager,** but are not sent to Slack or email yet.

## Next steps

HTTPS and authentication, RDS with backups, a second platform node, alerts to Slack, and a canary release that gives a new model 10% of the traffic first.
