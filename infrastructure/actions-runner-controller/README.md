# GitHub Actions runners

This deploys GitHub's Actions Runner Controller (ARC) with repository-scoped
scale sets. Personal GitHub accounts do not have an account-wide runner scope,
so each repository needs its own scale set:

| Scale set / label | Repository | Namespace | Notes |
| --- | --- | --- | --- |
| `homelab` | `FruitieX/homelab` | `arc-runners` | One idle runner; unprivileged, restricted Pod Security (`runner-release.yaml`) |
| `homelab-steady` | `FruitieX/steady` (private) | `arc-runners-steady` | Scales from zero, one job at a time; Nix and a privileged Docker-in-Docker sidecar (`steady-runner-release.yaml`) |
| `homelab-<repo>` | other private repositories | `arc-runners-private` | Scale from zero; shared pod template like steady's (`private-runner-values.yaml`), one small HelmRelease each (`private-runner-releases.yaml`) |

The steady runner pod copies the `nixos/nix` image's `/nix` into an emptyDir
in an init container, so the runner user (uid 1001) has a single-user Nix
store without sandboxing (`nix` is on `PATH`, `cachix/install-nix-action`
then skips its install). Docker is only needed because steady's CI loads,
runs and pushes the image it builds. The store starts empty in every job.

The other private repositories share that pod template through the
`private-runner-values` ConfigMap, which each HelmRelease in
`private-runner-releases.yaml` reads with `valuesFrom`. Their jobs have no
sudo (privilege escalation is off), so they get tools from Nix (`nix develop`)
or `setup-*` actions instead of `apt-get`, and use `curl`/`jq` instead of `gh`.
The runner image also has no fonts or fontconfig: projects that run headless
Chromium set `FONTCONFIG_FILE` in their Nix dev shell
(`pkgs.makeFontsConf { fontDirectories = [ pkgs.dejavu_fonts ]; }`), or text
renders with no size and Playwright treats it as hidden.

To move another private repository onto the homelab:

1. Copy a HelmRelease in `private-runner-releases.yaml`, give it the next
   number, and add a matching `runners-<n>.yaml` key (`githubConfigUrl`,
   `runnerScaleSetName`, `scaleSetLabels`) to `private-runner-repos.sops.yaml`
   with `sops`. This repository is public, so private repository names stay in
   that secret.
2. Add the repository to the runner token (below). Editing a fine-grained
   token's repository access keeps its value, so the secrets stay unchanged.
3. Point the repository's jobs at `runs-on: homelab-<repo>`.

## Create the GitHub credential

Create a GitHub App installation token or a suitable personal access token and
put it in `github-actions-runner-secret.yaml` (and the copies for the other
namespaces, `steady-github-actions-runner-secret.yaml` and
`private-github-actions-runner-secret.yaml`). For this repository-level setup,
a fine-grained token should be restricted to the repositories using these
scale sets (`FruitieX/homelab`, `FruitieX/steady` and every repository in
`private-runner-repos.sops.yaml`) and have `Administration: Read and write`
permission for each repository.

Do not commit the plaintext file. After replacing
`REPLACE_WITH_GITHUB_PAT`, encrypt it from the repository root:

```sh
nix-shell --run \
  'sops --encrypt --in-place infrastructure/actions-runner-controller/github-actions-runner-secret.yaml'
```

The file should then contain `ENC[...]` values and a `sops:` section. Verify it
can be decrypted locally before committing:

```sh
nix-shell --run \
  'sops --decrypt infrastructure/actions-runner-controller/github-actions-runner-secret.yaml >/dev/null'
```

For a GitHub App, replace `github_token` with the three keys
`github_app_id`, `github_app_installation_id`, and `github_app_private_key`.
GitHub recommends a GitHub App for production runner authentication.

After the secret exists, commit/push this directory and check:

```sh
flux reconcile source git flux-system
flux reconcile kustomization actions-runner-controller --with-source
kubectl get pods -n arc-systems
kubectl get pods -n arc-runners
kubectl get pods -n arc-runners-steady
kubectl get autoscalingrunnersets -n arc-runners-private
```

Use the runner in workflows with:

```yaml
jobs:
  build:
    runs-on: homelab   # or homelab-steady in FruitieX/steady
```

## Public repositories get no in-cluster runners

A self-hosted runner runs whatever a workflow tells it to, inside the cluster
and on the home network. In a public repository anyone can open a pull request
that adds a workflow with `runs-on: <our label>`, so a runner registered there
hands strangers a foothold in the homelab. Rules:

- Never register a runner scale set for a public repository. Public
  repositories get unlimited GitHub-hosted minutes anyway; in-cluster runners
  are for private repositories only.
- `FruitieX/homelab` is the one exception, because Flux reconciles must be
  triggered from inside the cluster (the webhook receiver is gone, see
  docs/configuration.md). Its runner is kept harmless instead: no
  Docker-in-Docker, unprivileged and non-root in a namespace that enforces the
  restricted Pod Security level, and a service account that may only patch the
  flux-system GitRepository. The repository requires approval before workflows
  from any outside contributor's pull request run (Settings → Actions →
  General → "Require approval for all external contributors"); never approve
  one that touches `.github/workflows`.
- A private repository that needs in-cluster builds gets its own scale set
  (Docker-in-Docker only if its builds need it, in a separate privileged
  namespace, like `homelab-steady`). Remove it before that repository is
  made public.

## Upgrading

Helm cannot upgrade ARC's CRDs, so a version bump is not a plain chart
update. Following [GitHub's upgrade steps](https://docs.github.com/en/actions/how-tos/manage-runners/use-actions-runner-controller/deploy-runner-scale-sets#upgrading-arc),
with all three chart versions bumped in one commit:

```sh
flux suspend kustomization actions-runner-controller
kubectl -n arc-runners delete helmrelease homelab-runners
kubectl -n arc-runners-steady delete helmrelease steady-runners
kubectl -n arc-runners-private delete helmrelease --all
# wait until no arc-runners* namespace has pods and arc-systems has no listener pods
kubectl -n arc-systems delete helmrelease actions-runner-controller
# only if the chart's crds/ changed between the versions:
kubectl delete crd autoscalinglisteners.actions.github.com \
  autoscalingrunnersets.actions.github.com \
  ephemeralrunnersets.actions.github.com ephemeralrunners.actions.github.com
git push   # the version bump
flux reconcile source git flux-system   # before resuming, see below
flux resume kustomization actions-runner-controller
```

Fetch the new revision before resuming: resuming first reinstalls the old
chart, whose CRDs then stay in place (Helm skips CRDs on upgrade) and the
new scale sets fail with `field not declared in schema`. If that happens,
apply the new chart's `crds/` with `kubectl apply --server-side
--force-conflicts` and reconcile the scale set HelmReleases with `--force`.
