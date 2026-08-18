# 版本基线快照（pre-raw-capture, 2026-08-18）

> 本文件在 raw_capture 并行通路改造开始前锁定两端（bridge 仓 / 抓拍端 C++）的基线版本号，
> 便于 Loops 1–5 期间任何"基线漂移"立刻可见。
> 数据由 `cat /opt/hangzhouwan/current/manifest.json` 与 `cat /opt/hangzhouwan-bridge/current/manifest.json`
> 一次抓取并人工核对。

## 1. 桥端（bridge / Python daemon）

| 字段 | 值 |
|---|---|
| 仓库 | <https://github.com/lr12338/hangzhouwan-bridge> |
| 本地路径 | `/data/hangzhouwan-bridge` |
| HEAD commit | `19ca22c3639dd284efad976af8776b647c86259c` |
| HEAD short | `19ca22c` |
| 当前分支 | `feat/capture-rejects-alert-2026-08-17` |
| 分支与 origin/main 差异 | ahead 33 commits（截至 2026-08-18 09:50 +08） |
| 远端 | `git@github.com:lr12338/hangzhouwan-bridge.git` |
| 远端 main SHA | `a44e66044280b52568faa8b8b00268b45bc8c7cf` |
| 激活 release | `/opt/hangzhouwan-bridge/current -> /opt/hangzhouwan-bridge/releases/v0.5-capture-rejects-2f04520` |
| Release version | `v0.5-capture-rejects` |
| Release commit | `2f04520c0134e8dbcd8a7a5112815020988b2f59` (short `2f04520`) |
| Release built_utc | `2026-08-17T02:11:54Z` |
| Release sha256 (sha256sum.txt) | `7992065419e504f05c82bffbabad516179ad8d2c9488662207140c583aab4fa6` |
| Release content_files | 41 |
| pytest 基线 | 91+8 passed（capture-reliability 终态） |

> HEAD 与 release commit 错位 7 commits（release 在 `2f04520`，HEAD 在 `19ca22c`），
> 本目标 Loop 0 不重建 release、Loop 5 重建 `v0.6-raw-capture-…-<short>`。

## 2. 抓拍端（C++ / hangzhouwan）

> C++ 源不在 bridge 仓；以下字段由 `/opt/hangzhouwan/current/manifest.json` 一次性读取并人工核对。

| 字段 | 值 |
|---|---|
| 仓库（外部） | `git@…/hangzhouwan`（独立 C++ 仓，本文件不引用其 URL） |
| current 软链 | `/opt/hangzhouwan/current -> /data/hangzhouwan/releases/v5.3-capture-quality-f2-0.3-30dbdc0` |
| version | `v5.3-capture-quality-f2-0.3-30dbdc0` |
| commit | `30dbdc0`（独立 C++ 仓 commit，bridge 仓 commit 列表中不存在） |
| bmodel_sha256 | `d1c295c504888541c27e20fda500976725b9d13b6ef5c91842f247f52c31cfcd` |
| coord_model_a_sha256 | `d25e7d0ed18474c60021b4199a254ada286fc74f79459ff279c7530ddb0d44f8` |
| coord_model_b_sha256 | `f85934c48f4146d0d572676a47b09d1c3f206abe2b00e1662c50b2caf200f48a` |
| 历史 release | `/data/hangzhouwan/releases/` 既有不可变 release 与 `/data/hangzhouwan/releases_legacy_opt/` 历史快照均保留 |

> 本目标不动 C++ 二进制；仅本 Loop 写一行 C++ 现状快照到 bridge docs。

## 3. 现象摘要（来自 state.md）

- 抓拍图 `2560×1440`，约 `770 KB`，**8×8 JPEG 块明显**；CLI `--cli-file` 同一二进制
  直接出图清晰锐利。
- 根因：`H.264 RTSP`（~`1200 kbps/路`）→ `h264_bm` 解码 → `YUV` → `BMCV` → `libjpeg` 二次压缩。
- JPEG 质量在二进制内**硬编码**（推断 80，clamp 1..100），无 `--jpeg-quality` CLI。
- 夜间/雾天平坦暗部叠加，块效应更显著。
- 详细成因与运维指引见 [`docs/CAPTURE_QUALITY.md`](CAPTURE_QUALITY.md)（Loop 4 落地）。

## 4. 复测脚本

```sh
# 桥端 HEAD / 远端 SHA
cd /data/hangzhouwan-bridge
git rev-parse HEAD
git ls-remote --heads origin | grep feat/capture-rejects-alert-2026-08-17

# 抓拍端
cat /opt/hangzhouwan/current/manifest.json \
  | python3 -c "import json,sys; m=json.load(sys.stdin); print(m['version'], m['commit'], m['bmodel_sha256'])"

# 服务活跃
systemctl is-active hangzhouwan-bridge hangzhouwan-video
```

> 历史 release 与旧 `opt` 软链统一保留于 `/data/hangzhouwan/releases_legacy_opt/`。
