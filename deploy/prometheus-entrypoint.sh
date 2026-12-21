#!/bin/sh
set -eu

if [ -z "${OPS_METRICS_TOKEN:-}" ]; then
  echo "OPS_METRICS_TOKEN is required to scrape the authenticated /metrics endpoint" >&2
  exit 1
fi

umask 077
printf '%s' "$OPS_METRICS_TOKEN" > /tmp/metrics_token

# D-51: fail fast if the mounted platform rule file is missing. prometheus.yml
# references the same path, and docker-compose mounts deploy/prometheus-rules.yml
# read-only alongside this entrypoint and the main configuration.
rules_file="${PROMETHEUS_RULES_FILE:-/etc/prometheus/prometheus-rules.yml}"
if [ ! -r "$rules_file" ]; then
  echo "Prometheus rule file is missing or unreadable: $rules_file" >&2
  exit 1
fi

exec /bin/prometheus \
  --config.file=/etc/prometheus/prometheus.yml \
  --storage.tsdb.retention.time="${PROMETHEUS_RETENTION_TIME:-15d}" \
  --storage.tsdb.path=/prometheus \
  --web.listen-address=0.0.0.0:9090
