# Little Wardrobe

Family clothing inventory ([FruitieX/littlewardrobe](https://github.com/FruitieX/littlewardrobe)). The HTTPS route attaches only to the private Envoy gateway, so the app is reachable from the LAN or the VPN. Accounts are required for all household data and photos.

## Deployment

- One replica with the `Recreate` strategy: the SQLite database must only ever have one server. The pod runs as UID/GID 10001 with a read-only root filesystem.
- The image is pinned by digest in `deployment.yaml`. Every validated `main` build of the app repository deploys automatically through this repository's `image-update` workflow (see [docs/configuration.md](/docs/configuration.md)).
- Flux Kustomization `littlewardrobe` (`clusters/homelab/apps/littlewardrobe.yaml`).

## Storage

- PVC `littlewardrobe-data-nfs` (5 GiB) mounted at `/data`, bound to a static PV of the same name on the NAS. Retain reclaim policy.
- `LITTLEWARDROBE_SQLITE_JOURNAL_MODE=DELETE`: rollback journaling instead of WAL, which is unsafe on NFS.

## Secrets and sign-in

`secret.sops.yaml` holds the setup token, the key that encrypts AI provider credentials in the database, the Pocket ID client secret and the OIDC account map. Keep the encryption key together with database backups. The non-secret `LITTLEWARDROBE_OIDC_*` settings are in `deployment.yaml` (client `littlewardrobe`, group `family`); email/password sign-in remains available.

To create the first owner, read the setup token in your own terminal:

```sh
nix-shell
sops --decrypt --extract '["stringData"]["LITTLEWARDROBE_SETUP_TOKEN"]' apps/littlewardrobe/secret.sops.yaml
```

## Operations

```sh
export KUBECONFIG="$PWD/kubeconfig"
flux reconcile kustomization littlewardrobe
kubectl get pods -n default -l app=littlewardrobe
curl --fail https://littlewardrobe.fruitiex.org/api/ready
```

Take a consistent backup with a new filename each time (the command refuses to overwrite), then copy it off the volume:

```sh
kubectl exec -n default deploy/littlewardrobe -- littlewardrobe-api --backup /data/backup-$(date +%F).sqlite3
```

Settings in the app also offers a household JSON backup with photos. Restores and rollbacks are covered in the app repository's [deployment guide](https://github.com/FruitieX/littlewardrobe/blob/main/docs/DEPLOYMENT.md).

The optional AI assistant can use an OpenAI-compatible endpoint configured in Settings, or a personal companion worker outside the cluster that polls the app over HTTPS (no inbound port). See the app repository's [AI guide](https://github.com/FruitieX/littlewardrobe/blob/main/docs/AI.md).
