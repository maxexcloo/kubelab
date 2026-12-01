#!/bin/sh
set -eu
restic cat config >/dev/null 2>&1 || restic init
restic backup --host "$BACKUP_HOST" --tag etcd /snapshot
restic forget --keep-within 14d --prune
