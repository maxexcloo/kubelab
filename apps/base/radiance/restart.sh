#!/bin/sh
# Radiance 2.11.0 keeps about 0.3 GiB of unpinned heap per model swap, which crowds out the pins
# H3 and FastH3 need. Restart it once that passes 8 GiB, but only while it serves nothing.
set -eu -o pipefail
limit_kib=$((8 * 1024 * 1024))
pod=$(kubectl get pod -l app.kubernetes.io/controller=main,app.kubernetes.io/name=radiance --field-selector status.phase=Running -o name)
# Resident minus mlocked memory, in KiB.
unpinned_kib=$(kubectl exec "$pod" -c main -- sh -c 'while read -r k v _; do case $k in VmRSS:) r=$v ;; VmLck:) l=$v ;; esac; done < /proc/1/status; echo $((r - l))')
echo "unpinned: $((unpinned_kib / 1024)) MiB"
[ "$unpinned_kib" -gt "$limit_kib" ] || exit 0
busy=$(kubectl exec "$pod" -c main -- sh -c 'curl -fsS -H "Authorization: Bearer $API_KEY" http://127.0.0.1:8000/admin/fleet' |
  jq '([.models[] | (.in_flight // 0) + (.waiting // 0)] | add) + .warm_up.queued + (if .warm_up.loading then 1 else 0 end)')
echo "busy: $busy"
[ "$busy" -eq 0 ] || exit 0
kubectl rollout restart deployment/radiance
