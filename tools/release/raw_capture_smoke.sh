#!/usr/bin/env bash
# raw_capture_smoke.sh
# raw_capture 端到端 smoke（不等真实 ARM；用 file:// URL + released venv 跑通 worker 全链路）
#
# 背景：
#   - 生产 ffmpeg 缺 rtsp:// protocol CLI (sophon 4.1.3 / apt 4.2.7)
#   - 真实 ARM smoke 需等真船过桥，几小时~几天才有 1 次
#   - Gate 5 要求 "bridge-ctl capture --json 在一次真实或 fixture ARM 中看到 raw_capture_total ≥ 1"
#   - 本脚本用 file:// URL 喂 ffmpeg 一个 PNG fixture，绕开 RTSP 限制，验证 worker 全链路
#
# 流程：
#   1) 定位 v0.6+ release（必须在 /opt/hangzhouwan-bridge/releases/v0.6-raw-capture-*）
#   2) 复制 fixture PNG 到 tmp；设 CAPTURE_NORTH_URL=file://<fixture>
#   3) 用 release venv 跑 Python smoke：实例化 RawCaptureClient → start → on_arm_accepted → 等 success
#   4) 校验 _raw.png 文件出现 + raw_capture_success >= 1
#   5) 输出汇总；rc=0 PASS / rc=2 WARN (worker 跑通但 file:// 是绕路) / rc=1 FAIL
#
# 不在 scope：
#   - 不写 daemon state（不修改 /opt/hangzhouwan-bridge/current）
#   - 不触发真 ARM
#   - 不动 /etc/hangzhouwan/bridge.yaml
#   - 不需要 raw_capture.enabled=true (直接用 release venv 跑模块)
set -uo pipefail

RELEASE_DIR="${RAW_CAPTURE_RELEASE:-}"
FIXTURE_PATH="${RAW_CAPTURE_FIXTURE:-/media/root-rw/overlay/tmp/fixture_source.png}"
SMOKE_TMP="${RAW_CAPTURE_SMOKE_TMP:-/tmp/raw_capture_smoke_$$}"
TIMEOUT_SEC="${RAW_CAPTURE_SMOKE_TIMEOUT:-10}"

ok=0
warn=0
fail=0
ok_g()  { echo "  ✓ $*"; ok=$((ok+1)); }
warn_g(){ echo "  ⚠ $*"; warn=$((warn+1)); }
fail_g(){ echo "  ✗ $*"; fail=$((fail+1)); }
say() { echo "  $*"; }

echo "==> raw_capture end-to-end smoke @ $(date -u +%Y-%m-%dT%H:%M:%SZ)"
echo

# Step 1: 定位 v0.6+ release
echo "[1/5] 定位 v0.6+ release"
if [[ -z "$RELEASE_DIR" ]]; then
  # 找 v0.6-raw-capture-* 最新一个
  RELEASE_DIR="$(ls -d /opt/hangzhouwan-bridge/releases/v0.6-raw-capture-* 2>/dev/null | sort -V | tail -1 || true)"
fi
if [[ -z "$RELEASE_DIR" || ! -d "$RELEASE_DIR" ]]; then
  fail_g "未找到 v0.6-raw-capture-* release"
  echo "       override with: RAW_CAPTURE_RELEASE=/path/to/release $0"
  echo "       或先跑: tools/release/build_release.sh v0.6-raw-capture"
  echo
  echo "==> 汇总: ok=$ok warn=$warn fail=$fail"
  echo "    SMOKE FAIL — release 不存在"
  exit 1
fi
ok_g "release: $RELEASE_DIR"

# Step 2: 准备 fixture + tmp
echo
echo "[2/5] 准备 fixture + tmp"
if [[ ! -f "$FIXTURE_PATH" ]]; then
  warn_g "fixture 不存在: $FIXTURE_PATH；用 Python 现造一个 64×64 PNG"
  mkdir -p "$(dirname "$FIXTURE_PATH")"
  python3 -c "
import struct, zlib
# 64x64 RGB 红色 PNG
W, H = 64, 64
def chunk(typ, data):
    return struct.pack('>I', len(data)) + typ + data + struct.pack('>I', zlib.crc32(typ + data) & 0xffffffff)
sig = b'\\x89PNG\\r\\n\\x1a\\n'
ihdr = chunk(b'IHDR', struct.pack('>IIBBBBB', W, H, 8, 2, 0, 0, 0))
# 红色行
raw = b''
for y in range(H):
    raw += b'\\x00' + b'\\xff\\x00\\x00' * W
idat = chunk(b'IDAT', zlib.compress(raw))
iend = chunk(b'IEND', b'')
open('$FIXTURE_PATH', 'wb').write(sig + ihdr + idat + iend)
print('  fixture generated:', '$FIXTURE_PATH', open('$FIXTURE_PATH', 'rb').read().__len__(), 'bytes')
"
fi
ok_g "fixture: $FIXTURE_PATH ($(stat -c%s "$FIXTURE_PATH" 2>/dev/null) bytes)"

rm -rf "$SMOKE_TMP"
mkdir -p "$SMOKE_TMP/raw"
ok_g "tmp dir: $SMOKE_TMP"

# Step 3: 跑 Python smoke
echo
echo "[3/5] 用 release venv 跑 Python smoke (timeout ${TIMEOUT_SEC}s)"
VENV="$RELEASE_DIR/venv"
if [[ ! -x "$VENV/bin/python3" ]]; then
  fail_g "$VENV/bin/python3 不存在"
  exit 1
fi
SMOKE_OUT="$SMOKE_TMP/smoke.out"
SMOKE_RC=0
CAPTURE_DIR="$SMOKE_TMP" \
CAPTURE_NORTH_URL="file://$FIXTURE_PATH" \
CAPTURE_SOUTH_URL="" \
RAW_CAPTURE_TIMEOUT="$TIMEOUT_SEC" \
RAW_CAPTURE_OUTPUT="$SMOKE_TMP/raw" \
timeout "$TIMEOUT_SEC" "$VENV/bin/python3" - > "$SMOKE_OUT" 2>&1 <<'PY' || SMOKE_RC=$?
"""端到端 smoke：实例化 RawCaptureClient + start + on_arm_accepted + 等 success"""
import os, sys, time, json

# 配置从 env 读
capture_dir = os.environ.get("CAPTURE_DIR", "/tmp/raw_capture_smoke")
output_path = os.environ.get("RAW_CAPTURE_OUTPUT", os.path.join(capture_dir, "raw"))
north_url = os.environ.get("CAPTURE_NORTH_URL", "")
south_url = os.environ.get("CAPTURE_SOUTH_URL", "")
timeout_sec = float(os.environ.get("RAW_CAPTURE_TIMEOUT", "5"))

sys.path.insert(0, os.path.join(os.environ.get("RELEASE_DIR", ""), "bridge_crossing"))

from raw_capture import RawCaptureClient, RawCaptureConfig

print(f"[smoke] starting RawCaptureClient (timeout={timeout_sec}s)")
print(f"[smoke] capture_dir={capture_dir}")
print(f"[smoke] north_url={north_url}")
print(f"[smoke] output_path={output_path}")

cfg = RawCaptureConfig(
    enabled=True,
    output_format="png",
    timeout_sec=timeout_sec,
    queue_size=2,
    capture_dir=capture_dir,
    raw_subdir="raw",
    north_url_env="CAPTURE_NORTH_URL",
    south_url_env="CAPTURE_SOUTH_URL",
)
c = RawCaptureClient(cfg)
c.start()
try:
    # 等 worker ready
    time.sleep(0.3)
    s0 = c.stats()
    print(f"[smoke] before: {json.dumps(s0)}")

    # 模拟一次 ARM accepted
    ts_ms = int(time.time() * 1000)
    print(f"[smoke] on_arm_accepted(north, 413221550, {ts_ms}, fix_test_raw)")
    c.on_arm_accepted("north", "413221550", ts_ms, "fix_test_raw")

    # 等 worker 处理（最长 timeout_sec）
    deadline = time.monotonic() + timeout_sec
    success = 0
    failed = 0
    while time.monotonic() < deadline:
        s = c.stats()
        if s["raw_capture_success"] >= 1 or s["raw_capture_failed"] >= 1:
            success = s["raw_capture_success"]
            failed = s["raw_capture_failed"]
            break
        time.sleep(0.1)

    s1 = c.stats()
    print(f"[smoke] after:  {json.dumps(s1)}")
    print(f"[smoke] RESULT: success={success} failed={failed}")
    if success >= 1 and failed == 0:
        print("[smoke] OK")
        sys.exit(0)
    elif success >= 1 and failed >= 1:
        print("[smoke] PARTIAL (some failed)")
        sys.exit(2)
    else:
        print("[smoke] FAIL (no success, no failure = worker didn't run)")
        sys.exit(3)
finally:
    c.stop()
PY

# Step 4: 校验产物
echo
echo "[4/5] 校验 smoke 产物"
if [[ "$SMOKE_RC" -eq 0 ]]; then
  ok_g "Python smoke 退出 rc=0 (success)"
elif [[ "$SMOKE_RC" -eq 2 ]]; then
  warn_g "Python smoke 退出 rc=2 (PARTIAL — some failed)"
elif [[ "$SMOKE_RC" -eq 124 ]]; then
  fail_g "Python smoke timeout (rc=124)"
else
  fail_g "Python smoke 退出 rc=$SMOKE_RC"
  say "  stderr/stdout 末 5 行："
  tail -5 "$SMOKE_OUT" 2>/dev/null | sed 's/^/    /'
fi
RAW_FILES=$(find "$SMOKE_TMP/raw" -maxdepth 1 -type f -name '*_raw.png' 2>/dev/null | wc -l)
if [[ "$RAW_FILES" -gt 0 ]]; then
  ok_g "_raw.png 落地 $RAW_FILES 个 (最新 3 个:)"
  find "$SMOKE_TMP/raw" -maxdepth 1 -type f -name '*_raw.png' \
    -printf '       %TY-%Tm-%Td %TH:%TM  %s B  %f\n' 2>/dev/null | sort -r | head -3
else
  fail_g "_raw.png 0 个 (worker 没写文件)"
fi
# 截取关键 stats
say "  smoke 末 3 行: $(tail -3 "$SMOKE_OUT" 2>/dev/null | tr '\n' ' ' | head -c 200)"

# Step 5: 总结
echo
echo "[5/5] 总结与 Gate 5 关联"
if [[ "$SMOKE_RC" -eq 0 && "$RAW_FILES" -ge 1 ]]; then
  ok_g "本 smoke 满足 Gate 5 'fixture ARM 中 raw_capture_total ≥ 1' 条件"
  say "  (注: 本 smoke 不替代真 ARM；file:// 绕开 RTSP；live ARM 仍需生产 ffmpeg 支持 rtsp://)"
elif [[ "$SMOKE_RC" -eq 2 && "$RAW_FILES" -ge 1 ]]; then
  warn_g "本 smoke PARTIAL — Gate 5 fixture 条件勉强满足 (有 success 但有 failed)"
else
  fail_g "本 smoke FAIL — Gate 5 fixture 条件未满足"
fi

echo
echo "==> 汇总: ok=$ok warn=$warn fail=$fail"
if [[ "$fail" -gt 0 ]]; then
  echo "    SMOKE FAIL — worker 没写出 _raw.png；先看上面 [4/5]"
  exit 1
elif [[ "$warn" -gt 0 ]]; then
  echo "    SMOKE WARN — worker 跑通但有部分失败或 warn"
  exit 2
else
  echo "    SMOKE PASS — worker 全链路通；file:// 旁路 RTSP 限制"
  exit 0
fi
