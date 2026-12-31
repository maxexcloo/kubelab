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

## Homepage

Homepage serves a static configuration in `apps/base/homepage/generated`, rendered
from the `gethomepage.dev/*` route annotations in every cluster's manifests,
`dashboard.yaml` and Homelab's `inventory.json`. `clusters/syd/settings/kustomization.yaml`
pins the Homelab commit for both the inventory and the cluster settings Flux reads, so
Homelab's setting changes reach the cluster only when that pin moves.

Renovate moves the pin to Homelab's `main` in a nightly pull request.
[render.yaml](.github/workflows/render.yaml) commits the re-rendered files to that
branch and reruns the required check, so the pull request merges itself only once
the committed files match the pin.

Run `mise run render:homepage` after changing routes, placement or
`dashboard.yaml`, and add `--update` to move the pin by hand without waiting.
Set `HOMELAB_DIRECTORY` to preview a local Homelab checkout instead. `mise run check`
fails while the committed files are out of date.

Add a node to `dashboard.yaml` when it joins a cluster. Provider IDs come from the
`Platform: Infrastructure Inventory` 1Password item as `HOMEPAGE_VAR_*` variables,
never Git.

## Gatus

[status.excloo.com](https://status.excloo.com) runs Gatus on Fly.io, configured from
this repository's routes and Homelab's `inventory.json` at the commit pinned for
Homepage. A Homelab inventory change reaches it only when that pin moves.

[gatus.yaml](.github/workflows/gatus.yaml) checks and renders pull requests, and deploys
after each push to `main` that changes more than app image tags. It skips the deployment
when the rendered configuration is unchanged and Gatus is healthy, unless run by hand with
`force`, and removes Fly secrets not declared in the rendered `secrets.toml`.

Homelab's `cloud` stack writes the credentials to this repository's `gatus` environment,
which only jobs on `main` can read. After rotating one, apply that stack, then run the
workflow with `force`. Gatus alerts through Pushover, or by Resend email when either
Pushover credential is empty.

`mise run gatus:render` resolves no secrets and prints its output directory. Set
`GATUS_RENDER_DIRECTORY` to choose an unused output path, or `HOMELAB_DIRECTORY` to read a
local Homelab checkout.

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
| `mise run gatus:render`                              | Render Gatus's configuration without deploying it                 |
| `mise run render:homepage [--update]`                | Render Homepage's configuration, optionally from newer Homelab    |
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
