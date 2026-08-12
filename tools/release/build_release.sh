#!/usr/bin/env bash
# build_release.sh <version>
# 构建不可变 bridge release -> /opt/hangzhouwan-bridge/releases/<version>-<commit>/
# 包含: bridge_crossing/ bin/ config/ systemd/ scripts/ docs/ README.md
#        requirements.lock VERSION manifest.json sha256sum.txt venv/
# 不可变: 源码与 venv 构建/校验完成后 chmod -R a-w；current 由 activate 原子切换。
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
RELEASE_ROOT="${BRIDGE_RELEASE_ROOT:-/opt/hangzhouwan-bridge}"
REL_GROUP="${BRIDGE_RELEASE_GROUP:-hangzhouwan}"
PY="${BRIDGE_PYTHON:-python3}"

VERSION="${1:-}"
[[ -z "$VERSION" ]] && VERSION="$(date -u +%Y%m%d%H%M%S)"
COMMIT="$(cd "$REPO_ROOT" && git rev-parse --short=7 HEAD)"
COMMIT_FULL="$(cd "$REPO_ROOT" && git rev-parse HEAD)"
RELNAME="${VERSION}-${COMMIT}"
DEST="${RELEASE_ROOT}/releases/${RELNAME}"

if [[ -e "$DEST" ]]; then
  echo "ERROR: release already exists: $DEST (immutable; bump version)" >&2
  exit 1
fi

STAGE="$(mktemp -d)"
trap 'rm -rf "$STAGE"' EXIT
STAGE_REL="${STAGE}/${RELNAME}"
mkdir -p "$STAGE_REL"

echo "==> building release ${RELNAME}"
echo "    repo:   ${REPO_ROOT} @ ${COMMIT_FULL}"
echo "    dest:   ${DEST}"

# 1) 复制运行时源码（排除开发/测试/缓存/日志）
cd "$REPO_ROOT"
for item in bridge_crossing bin config systemd scripts docs README.md requirements.lock; do
  [[ -e "$item" ]] || continue
  if [[ -d "$item" ]]; then
    mkdir -p "$STAGE_REL/$item"
    cp -a "$item/." "$STAGE_REL/$item/"
  else
    cp -a "$item" "$STAGE_REL/$item"
  fi
done
# 清理缓存
find "$STAGE_REL" -type d -name '__pycache__' -prune -exec rm -rf {} + 2>/dev/null || true
find "$STAGE_REL" -type d -name '.pytest_cache' -prune -exec rm -rf {} + 2>/dev/null || true
find "$STAGE_REL" -type f -name '*.pyc' -delete 2>/dev/null || true

# 2) VERSION
{
  echo "${VERSION}"
  echo "commit=${COMMIT_FULL}"
  echo "commit_short=${COMMIT}"
  echo "built_utc=$(date -u +%Y-%m-%dT%H:%M:%SZ)"
  echo "built_by=${USER:-$(id -un)}"
} > "$STAGE_REL/VERSION"

# 3) venv（从 requirements.lock 重建，可复现）
echo "==> creating venv from requirements.lock"
VENV_OK=0
if "$PY" -c "import ensurepip" 2>/dev/null; then
  if "$PY" -m venv "$STAGE_REL/venv"; then
    "$STAGE_REL/venv/bin/python3" -m pip install --quiet --upgrade pip >/dev/null 2>&1 || true
    "$STAGE_REL/venv/bin/python3" -m pip install --quiet -r "$STAGE_REL/requirements.lock" && VENV_OK=1
  fi
fi
if [[ $VENV_OK -ne 1 ]]; then
  # 回退: 系统 ensurepip 缺失时，克隆已知可用的 current venv 并按 lock 同步
  SRC_VENV="${RELEASE_ROOT}/current/venv"
  echo "    ensurepip unavailable; cloning venv from ${SRC_VENV}"
  cp -a "$SRC_VENV" "$STAGE_REL/venv"
  "$STAGE_REL/venv/bin/python3" -m pip install --quiet -r "$STAGE_REL/requirements.lock" && VENV_OK=1
fi
if [[ $VENV_OK -ne 1 ]]; then
  echo "ERROR: venv creation failed" >&2; exit 1
fi
# 冒烟: 可导入主模块
"$STAGE_REL/venv/bin/python3" -c "import bridge_crossing, bridge_crossing.daemon, bridge_crossing.capture_trigger; print('venv smoke OK')"

# 3.5) 规范化权限：源码/配置对 group/other 可读，bin 可执行
#      (源仓库 umask 077 导致文件 600/700；不规范化则 a-w 后 daemon 无法读取)
chmod -R a+rX "$STAGE_REL"
chmod -R a+rx "$STAGE_REL/bin" 2>/dev/null || true

# 4) sha256sum.txt（覆盖除 venv/ 与自身外的所有文件；venv 由 requirements.lock 保证可复现）
echo "==> generating sha256sum.txt"
(
  cd "$STAGE_REL"
  find . -type f \
    -not -path './venv/*' \
    -not -name 'sha256sum.txt' \
    -not -name 'manifest.json' \
    -print0 | sort -z | xargs -0 sha256sum
) > "$STAGE_REL/sha256sum.txt"

# 5) manifest.json
FILE_COUNT="$(cd "$STAGE_REL" && find . -type f -not -path './venv/*' -not -name 'sha256sum.txt' -not -name 'manifest.json' | wc -l)"
SUMS_SHA="$(sha256sum "$STAGE_REL/sha256sum.txt" | awk '{print $1}')"
"$PY" - <<PY > "$STAGE_REL/manifest.json"
import json
print(json.dumps({
    "name": "${RELNAME}",
    "version": "${VERSION}",
    "commit": "${COMMIT_FULL}",
    "commit_short": "${COMMIT}",
    "built_utc": "$(date -u +%Y-%m-%dT%H:%M:%SZ)",
    "content_files": int("${FILE_COUNT}"),
    "sha256sum_sha256": "${SUMS_SHA}",
    "includes": ["bridge_crossing","bin","config","systemd","scripts","docs","README.md","requirements.lock","VERSION","manifest.json","sha256sum.txt","venv"],
}, ensure_ascii=False, indent=2))
PY

# 6) 校验刚生成的 sha256 自洽
( cd "$STAGE_REL" && sha256sum -c sha256sum.txt --quiet )

# 7) 原子落地 + 不可变
mkdir -p "${RELEASE_ROOT}/releases"
cp -a "$STAGE_REL" "$DEST"
chown -R "root:${REL_GROUP}" "$DEST"
# 不可变：移除写权限，保留 r-x（daemon 仍可读/执行 venv）
chmod -R a-w "$DEST" 2>/dev/null || true
find "$DEST" -type d -exec chmod a+rx {} + 2>/dev/null || true

echo "==> release built: ${DEST}"
echo "    verify:  tools/release/verify_release.sh ${DEST}"
echo "    activate: tools/release/activate_release.sh ${DEST}"
