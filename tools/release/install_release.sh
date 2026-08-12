#!/usr/bin/env bash
# install_release.sh <release_dir>
# 将 release 的 systemd 单元安装到 /etc/systemd/system（先备份现有），不切换 current。
# 仅安装单元文件 + daemon-reload；activate 由 activate_release.sh 完成。
set -euo pipefail
REL="${1:-}"
if [[ -z "$REL" || ! -d "$REL" ]]; then
  echo "usage: install_release.sh <release_dir>" >&2
  exit 2
fi
REL="$(cd "$REL" && pwd)"
UNIT_SRC="$REL/systemd/hangzhouwan-bridge.service"
UNIT_DST="/etc/systemd/system/hangzhouwan-bridge.service"
TS="$(date -u +%Y%m%dT%H%M%SZ)"

if [[ ! -f "$UNIT_SRC" ]]; then
  echo "ERROR: unit not found in release: $UNIT_SRC" >&2
  exit 1
fi

echo "==> installing systemd unit from ${REL}"
if [[ -f "$UNIT_DST" ]]; then
  cp -a "$UNIT_DST" "${UNIT_DST}.bak.${TS}"
  echo "    backed up existing -> ${UNIT_DST}.bak.${TS}"
fi
install -m 0644 "$UNIT_SRC" "$UNIT_DST"
systemctl daemon-reload
echo "==> unit installed; daemon-reload done"
echo "    current symlink unchanged. activate with: activate_release.sh ${REL}"
