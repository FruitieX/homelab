# Fyrk

Envelope budgeting for the household, deployed through Flux at **https://fyrk.fruitiex.org**. The route attaches only to the private Envoy gateway, so LAN/VPN access is required; ExternalDNS points the hostname at the private gateway address.

Sign-in is through Pocket ID only (client `fyrk`, restricted to one group); the client secret is in `secret.sops.yaml`. A paired phone forwards payment notifications with a device token created in the app.

Data is one SQLite database on `fyrk-data-nfs` with the `nfs-csi` storage class. SQLite uses DELETE rollback journaling; keep one replica with Recreate. PVC pruning is disabled so the data survives if these manifests are removed. The server writes a dated copy of the database to `backups/` on the same volume every day and keeps 30; the upstream deployment notes describe restoring one. The existing `ghcr-credentials` secret provides private image pulls.

The health endpoint is `/api/health`. The source repository is private; its CI pins each new build's digest here through the `image-update` dispatch.
