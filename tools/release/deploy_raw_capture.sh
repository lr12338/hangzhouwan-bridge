#!/usr/bin/env bash
# deploy_raw_capture.sh
# 一键部署 raw_capture (Loop 5 部署动作；user-gated，operator 调用)
#
# 步骤：
#   1. 激活新 release v0.6-raw-capture-c5fef43 (保留 previous v0.5，可回滚)
#   2. systemctl restart hangzhouwan-bridge (短暂 stop/start)
#   3. 等到 health=HEALTHY
#   4. 打印 raw_capture.* 字段 (raw_capture.enabled 当前为 False，operator 翻 /etc/hangzhouwan/bridge.yaml 后再启一次)
#
# 失败回滚：
#   tools/release/activate_release.sh /opt/hangzhouwan-bridge/releases/v0.5-capture-rejects-2f04520
#   systemctl restart hangzhouwan-bridge
#
# 不在 scope：
#   - /etc/hangzhouwan/bridge.yaml 翻 raw_capture.enabled: true (operator 手动)
#   - 修改 systemd unit
#   - 修改 C++ release
#   - 修改 /opt/hangzhouwan/current 软链 (C++ release 不在 raw_capture scope)
set -euo pipefail

usage() {
  cat <<USAGE
usage: deploy_raw_capture.sh [--help] [--dry-run] [--no-activate] [--release <path>]

一键部署 raw_capture (Loop 5 user-gated 部署动作；operator 调用)

选项：
  --help              显示此帮助并退出
  --dry-run           只打印将要执行的步骤，不真做 systemctl/symlink/health wait
  --no-activate       跳过 activate_release.sh，只做 systemctl restart
                      (适用于 current 已切到目标 release 的场景)
  --release <path>    指定要激活的 release 路径
                      (默认 RAW_CAPTURE_RELEASE env 或
                       /opt/hangzhouwan-bridge/releases/v0.6-raw-capture-c5fef43)

环境变量：
  RAW_CAPTURE_RELEASE       release 路径 (优先级最高)
  RAW_CAPTURE_SVC           systemd unit 名 (默认 hangzhouwan-bridge)
  RAW_CAPTURE_HEALTH_TIMEOUT 等 health=HEALTHY 的秒数 (默认 30)

不在 scope:
  - /etc/hangzhouwan/bridge.yaml 翻 raw_capture.enabled: true (operator 手动)
  - 修改 systemd unit
  - 修改 C++ release
USAGE
}

DRY_RUN=0
DO_ACTIVATE=1
while [[ $# -gt 0 ]]; do
  case "$1" in
    --help|-h) usage; exit 0;;
    --dry-run) DRY_RUN=1; shift;;
    --no-activate) DO_ACTIVATE=0; shift;;
    --release) RELEASE="$2"; shift 2;;
    *) echo "ERROR: unknown arg: $1" >&2; usage; exit 2;;
  esac
done

RELEASE="${RAW_CAPTURE_RELEASE:-/opt/hangzhouwan-bridge/releases/v0.6-raw-capture-c5fef43}"
SVC="${RAW_CAPTURE_SVC:-hangzhouwan-bridge}"
HEALTH_TIMEOUT="${RAW_CAPTURE_HEALTH_TIMEOUT:-30}"

if [[ ! -d "$RELEASE" ]]; then
  echo "ERROR: release not found: $RELEASE" >&2
  echo "  override with RAW_CAPTURE_RELEASE=<path>" >&2
  exit 2
fi

SELF_DIR="$(cd "$(dirname "$0")" && pwd)"

run_or_dry() {
  # run_or_dry <description> <command ...>
  if [[ $DRY_RUN -eq 1 ]]; then
    echo "    (dry-run) $*"
  else
    "$@"
  fi
}

# 1) 激活新 release
if [[ $DO_ACTIVATE -eq 1 ]]; then
  echo "==> [1/3] activate release: $RELEASE"
  run_or_dry activate "$SELF_DIR/activate_release.sh" "$RELEASE"
else
  CUR="$(readlink /opt/hangzhouwan-bridge/current 2>/dev/null || echo none)"
  echo "==> [1/3] (--no-activate) skip; current=$CUR"
fi

# 2) 重启服务
echo "==> [2/3] systemctl restart $SVC"
run_or_dry systemctl sudo -n systemctl restart "$SVC"

# 3) 等到 health=HEALTHY
echo "==> [3/3] wait health=HEALTHY (timeout=${HEALTH_TIMEOUT}s)"
if [[ $DRY_RUN -eq 1 ]]; then
  echo "    (dry-run) skip wait; would call: bridge-ctl health"
else
  deadline=$(( $(date +%s) + HEALTH_TIMEOUT ))
  while :; do
    if sudo -n systemctl is-active "$SVC" >/dev/null 2>&1; then
      HEALTH="$(sudo -n "$SELF_DIR/../../bin/bridge-ctl" health 2>/dev/null \
                | python3 -c 'import json,sys; d=json.loads(sys.stdin.read()); print(d.get("status",""))' 2>/dev/null || echo "")"
      if [[ "$HEALTH" == "HEALTHY" ]]; then
        echo "    health=HEALTHY ✓"
        break
      fi
      echo "    health=$HEALTH (waiting)"
    fi
    if (( $(date +%s) >= deadline )); then
      echo "ERROR: health did not reach HEALTHY within ${HEALTH_TIMEOUT}s" >&2
      echo "       inspect: sudo journalctl -u $SVC -n 50 --no-pager" >&2
      exit 1
    fi
    sleep 2
  done
fi

# 4) 报告 raw_capture stats (此时 enabled=False 是预期；operator 翻 raw_capture.enabled 后再启)
echo
echo "==> post-deploy raw_capture stats (expected: enabled=False, all 0)"
if [[ $DRY_RUN -eq 1 ]]; then
  echo "    (dry-run) skip post-deploy stats query"
else
  sudo -n "$SELF_DIR/../../bin/bridge-ctl" capture --json 2>/dev/null | python3 -c '
import json, sys
d = json.loads(sys.stdin.read())
keys = ("enabled", "raw_capture_total", "raw_capture_success", "raw_capture_failed",
        "raw_capture_dropped", "raw_capture_last_path", "raw_capture_last_error")
print(json.dumps({k: d.get(k) for k in keys}, ensure_ascii=False, indent=2))
' 2>/dev/null || echo "  (bridge-ctl capture --json 暂不可用, 健康但 raw 字段未呈现)"
fi

echo
echo "==> DEPLOY DONE (release activated; raw_capture.enabled 仍 False)"
echo "    下一步 (operator 手动)："
echo "      sudo sed -i 's/^  enabled: false$/  enabled: true/' /etc/hangzhouwan/bridge.yaml"
echo "      sudo systemctl restart $SVC"
echo "      bridge-ctl capture --json | grep raw_capture_total"
echo "    回滚："
echo "      $SELF_DIR/activate_release.sh /opt/hangzhouwan-bridge/releases/v0.5-capture-rejects-2f04520"
echo "      sudo systemctl restart $SVC"
