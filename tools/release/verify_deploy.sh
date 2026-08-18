#!/usr/bin/env bash
# verify_deploy.sh
# raw_capture 部署后 gate 验证 (不修改任何状态；只读检查)
#
# 用途：operator 在跑完 deploy_raw_capture.sh 之后跑这个，确认 6 个 gate 全部达成。
# 与 preflight_raw_capture.sh / deploy_raw_capture.sh 构成完整 triplet：
#   preflight → deploy → verify
#
# 检查项（与 /goal 6 gates 对齐）：
#   1. /opt/hangzhouwan-bridge/current 指向 v0.6-raw-capture-*
#   2. /opt/hangzhouwan/current 仍指向 C++ v5.3-capture-quality-* (Excludes)
#   3. hangzhouwan-bridge + hangzhouwan-video 都 active
#   4. bridge-ctl health = HEALTHY
#   5. bridge-ctl capture --json 含 raw_capture_* 字段
#   6. /etc/hangzhouwan/bridge.yaml 含 raw_capture: 段
#   7. /data/hangzhouwan/bridge/captures/raw/ 目录有 _raw.png 文件
#   8. (可选) pytest tests/ -q 在 deployed venv 全绿
#
# 退出码：
#   0 = 全部 gate PASS
#   2 = 有 1+ warning 但核心 gate PASS (建议查看输出)
#   1 = 有 1+ gate FAIL (operator 必须排查)
set -uo pipefail

RELEASE="${RAW_CAPTURE_RELEASE:-/opt/hangzhouwan-bridge/releases/v0.6-raw-capture-c5fef43}"
SVC="${RAW_CAPTURE_SVC:-hangzhouwan-bridge}"
YAML="/etc/hangzhouwan/bridge.yaml"
CAPTURE_DIR="${RAW_CAPTURE_DIR:-/data/hangzhouwan/bridge/captures}"
RUN_PYTEST="${VERIFY_RUN_PYTEST:-0}"

ok=0
warn=0
fail=0
ok_g()  { echo "  ✓ $*"; ok=$((ok+1)); }
warn_g(){ echo "  ⚠ $*"; warn=$((warn+1)); }
fail_g(){ echo "  ✗ $*"; fail=$((fail+1)); }
say() { echo "  $*"; }

echo "==> raw_capture post-deploy verify @ $(date -u +%Y-%m-%dT%H:%M:%SZ)"
echo

# Gate 1
echo "[1/8] /opt/hangzhouwan-bridge/current symlink"
CUR_BRIDGE="$(readlink /opt/hangzhouwan-bridge/current 2>/dev/null || echo '?')"
echo "  → $CUR_BRIDGE"
if [[ "$CUR_BRIDGE" == *"v0.6-raw-capture"* ]]; then
  ok_g "current 已切到 v0.6-raw-capture"
elif [[ "$CUR_BRIDGE" == *"v0.5-capture-rejects"* ]]; then
  fail_g "current 仍指向 v0.5；deploy_raw_capture.sh 未生效或被回滚"
else
  fail_g "current 指向未知 release: $CUR_BRIDGE"
fi

# Gate 2
echo
echo "[2/8] /opt/hangzhouwan/current C++ symlink (Excludes 不动)"
CUR_CPP="$(readlink /opt/hangzhouwan/current 2>/dev/null || echo '?')"
echo "  → $CUR_CPP"
if [[ "$CUR_CPP" == *"v5.3-capture-quality"* ]]; then
  ok_g "C++ release 未变 (符合 Excludes)"
else
  warn_g "C++ release 已变 (不在 raw_capture scope; 确认是否计划内)"
fi

# Gate 3
echo
echo "[3/8] systemd service state"
if systemctl is-active --quiet "$SVC"; then
  ok_g "$SVC active"
else
  fail_g "$SVC 未 active"
fi
if systemctl is-active --quiet hangzhouwan-video; then
  ok_g "hangzhouwan-video active"
else
  fail_g "hangzhouwan-video 未 active"
fi

# Gate 4
echo
echo "[4/8] bridge-ctl health"
if ! command -v bridge-ctl >/dev/null 2>&1; then
  fail_g "bridge-ctl 不在 PATH"
else
  HEALTH_JSON="$(bridge-ctl health --json 2>&1 || true)"
  HEALTH_STATUS="$(printf '%s' "$HEALTH_JSON" | python3 -c 'import sys,json
try:
    d=json.loads(sys.stdin.read())
    print(d.get("status",""))
except Exception:
    print("?")' 2>/dev/null || echo '?')"
  if [[ "$HEALTH_STATUS" == "HEALTHY" ]]; then
    ok_g "status=HEALTHY"
    if printf '%s' "$HEALTH_JSON" | grep -q '"raw_capture"'; then
      ok_g "health 含 raw_capture 字段"
    else
      warn_g "health 不含 raw_capture 字段 (部署是 v0.6 但 yaml 未配 raw_capture 段？)"
    fi
  else
    fail_g "status=$HEALTH_STATUS (期望 HEALTHY)"
  fi
fi

# Gate 5
echo
echo "[5/8] bridge-ctl capture --json 含 raw_capture_* 字段"
if ! command -v bridge-ctl >/dev/null 2>&1; then
  fail_g "bridge-ctl 不在 PATH"
else
  CAP_JSON="$(bridge-ctl capture --json 2>&1 || true)"
  if printf '%s' "$CAP_JSON" | grep -q '"raw_capture_total"'; then
    RAW_TOTAL="$(printf '%s' "$CAP_JSON" | python3 -c 'import sys,json
try:
    d=json.loads(sys.stdin.read())
    print(d.get("raw_capture_total",0))
except Exception:
    print("?")' 2>/dev/null || echo '?')"
    RAW_SUCC="$(printf '%s' "$CAP_JSON" | python3 -c 'import sys,json
try:
    d=json.loads(sys.stdin.read())
    print(d.get("raw_capture_success",0))
except Exception:
    print("?")' 2>/dev/null || echo '?')"
    RAW_FAIL="$(printf '%s' "$CAP_JSON" | python3 -c 'import sys,json
try:
    d=json.loads(sys.stdin.read())
    print(d.get("raw_capture_failed",0))
except Exception:
    print("?")' 2>/dev/null || echo '?')"
    RAW_LAST="$(printf '%s' "$CAP_JSON" | python3 -c 'import sys,json
try:
    d=json.loads(sys.stdin.read())
    print(d.get("raw_capture_last_path","") or "")
except Exception:
    print("")' 2>/dev/null || echo '')"
    ok_g "raw_capture_total=$RAW_TOTAL success=$RAW_SUCC failed=$RAW_FAIL"
    if [[ -n "$RAW_LAST" ]]; then
      say "  last_path: $RAW_LAST"
    fi
  else
    fail_g "bridge-ctl capture --json 不含 raw_capture_total (active release 不是 v0.6-raw-capture？)"
  fi
fi

# Gate 6
echo
echo "[6/8] /etc/hangzhouwan/bridge.yaml raw_capture 段"
if [[ ! -f "$YAML" ]]; then
  warn_g "$YAML 不存在"
else
  if grep -qE '^raw_capture:' "$YAML"; then
    ok_g "raw_capture 段已存在"
    if grep -qE '^  enabled:[[:space:]]*true' "$YAML"; then
      ok_g "raw_capture.enabled=true (拉帧会启动)"
    else
      warn_g "raw_capture 段存在但 enabled != true (模块实例化但不入队；如需拉帧请翻 true)"
    fi
  else
    warn_g "无 raw_capture 段 (模块未实例化；如需启用请加段并翻 enabled=true)"
  fi
fi

# Gate 7
echo
echo "[7/8] $CAPTURE_DIR/raw/ 抓拍落地"
RAW_DIR="$CAPTURE_DIR/raw"
if [[ ! -d "$RAW_DIR" ]]; then
  warn_g "$RAW_DIR 不存在 (从未触发 ARM 或 raw_capture 段未开)"
else
  RAW_COUNT=$(find "$RAW_DIR" -maxdepth 1 -type f -name '*_raw.png' 2>/dev/null | wc -l)
  if [[ "$RAW_COUNT" -gt 0 ]]; then
    ok_g "$RAW_COUNT 个 _raw.png 文件 (最新 3 个:)"
    find "$RAW_DIR" -maxdepth 1 -type f -name '*_raw.png' -printf '       %TY-%Tm-%Td %TH:%TM  %s B  %f\n' 2>/dev/null | sort -r | head -3
  else
    warn_g "$RAW_DIR 存在但无 _raw.png (等真实 ARM 触发或开 enabled=true)"
  fi
fi

# Gate 8
echo
echo "[8/8] pytest tests/ -q (deployed venv)"
if [[ "$RUN_PYTEST" != "1" ]]; then
  warn_g "跳过 (设 VERIFY_RUN_PYTEST=1 才跑；默认 ~40s)"
else
  if [[ -d "$RELEASE/venv" ]]; then
    if ( cd "$RELEASE" && venv/bin/pytest tests/ -q 2>&1 | tail -3 ); then
      ok_g "pytest tests/ -q 全绿 (deployed venv)"
    else
      fail_g "pytest tests/ -q 在 deployed venv 失败"
    fi
  else
    warn_g "$RELEASE/venv 不存在 (deployed release 没打包 venv？)"
  fi
fi

echo
echo "==> 汇总: ok=$ok warn=$warn fail=$fail"
if [[ "$fail" -gt 0 ]]; then
  echo "    VERIFY FAIL — 有 ✗ 项；operator 必须排查"
  exit 1
elif [[ "$warn" -gt 0 ]]; then
  echo "    VERIFY OK+WARN — 核心 gate 全 PASS；⚠ 项自行判断"
  exit 2
else
  echo "    VERIFY PASS — 6 gates 全部达成"
  exit 0
fi
