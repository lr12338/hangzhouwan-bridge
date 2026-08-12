#!/usr/bin/env bash
# activate_release.sh <release_dir>
# 原子切换 /opt/hangzhouwan-bridge/current -> release，保留 previous，可回滚。
# 不自动 restart 服务（由调用方显式 systemctl restart hangzhouwan-bridge.service）。
set -euo pipefail
REL="${1:-}"
if [[ -z "$REL" || ! -d "$REL" ]]; then
  echo "usage: activate_release.sh <release_dir>" >&2
  exit 2
fi
RELEASE_ROOT="${BRIDGE_RELEASE_ROOT:-/opt/hangzhouwan-bridge}"
REL="$(cd "$REL" && pwd)"
CUR="${RELEASE_ROOT}/current"
PREV="${RELEASE_ROOT}/previous"

# 校验 release 通过
SELF_DIR="$(cd "$(dirname "$0")" && pwd)"
if ! "$SELF_DIR/verify_release.sh" "$REL"; then
  echo "ERROR: release verification failed; refusing to activate" >&2
  exit 1
fi

OLD="$(readlink -f "$CUR" 2>/dev/null || true)"
echo "==> activating ${REL}"
echo "    current -> ${OLD:-<none>}"

# 保留 previous
if [[ -n "$OLD" && "$OLD" != "$REL" ]]; then
  ln -sfn "$OLD" "$PREV"
  echo "    previous -> ${OLD}"
fi

# 原子切换 current（先写临时符号链接再 mv）
TMP="${RELEASE_ROOT}/.current.tmp.$$"
ln -sfn "$REL" "$TMP"
mv -Tf "$TMP" "$CUR"
echo "==> current -> ${REL}"
if [[ -n "$OLD" && "$OLD" != "$REL" ]]; then
  echo "    rollback: activate_release.sh ${OLD}"
else
  echo "    (no previous to rollback to)"
fi
