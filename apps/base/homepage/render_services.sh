#!/bin/sh
set -eu
# Kept as a thin entrypoint for homelab's check:kubelab until it switches to render_dashboard.py.
exec python3 "$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd)/render_dashboard.py" --services "$@"
