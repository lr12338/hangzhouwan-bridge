#!/usr/bin/env bash
# preflight_raw_capture.sh
# raw_capture 部署前自检 (不修改任何状态；只读检查)
#
# 用途：operator 在跑 deploy_raw_capture.sh 之前先跑这个，确认所有前置条件满足。
# 不替代 verify_release.sh (那是 release 自身的 SHA 自洽)；
# 是 deployment 上下文 (服务活跃 / env 变量 / ffmpeg / 端口) 的就绪检查。
#
# 退出码：
#   0 = 全部就绪，可继续 deploy
#   1 = 有 1+ 项 hard fail (operator 必须先解决)
#   2 = 有 warning 但可继续 (operator 自行判断)
set -uo pipefail

RELEASE="${RAW_CAPTURE_RELEASE:-/opt/hangzhouwan-bridge/releases/v0.6-raw-capture-c5fef43}"
SVC="${RAW_CAPTURE_SVC:-hangzhouwan-bridge}"
ENV_BRIDGE="/etc/hangzhouwan/bridge.env"
ENV_CAPTURE="/etc/hangzhouwan/bridge-capture.env"
YAML="/etc/hangzhouwan/bridge.yaml"

ok=0
warn=0
fail=0
say() { echo "  $*"; }
ok_g()  { echo "  ✓ $*"; ok=$((ok+1)); }
warn_g(){ echo "  ⚠ $*"; warn=$((warn+1)); }
fail_g(){ echo "  ✗ $*"; fail=$((fail+1)); }

echo "==> raw_capture preflight @ $(date -u +%Y-%m-%dT%H:%M:%SZ)"
echo
echo "[1/6] target release exists and verified"
if [[ ! -d "$RELEASE" ]]; then
  fail_g "release 不存在: $RELEASE"
  echo "       override with: RAW_CAPTURE_RELEASE=/path/to/release $0"
else
  if [[ -f "$RELEASE/manifest.json" && -f "$RELEASE/VERSION" && -f "$RELEASE/sha256sum.txt" ]]; then
    ok_g "release 目录完整 (manifest/VERSION/sha256sum.txt 都有)"
  else
    fail_g "release 目录不完整"
  fi
  if ( cd "$RELEASE" && sha256sum -c sha256sum.txt --quiet ) 2>/dev/null; then
    ok_g "release SHA256 自洽 (sha256sum -c PASS)"
  else
    fail_g "release SHA256 不自洽 (文件被改或构建失败)"
  fi
fi

echo
echo "[2/6] 当前激活的 bridge release (current 软链)"
CUR_BRIDGE="$(readlink /opt/hangzhouwan-bridge/current 2>/dev/null || echo '?')"
echo "  → $CUR_BRIDGE"
if [[ "$CUR_BRIDGE" == "$RELEASE" ]]; then
  ok_g "current 已指向 target release (无 deploy 必要)"
elif [[ "$CUR_BRIDGE" == *"v0.5-capture-rejects"* ]]; then
  ok_g "current 在 v0.5；target 是 v0.6 (deploy 路径正常)"
else
  warn_g "current 既不是 v0.5 也不是 target；deploy 前请人工确认"
fi

echo
echo "[3/6] systemd unit 状态"
if systemctl is-enabled "$SVC" >/dev/null 2>&1; then
  ok_g "$SVC 已 enable"
else
  fail_g "$SVC 未 enable (systemctl enable $SVC)"
fi
if systemctl is-active "$SVC" >/dev/null 2>&1; then
  ok_g "$SVC 当前 active"
else
  fail_g "$SVC 当前 inactive (deploy 前需要先启动)"
fi
if systemctl is-active hangzhouwan-video >/dev/null 2>&1; then
  ok_g "hangzhouwan-video 当前 active (video 服务正常)"
else
  warn_g "hangzhouwan-video 当前 inactive (deploy 后需关注 A/B 视频)"
fi

echo
echo "[4/6] RTSP URL 配置 (CAPTURE_NORTH_URL / CAPTURE_SOUTH_URL)"
# systemd EnvironmentFile 只加载 bridge.env；RawCaptureClient.start() 兜底读 bridge-capture.env
# 这里检查两个文件 + 实际可被 RawCaptureClient 看到的 env
if [[ -r "$ENV_BRIDGE" ]]; then
  NORTH_BRIDGE="$(grep -E '^CAPTURE_NORTH_URL=' "$ENV_BRIDGE" 2>/dev/null | cut -d= -f2- || echo '')"
  [[ -n "$NORTH_BRIDGE" ]] && ok_g "bridge.env 含 CAPTURE_NORTH_URL" || warn_g "bridge.env 不含 CAPTURE_NORTH_URL"
else
  warn_g "bridge.env 不存在或不可读: $ENV_BRIDGE"
fi
if [[ -r "$ENV_CAPTURE" ]]; then
  NORTH_CAP="$(grep -E '^CAPTURE_NORTH_URL=' "$ENV_CAPTURE" 2>/dev/null | cut -d= -f2- || echo '')"
  SOUTH_CAP="$(grep -E '^CAPTURE_SOUTH_URL=' "$ENV_CAPTURE" 2>/dev/null | cut -d= -f2- || echo '')"
  [[ -n "$NORTH_CAP" ]] && ok_g "bridge-capture.env 含 CAPTURE_NORTH_URL (RawCaptureClient 兜底读取)" \
    || warn_g "bridge-capture.env 不含 CAPTURE_NORTH_URL (north ARM 会 failed++)"
  [[ -n "$SOUTH_CAP" ]] && ok_g "bridge-capture.env 含 CAPTURE_SOUTH_URL" \
    || warn_g "bridge-capture.env 不含 CAPTURE_SOUTH_URL (south ARM 会 skipped)"
else
  fail_g "bridge-capture.env 不存在或不可读: $ENV_CAPTURE"
fi
if [[ -f "$YAML" ]]; then
  if grep -E '^  enabled: true' "$YAML" | grep -A2 'raw_capture:' >/dev/null 2>&1; then
    ok_g "$YAML raw_capture.enabled = true (deploy 后 ARM 立即拉帧)"
  elif grep -E 'raw_capture:' "$YAML" >/dev/null 2>&1; then
    warn_g "$YAML raw_capture 段存在但 enabled=false (deploy 后模块实例化但不拉帧；operator 翻)"
  else
    warn_g "$YAML 无 raw_capture 段 (deploy 后模块实例化但不拉帧；operator 加段并翻 enabled=true)"
  fi
fi

echo
echo "[5/6] ffmpeg 可用性 (RawCaptureClient worker 依赖)"
if command -v ffmpeg >/dev/null 2>&1; then
  FFMPEG_PATH="$(command -v ffmpeg)"
  ok_g "ffmpeg 在 PATH: $FFMPEG_PATH"
  if "$FFMPEG_PATH" -hide_banner -version 2>/dev/null | head -1; then
    ok_g "ffmpeg -version 可执行"
  fi
  if "$FFMPEG_PATH" -hide_banner -protocols 2>/dev/null | grep -q "rtsp"; then
    ok_g "ffmpeg 含 rtsp protocol (live RTSP smoke 可用)"
  else
    warn_g "ffmpeg CLI 无 rtsp protocol (live RTSP smoke 不可用；fixture/file:// 可走通；生产闭环见 docs/CAPTURE_QUALITY.md §7)"
  fi
else
  fail_g "ffmpeg 不在 PATH (RawCaptureClient 启动即降级为 disabled)"
fi

echo
echo "[6/6] Python venv / module 可导入 (release 内容自检)"
if [[ -x "$RELEASE/venv/bin/python3" ]]; then
  if "$RELEASE/venv/bin/python3" -c "import bridge_crossing.daemon, bridge_crossing.raw_capture; print('imports OK')" 2>/dev/null; then
    ok_g "release venv import bridge_crossing.daemon + raw_capture OK"
  else
    fail_g "release venv import 失败 (build 损坏；重新 build_release)"
  fi
else
  fail_g "release venv 不存在或不可执行: $RELEASE/venv/bin/python3"
fi
if [[ -f "$RELEASE/bridge_crossing/raw_capture.py" ]]; then
  if grep -q "class RawCaptureClient" "$RELEASE/bridge_crossing/raw_capture.py"; then
    ok_g "raw_capture.py 含 RawCaptureClient class"
  else
    fail_g "raw_capture.py 缺 RawCaptureClient class"
  fi
fi

echo
echo "==> 汇总: ok=$ok warn=$warn fail=$fail"
if [[ $fail -gt 0 ]]; then
  echo "    PREFLIGHT FAIL — 必须先解决 ✗ 项再 deploy"
  exit 1
elif [[ $warn -gt 0 ]]; then
  echo "    PREFLIGHT WARN — 有 ⚠ 项；operator 自行判断后继续"
  exit 2
else
  echo "    PREFLIGHT PASS — 可继续 deploy_raw_capture.sh"
  exit 0
fi
