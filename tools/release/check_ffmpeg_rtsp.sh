#!/usr/bin/env bash
# check_ffmpeg_rtsp.sh
# 检查部署镜像的 ffmpeg 是否支持 rtsp:// protocol (live ARM smoke 前置探测)
#
# 背景 (reviewer-2 §6 + docs/CAPTURE_QUALITY.md §7)：
#   sophon ffmpeg 4.1.3-sophon-0.8.0 和 Ubuntu apt ffmpeg 4.2.7 在生产部署镜像中
#   均**不**支持 rtsp:// protocol CLI；这意味着 raw_capture worker 跑 subprocess.run
#   时 ffmpeg 会立即报 "Protocol 'rtsp' not found" → failed++ 但不入 ready/。
#   fixture smoke 走 file:// 不受此影响；live ARM smoke 必依赖此探测。
#
# 用途：operator 在 raw_capture.enabled=true 之前先跑这个，确认生产 ffmpeg 能
# 实际拉 RTSP 流；不能则先修 ffmpeg（apt pin non-free / libavformat ctypes / gstreamer）
# 再开 enabled。
#
# 退出码：
#   0 = ffmpeg 支持 rtsp:// + 可执行（建议继续 deploy）
#   2 = ffmpeg 找到但不支持 rtsp:// (warn；live ARM smoke 会失败，fixture 仍能跑)
#   1 = ffmpeg 不在 PATH (fail；需先装 ffmpeg)
set -uo pipefail

FFMPEG_BIN="${FFMPEG_BIN:-}"
CAPTURE_NORTH_URL="${CAPTURE_NORTH_URL:-rtsp://127.0.0.1:65535/probe}"  # 默认不可达 host（仅做解析探测）
PROBE_TIMEOUT="${PROBE_TIMEOUT:-2}"

ok=0
warn=0
fail=0
ok_g()  { echo "  ✓ $*"; ok=$((ok+1)); }
warn_g(){ echo "  ⚠ $*"; warn=$((warn+1)); }
fail_g(){ echo "  ✗ $*"; fail=$((fail+1)); }
say() { echo "  $*"; }

echo "==> ffmpeg rtsp:// probe @ $(date -u +%Y-%m-%dT%H:%M:%SZ)"
echo

# Step 1: 定位 ffmpeg
echo "[1/4] ffmpeg 定位"
if [[ -z "$FFMPEG_BIN" ]]; then
  FFMPEG_BIN="$(command -v ffmpeg 2>/dev/null || true)"
fi
if [[ -z "$FFMPEG_BIN" ]]; then
  # 探测 sophon 默认路径
  for cand in /opt/sophon/sophon-ffmpeg-latest/bin/ffmpeg /usr/local/bin/ffmpeg /usr/bin/ffmpeg; do
    if [[ -x "$cand" ]]; then
      FFMPEG_BIN="$cand"
      break
    fi
  done
fi
if [[ -z "$FFMPEG_BIN" || ! -x "$FFMPEG_BIN" ]]; then
  fail_g "ffmpeg 不在 PATH 且未在常见路径 (/opt/sophon/sophon-ffmpeg-latest/bin, /usr/local/bin, /usr/bin) 找到"
  echo "       override with: FFMPEG_BIN=/path/to/ffmpeg $0"
  echo
  echo "==> 汇总: ok=$ok warn=$warn fail=$fail"
  echo "    FFMPEG MISSING — 必须先装 ffmpeg"
  exit 1
fi
ok_g "ffmpeg: $FFMPEG_BIN"
FFMPEG_VER="$("$FFMPEG_BIN" -version 2>&1 | head -1)"
say "  $FFMPEG_VER"

# Step 2: 列出支持的 protocol (--protocols 或 -protocols)
echo
echo "[2/4] ffmpeg 支持的 protocol 列表"
PROTOCOLS_OUT="$("$FFMPEG_BIN" -hide_banner -protocols 2>&1 | tr -s ' \n' ' ' || true)"
RTSP_OK=0
RTSP_OUT_OK=0
if echo "$PROTOCOLS_OUT" | grep -qwE 'rtsp'; then
  ok_g "rtsp protocol 在支持列表中"
  RTSP_OK=1
else
  warn_g "rtsp protocol 不在支持列表 (live ARM smoke 必然失败)"
  if echo "$PROTOCOLS_OUT" | grep -qwE 'rtsps?[^p]'; then
    warn_g "  (但 rtsps 之类近义 protocol 在；见 -protocols 完整列表)"
  fi
fi
if echo "$PROTOCOLS_OUT" | grep -qwE 'rtmp|tcp|udp|file'; then
  ok_g "rtmp/tcp/udp/file 等基础 protocol 在"
else
  warn_g "rtmp/tcp/udp/file 不全在 (ffmpeg 异常剪裁？)"
fi

# Step 3: 实际尝试 rtsp:// 解析 (用不可达 host，仅验证 protocol 解析)
echo
echo "[3/4] 实际尝试 rtsp:// 解析 (用 $CAPTURE_NORTH_URL，timeout ${PROBE_TIMEOUT}s)"
if [[ "$RTSP_OK" -eq 1 ]]; then
  PROBE_OUT="$(timeout "$PROBE_TIMEOUT" "$FFMPEG_BIN" -hide_banner -loglevel error -rtsp_transport tcp -i "$CAPTURE_NORTH_URL" -t 1 -f null - </dev/null 2>&1 | head -5 || true)"
  if echo "$PROBE_OUT" | grep -qiE 'Protocol .rtsp. not found|impossible to open|rtsp.*not.*support'; then
    warn_g "ffmpeg 列出 rtsp 但实际不可用 (奇怪；protocol 列表与实际能力不一致)"
    say "    stderr: $(echo "$PROBE_OUT" | head -2 | tr '\n' ' ')"
  elif echo "$PROBE_OUT" | grep -qiE 'connection.*refused|Connection.*failed|i/o error|timed? ?out'; then
    ok_g "ffmpeg 接受 rtsp:// 协议 (后续 connect refused/timeout 是网络问题，非 ffmpeg 能力问题)"
  elif echo "$PROBE_OUT" | grep -qiE 'no such file|not found'; then
    warn_g "ffmpeg 找不到必要资源 (ffmpeg 自身不完整？)"
  else
    # 不可达 host 时 ffmpeg 通常输出 i/o error 或 Connection refused
    warn_g "ffmpeg 实际行为未明确 (无典型错误信息；建议手验)"
    say "    stderr 摘录: $(echo "$PROBE_OUT" | head -3 | tr '\n' ' ' | head -c 200)"
  fi
else
  warn_g "跳过实际解析 (Step 2 已判 rtsp 不在列表)"
fi

# Step 4: 总结 + 修复建议
echo
echo "[4/4] 修复建议（如果有问题）"
if [[ "$RTSP_OK" -eq 1 ]]; then
  ok_g "无需修复；可继续 deploy_raw_capture.sh + 翻 raw_capture.enabled=true"
else
  warn_g "需要先修 ffmpeg 才能 live ARM smoke（fixture smoke 不受影响）："
  say "    (a) apt pin ffmpeg: 启用 non-free / universe 后装 ffmpeg 替代 sophon 版本"
  say "    (b) libavformat ctypes: 在 Python 层直接用 libavformat 解析 RTSP (无需 ffmpeg CLI)"
  say "    (c) gstreamer pipeline: gst-launch-1.0 rtspsrc ! appsink → 落 PNG"
  say "    详见 docs/CAPTURE_QUALITY.md §7"
fi

echo
echo "==> 汇总: ok=$ok warn=$warn fail=$fail"
if [[ "$fail" -gt 0 ]]; then
  echo "    PROBE FAIL — ffmpeg 缺失；operator 必须先装"
  exit 1
elif [[ "$RTSP_OK" -eq 0 ]]; then
  echo "    PROBE WARN — ffmpeg 在但不支持 rtsp://；live ARM smoke 会失败，fixture 仍 OK"
  exit 2
else
  echo "    PROBE PASS — ffmpeg 支持 rtsp://；可继续 deploy + 翻 enabled"
  exit 0
fi
