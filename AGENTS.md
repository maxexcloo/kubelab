# AGENTS.md

## Scope & Ownership

- `kubelab` owns in-cluster workloads, routes and app-scoped integrations;
  `homelab` owns cluster substrate and inventory; `minilab` owns mini apps.
- Prefer upstream Helm charts, then `bjw-s/app-template`, then direct manifests.
- Upgrade Flux manually with `flux install --export`.
- Merge Renovate `kubectl` and `talosctl` minor updates only once `homelab` runs
  that version.

## Safety & Live Changes

- Do not change a live route without explicit approval and a reviewed plan.
- Crossplane resources owned by an app delete their external resource with it;
  shared or bootstrap resources orphan.
- Renaming a 1Password item requires renaming it in 1Password and every
  reference together. Keep Kubernetes resource names independent of item titles.
- Minilab reconciles as `flux-system/minilab` under a ValidatingAdmissionPolicy
  limiting it and its Helm releases to namespaces it creates, ClusterIP
  Services, private routes on its domain and `Minilab: <App>` items. Grant new
  kinds in `apps/base/minilab` before mini apps use them.

## Secrets & Identity

- The 1Password item reconciler (`platform/secrets/onepassword-items`) creates
  missing items and fields from `ExternalSecret`, `PushSecret` and route
  references; its contract lives in its `kustomization.yaml`. Leave externally
  issued credentials empty until supplied.
- Publish generated credentials with `PushSecret`s and confidential
  `PocketIDClient`s; never copy client secrets by hand.
- Each `PocketIDClient` admits `all_apps` and its own group (managed in Pocket
  ID); use `administrators` for admin access. Allow OIDC sign-up for admitted
  users and disable password sign-ups only when it does not block OIDC.

## Routing, Workloads & Composition

- Private browser and API routes include `<app>.<cluster>.excloo.dev` on private
  gateways.
- Public routes attach to `public-tunnel` (Cloudflare-fronted). Use
  `public-direct` (unproxied) only for services with nothing to protect.
- Public apps requiring pre-app login declare a `CloudflareAccessApplication`
  with bypass paths for non-interactive clients; their Homepage widgets use the
  private `<app>.${cluster_name}.excloo.dev` alias.
- Apps default to internal nodes; cluster overlays select external workloads.
- Database-backed pods require affinity to the namespace's CloudNativePG
  primary. SQLite apps use one replica, `Recreate` and local volumes, never NFS.
- Preserve deployed names and immutable selector labels (`main` controller and
  service with `forceRename`). Use `apps/components/application` for standard
  app-template workloads and `apps/components/workload` for specialised ones.
- Do not use `secretGenerator`. Cluster overlays disable Flux `postBuild`
  substitution on all ConfigMaps so mounted scripts and assets stay intact.
- Cross-cluster and cluster `${variables}` live in `platform/settings` and
  `clusters/<cluster>/settings`; Flux substitution is strict.

## Sorting Exceptions

- Use conventional Kubernetes field and resource ordering, without blank
  separator lines in project-owned manifests.
- In Homepage service dashboards, list widgets before peer cards and alphabetise
  within each group. Prefer stock coloured icons (light variants for dark art).

## Verification & Delivery

- For a values change to a live `HelmRelease`, run
  `helm upgrade --dry-run=server` against the release (since `helm template`
  misses upgrade-time checks). Land any new secrets in an earlier PR.
- Deliver via pull request; Flux deploys `main` on merge (`mise run deploy`
  verifies the workload at the merged revision).
