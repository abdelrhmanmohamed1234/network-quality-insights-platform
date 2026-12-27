# Runbook

What to do to [deploy](#1-deploy), [roll back](#2-roll-back), and [handle an alert](#3-when-an-alert-fires).

Run the commands from the root of the repository, after `kubectl config use-context netq-eks`.

## Quick look

```bash
kubectl -n argocd get applications              # all Healthy
kubectl -n netq get inferenceservice,pods       # READY is True
kubectl -n netq get ingress nginx               # public address, use http://
```

| Tool | Command | Open |
|---|---|---|
| Grafana | `kubectl -n monitoring port-forward svc/prometheus-grafana 3000:80` | http://localhost:3000 |
| Prometheus | `kubectl -n monitoring port-forward svc/prometheus-kube-prometheus-prometheus 9090:9090` | http://localhost:9090 |
| Jaeger | `kubectl -n monitoring port-forward svc/jaeger 16686:16686` | http://localhost:16686 |
| MLflow | `kubectl -n netq port-forward svc/mlflow 5000:5000` | http://localhost:5000 |
| Argo CD | `kubectl -n argocd port-forward svc/argocd-server 8443:443` | https://localhost:8443 |

Grafana and Argo CD use the user `admin`. Their passwords:

```bash
kubectl -n monitoring get secret grafana-admin -o jsonpath='{.data.password}' | base64 -d; echo
kubectl -n argocd get secret argocd-initial-admin-secret -o jsonpath='{.data.password}' | base64 -d; echo
```

`knative` may show `OutOfSync` while it is `Healthy`. Its controllers edit their own resources, and it has no effect.

---

## 1. Deploy

### A change

| Change | Do this |
|---|---|
| API code | Merge to `main`. CI builds the image and updates its tag in Git |
| Kubernetes files | Merge to `main` |
| New model | GitHub: **Actions**, **Continuous training**, **Run workflow** |
| AWS | `terraform -chdir=infra/terraform plan`, read it, then `ansible-playbook infra/ansible/up.yml` |

Argo CD applies a change in Git in about 3 minutes. Check what runs now:

```bash
kubectl -n argocd get application netq
kubectl -n netq get pods -l serving.kserve.io/inferenceservice=netq-api \
  -o custom-columns=POD:.metadata.name,IMAGE:.spec.containers[0].image
```

### Everything, from zero

You need `terraform`, `ansible`, `kubectl`, the AWS CLI with a login, the S3 bucket for the training data, and two GitHub tokens:

| Token | Access |
|---|---|
| Fine-grained, for this repository only | Read and write: Contents, Actions, Administration |
| Classic | `read:packages` |

1. Create AWS and the cluster, about 20 minutes: `ansible-playbook infra/ansible/up.yml`
2. Create the secrets: `bash k8s/create-secrets.sh`
3. Install everything: `kubectl apply -f k8s/argocd/`
4. Wait until the `mlflow` pod is ready: `kubectl -n netq get pods -w`
5. Register the first model: run **Continuous training** in GitHub with `none`
6. Check: `kubectl -n netq get inferenceservice` shows `READY True`

The API waits for its first model. If it is still not ready 10 minutes after step 5, Knative stopped waiting. Delete the service, and Argo CD creates it again: `kubectl -n netq delete inferenceservice netq-api`

### Delete everything

```bash
ansible-playbook infra/ansible/down.yml
```

This deletes the models and the database too. The training data stays in its bucket. Check in the AWS console that no load balancer or disk is left.

---

## 2. Roll back

**Always roll back in Git.** Argo CD undoes manual changes in the cluster.

### A bad API release

```bash
git pull --rebase
git log --oneline -- k8s/app/kustomization.yaml    # find the "Deploy API image" commit
git revert <commit>
git push
```

The current pods serve until the old version is ready again.

### A bad model

1. Open the MLflow port-forward, and move the alias to the last good version, here `1`:

```bash
MLFLOW_TRACKING_URI=http://localhost:5000 python -c "
from mlflow import MlflowClient
MlflowClient().set_registered_model_alias('netq-drop', 'champion', '1')"
```

2. Pods read the model only when they start, so change the version in Git too:

```bash
git pull --rebase
sed -i 's|netq/model-version: .*|netq/model-version: "1"|' k8s/app/inferenceservice.yaml
git commit -am "Roll back to model version 1" && git push
```

3. Check that `/health` on the public address shows the version you chose.

---

## 3. When an alert fires

1. **Is it a release?** If the problem started just after one, [roll back](#2-roll-back) first and look for the cause later.
2. **Look at the state:**

```bash
kubectl -n netq get inferenceservice,pods
kubectl -n netq get events --sort-by=.lastTimestamp | tail -20
kubectl -n netq logs -l serving.kserve.io/inferenceservice=netq-api -c kserve-container --tail=50
```

3. **Go to the alert:**

| Alert | Severity | Users see |
|---|---|---|
| [ApiDown](#apidown) | Critical | Errors on every prediction |
| [ApiHighErrorRate](#apihigherrorrate) | Critical | Some errors |
| [ApiReplicasLow](#apireplicaslow) | Warning | Nothing yet |
| [ApiSlow](#apislow) | Warning | Slow answers |
| [DataDrift](#datadrift) | Warning | Predictions may be less reliable |

### ApiDown

*No API pod is available for 1 minute.*

| You see | Cause | Do this |
|---|---|---|
| `ImagePullBackOff` | Wrong tag, or an expired token | Roll back, or run `create-secrets.sh` again |
| An MLflow error in the log | MLflow is down, or no champion exists | Check the `mlflow` pod and the alias |
| A Postgres error in the log | The database is down | Check the `postgres-0` pod |
| `Pending` | No space on the nodes | `kubectl -n netq describe pod <name>`, then raise `desired_size` in `eks.tf` |

### ApiHighErrorRate

*More than 5% of requests fail for 2 minutes.*

1. Grafana: which endpoint fails, and since when?
2. Only `/stats` fails: the problem is Postgres. Predictions still work.
3. `/predict` fails: read the log, and open a failed trace in Jaeger to see the step.

### ApiReplicasLow

*Only one pod is available for 5 minutes.* The service works, but one more failure stops it. Check the nodes with `kubectl get nodes`, then use the `ApiDown` table for the pod that is not ready.

### ApiSlow

*p95 of `/predict` is above 0.5 seconds for 5 minutes.*

1. Open a slow trace in Jaeger, and compare `model.predict` with `database.save`.
2. The database is slow: check the CPU and memory of `postgres-0`.
3. There is a lot of traffic and 6 pods run already: raise `maxReplicas` in `k8s/app/inferenceservice.yaml`, and check that the nodes have space.

### DataDrift

*The requests no longer look like the training data.*

1. The alert names the feature. Is the change real, such as a slower network, or does a client send wrong values? Fix wrong values at the source.
2. The change is real: check that **Continuous training** started in GitHub. If not, run it with `data`.
3. The new model was not promoted: the champion is still the better one, so nothing else is needed.

The alert stays on until the next check finds no drift. The check reads the last 2,000 requests, so it needs new traffic. To check now: `kubectl -n netq create job drift-now --from=cronjob/drift-check`

**Alert closed?** Write down what happened, the cause, and what would stop it from happening again.
