#!/bin/sh
# Fire an ad-hoc alert through Alertmanager in the compose environment.
# usage: scripts/fire-alert.sh <alertname> [severity] [label=value...]
set -eu
if [ $# -lt 1 ]; then
  echo "usage: $0 <alertname> [severity] [label=value...]" >&2
  exit 2
fi
name=$1
severity=${2:-warning}
[ $# -ge 2 ] && shift 2 || shift 1
cd "$(dirname "$0")/.."
docker compose exec -T alertmanager amtool alert add "$name" "severity=$severity" "$@" \
  --annotation="summary=Ad-hoc alert $name fired by fire-alert.sh" \
  --alertmanager.url=http://localhost:9093
echo "fired $name (severity=$severity)"
