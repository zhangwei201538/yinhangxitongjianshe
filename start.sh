#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR"

# 非演示模式需要 OPS_ADMIN_PASS（全新库强制，已有安全 admin 可省略）；本地演示可用 OPS_SEED_DEMO=true 开启业务数据种子；最终校验与中文报错由主程序启动时给出。
echo "============================================================"
echo "  AETHER-OPS // 可观测性、运维管控与发布审核中心"
echo "============================================================"
echo "  访问地址:  http://127.0.0.1:8000"
echo "  API 文档:  http://127.0.0.1:8000/docs"
echo "  指标端点:  http://127.0.0.1:8000/metrics (需配置 OPS_METRICS_TOKEN 后携带 Bearer)"
echo "  默认账号:  由 OPS_ADMIN_PASS 配置（本地演示数据种子请显式 OPS_SEED_DEMO=true）"
echo "============================================================"

# Compatibility development entry only; production uses the rendered Compose topology.
if [ "${OPS_ENV:-development}" = "production" ]; then
  echo "start.sh 是本地开发入口；生产请使用 deploy/prod/render_standalone_prod.py" >&2
  exit 1
fi
export OPS_RUN_COLLECTOR=true
args=(--host "${AETHER_DEV_HOST:-127.0.0.1}" --port 8000)
if [ "${AETHER_DEV_RELOAD:-0}" = "1" ]; then
  args+=(--reload)
fi
exec uvicorn backend.main:app "${args[@]}"
