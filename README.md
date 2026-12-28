# Kubelab

Kubernetes workloads and application integrations for my homelab, managed with
Flux and Kustomize.

## Ownership

This repository owns in-cluster controllers, workloads, routes, application DNS
and app-scoped integrations. `homelab` owns the infrastructure needed to rebuild
or reach a cluster while Kubernetes is down.

## Setup

Install the [shared Mise configuration](https://github.com/maxexcloo/dotfiles#shared-tools--tasks),
then install the configured tools and Git hooks:

```shell
mise install
mise run setup
mise run check
```

Deploying needs a kubeconfig context that matches the selected configuration in
`clusters/`.

## Configuration Changes

Edit workload configuration in `apps/base/<application>` and select it through
`apps/overlays/<cluster>`.

## Automation

[Tofu Controller](https://github.com/flux-iac/tofu-controller) runs one OpenTofu
stack per provider from `platform/automation/<stack>`. Each stack lists its
declarations from the cluster it runs in:

| Stack               | Declaration                                                                        |
| ------------------- | ---------------------------------------------------------------------------------- |
| `b2`                | `object-storage` ConfigMap                                                         |
| `cloudflare-access` | `automation.excloo.dev/cloudflare-access` label and annotation on the public route |
| `cloudflare-waf`    | `waf-rule` ConfigMap                                                               |
| `pocket-id`         | `pocket-id-client` ConfigMap                                                       |
| `private-dns`       | `automation.excloo.dev/private-dns` label on the private route                     |
| `resend`            | `resend-key` ConfigMap                                                             |

ConfigMaps carry the `automation.excloo.dev/stack` label and may use
`${cluster_name}` and `${public_domain}`, which OpenTofu expands. A stack that
discovers nothing fails its plan instead of removing everything.

## Syncthing

Manage Syncthing peers and folders in each instance's GUI. Keep Ignore Permissions
on at Saturn to preserve its ACLs.

## Deployment

Merge reviewed pull requests into `main` and Flux reconciles them automatically.
To reconcile straight away and verify the application at the merged revision,
use the deploy task with an existing cluster and the affected application. For
releases in a different namespace, use `namespace/release` as the application.

| Command                                              | Purpose                                                           |
| ---------------------------------------------------- | ----------------------------------------------------------------- |
| `mise run bootstrap <cluster>`                       | Install networking, bootstrap credentials and start Flux          |
| `mise run check`                                     | Validate manifests, metadata, formatting, scripts and tests       |
| `mise run deploy <cluster> <application> [revision]` | Reconcile and verify the workload and its owning Kustomization    |
| `mise run fmt`                                       | Format project files                                              |
| `mise run setup`                                     | Install Git hooks                                                 |
| `mise run status <cluster> [application]`            | Show reconciliation status or watch an application's Helm release |

Bootstrap is a separate step after infrastructure provisioning; routine
application upgrades don't need it.

## Updates & Recovery

Restore PostgreSQL through the CloudNativePG Barman plugin, app state on Saturn
from ZFS snapshots of its local-path dataset, and app state on other nodes through
Restic, into fresh volumes before switching the workload over. If Saturn is
unavailable, recover the S3 backup dataset and any app datasets the workload
needs from Pluto's ZFS replicas. Saturn's replication excludes the AI, games
and Time Machine datasets.

Check upstream migration requirements before upgrading; rolling back an image
doesn't undo a database migration.

## Licence

AGPL-3.0 — see [LICENSE](LICENSE).
