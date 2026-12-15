#!/bin/sh
set -eu

if [ -z "${OPS_METRICS_TOKEN:-}" ]; then
  echo "OPS_METRICS_TOKEN is required to scrape the authenticated /metrics endpoint" >&2
  exit 1
fi

umask 077
printf '%s' "$OPS_METRICS_TOKEN" > /tmp/metrics_token

exec /bin/prometheus \
  --config.file=/etc/prometheus/prometheus.yml \
  --storage.tsdb.path=/prometheus \
  --web.listen-address=0.0.0.0:9090
