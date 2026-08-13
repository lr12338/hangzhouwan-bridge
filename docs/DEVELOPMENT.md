# 开发指南 (DEVELOPMENT)

> 面向开发者的关键文件索引、测试方法、修改流程与注意事项。
> 架构细节见 [ARCHITECTURE.md](ARCHITECTURE.md)，部署见 [DEPLOY.md](DEPLOY.md)。

## 1. 开发环境

```bash
cd /data/hangzhouwan-bridge
git checkout feat/approach-detector

# 依赖
pip3 install -r requirements.lock   # paho-mqtt, pyyaml, pyais

# 运行测试
python3 -m pytest tests/ -q                    # 全量（期望 80 passed）
python3 -m pytest tests/test_approach.py -q     # 单文件
python3 -m pytest --collect-only -q             # 仅列举

# 回放验证（不需 MQTT）
python3 scripts/replay.py tests/fixtures/demo.jsonl --config config/bridge.example.yaml
python3 scripts/approach_replay.py tests/fixtures/approach_fleet.jsonl --config config/bridge.example.yaml
```

**Python 版本：** 3.8+（生产 bm1684 为 3.8.10）。注意 `ensurepip` 可能缺失，
venv 创建需用 `--without-pip` + get-pip.py，或克隆已有 venv。

## 2. 关键文件索引

### 2.1 核心算法（修改风险最高，需充分测试）

| 文件 | 行数 | 职责 | 修改注意 |
|---|---|---|---|
| `bridge_crossing/approach.py` | 322 | ApproachDetector 趋近预警状态机 | 改状态机必须跑 `test_approach.py`(14) + `approach_replay.py` 门禁 |
| `bridge_crossing/detector.py` | 142 | CrossingDetector 穿桥检测状态机 | 改判定逻辑必须跑 `test_detector.py`(7) + `replay.py` 门禁 |
| `bridge_crossing/gate.py` | 90 | GateLine 虚拟门线几何 | 几何改动影响所有检测器；跑 `test_gate.py`(4) |
| `bridge_crossing/geo.py` | 78 | haversine/投影工具 | 纯数学，跑 `test_geo.py`(5) |
| `bridge_crossing/trajectory.py` | 43 | MmsiState 单船状态 | CrossingDetector 内部状态 |

### 2.2 数据流与解码

| 文件 | 行数 | 职责 |
|---|---|---|
| `bridge_crossing/decoder.py` | 241 | AIS 解码：JSON(hifleet) / AIVDM(pyais) / 6-bit 后备 |
| `bridge_crossing/sources/mqtt_source.py` | ~160 | paho-mqtt v2 数据源，解码后推队列 |
| `bridge_crossing/sources/replay_source.py` | ~80 | JSONL 回放数据源（测试用） |
| `bridge_crossing/models.py` | 172 | AisRecord / CrossingEvent / ApproachEvent 数据模型 |

### 2.3 服务编排与运行时

| 文件 | 行数 | 职责 | 修改注意 |
|---|---|---|---|
| `bridge_crossing/daemon.py` | 361 | 长驻入口 + DaemonContext + RPC handler 注册 | 改 RPC 命令需同步改 `bridge-ctl.py` |
| `bridge_crossing/service.py` | 186 | 三段式编排：source -> detector -> store + 回调 | `_run()` 是 AIS 主循环，不得阻塞 |
| `bridge_crossing/capture_trigger.py` | 271 | 异步 UDS arm 客户端（队列+worker） | 改去重/队列逻辑必须跑 `test_capture_trigger.py`(9) |
| `bridge_crossing/control.py` | 263 | Unix socket RPC server/client | framing 协议（4B len + JSON） |

### 2.4 配置与持久化

| 文件 | 行数 | 职责 |
|---|---|---|
| `bridge_crossing/config.py` | 396 | YAML+env 配置加载，所有 Config dataclass |
| `bridge_crossing/persistence.py` | 222 | JsonlRollingStore 按天滚动事件存储 |
| `bridge_crossing/stats.py` | 151 | EventStats 内存聚合统计 |
| `bridge_crossing/store_alerts.py` | 126 | AlertStore 独立告警 JSONL |
| `config/bridge.example.yaml` | - | 配置模板（生产复制到 /etc/hangzhouwan/bridge.yaml） |

### 2.5 CLI 与运维工具

| 文件 | 职责 |
|---|---|
| `bin/bridge-ctl` | sh 包装器（readlink 解析软链 -> venv python -> bridge-ctl.py） |
| `bin/bridge-ctl.py` | 运维 CLI：health/stats/events/approach/capture/inspect/logs/preflight |
| `systemd/hangzhouwan-bridge.service` | systemd 单元（**不得声明 RuntimeDirectory**） |
| `tools/release/build_release.sh` | 构建不可变 release |
| `tools/release/verify_release.sh` | 校验 release 完整性 |
| `tools/release/install_release.sh` | 安装 systemd 单元 |
| `tools/release/activate_release.sh` | 原子切换 current（保留 previous） |

### 2.6 测试

| 文件 | 测试数 | 覆盖 |
|---|---|---|
| `tests/test_approach.py` | 14 | ApproachDetector 状态机全路径 |
| `tests/test_capture_trigger.py` | 9 | 异步 arm / 去重 / 队列满 / 容错 / 非阻塞 |
| `tests/test_config.py` | 6 | example YAML 解析 / approach.south 位置 / 默认值 |
| `tests/test_detector.py` | 7 | CrossingDetector 防抖 / 方向 / north-south 隔离 |
| `tests/test_control.py` | 5 | RPC server/client framing |
| `tests/test_decoder_json.py` | 5 | JSON AIS 解码 |
| `tests/test_decoder.py` | 4 | AIVDM 解码 |
| `tests/test_systemd_unit.py` | 3 | RuntimeDirectory 回归防护 |
| `tests/test_persistence.py` | 3 | JSONL 滚动写入 |
| `tests/test_daemon.py` | 3 | daemon 端到端 |
| `tests/test_stats.py` | 6 | 统计聚合 |
| `tests/test_gate.py` | 4 | 门线几何 |
| `tests/test_geo.py` | 5 | 地理工具 |
| `tests/test_replay_source.py` | 4 | 回放源 |
| `tests/test_mqtt_source.py` | 2 | MQTT 源 |
| **合计** | **80** | |

测试 fixtures：`tests/fixtures/demo.jsonl`（穿桥回放）、`tests/fixtures/approach_fleet.jsonl`（趋近回放）。

### 2.7 脚本

| 文件 | 用途 |
|---|---|
| `scripts/replay.py` | CrossingDetector 回放验证门禁（G6） |
| `scripts/approach_replay.py` | Approach vs Crossing 提前量回放门禁（G7） |
| `scripts/seed_demo.py` | 生成 demo.jsonl 测试数据 |
| `scripts/seed_approach_fleet.py` | 生成 approach_fleet.jsonl 测试数据 |
| `scripts/run_live.py` | 本地 live 运行（不用 systemd） |

## 3. 修改流程

### 3.1 改代码

1. 在 `/data/hangzhouwan-bridge`（`feat/approach-detector` 分支）修改。
2. 跑相关测试：`python3 -m pytest tests/test_<module>.py -q`
3. 跑全量测试：`python3 -m pytest tests/ -q`（必须全绿，≥80 passed）
4. 跑回放门禁：
   ```bash
   python3 scripts/replay.py tests/fixtures/demo.jsonl --config config/bridge.example.yaml
   python3 scripts/approach_replay.py tests/fixtures/approach_fleet.jsonl --config config/bridge.example.yaml
   ```
   两个都必须输出 `GATE: PASS`。
5. `git diff --check`（无空白错误）

### 3.2 改配置

- 仓库内只改 `config/bridge.example.yaml`（模板）。
- 生产配置 `/etc/hangzhouwan/bridge.yaml` 需手动同步（改前先备份）。
- 改 `bridge.example.yaml` 后必须跑 `test_config.py`（验证 YAML 能被 `BridgeCrossingConfig.load()` 正确解析）。

### 3.3 改 systemd 单元

- 改 `systemd/hangzhouwan-bridge.service` 后必须跑 `test_systemd_unit.py`。
- **绝对不能加回 `RuntimeDirectory=hangzhouwan`**（会破坏 video 的 socket）。
- 部署时用 `tools/release/install_release.sh` 安装到 `/etc/systemd/system/`。

### 3.4 改 RPC 命令

1. 在 `daemon.py::_bind_control_handlers` 注册 handler。
2. 在 `bin/bridge-ctl.py` 添加对应子命令。
3. 在 `tests/test_control.py` 或 `tests/test_daemon.py` 添加测试。

## 4. 构建 & 部署

```bash
cd /data/hangzhouwan-bridge

# 1) 测试全绿
python3 -m pytest tests/ -q

# 2) 构建不可变 release
sudo tools/release/build_release.sh <version>
# 产出: /opt/hangzhouwan-bridge/releases/<version>-<commit>/

# 3) 校验
sudo tools/release/verify_release.sh /opt/hangzhouwan-bridge/releases/<version>-<commit>

# 4) 安装 systemd 单元
sudo tools/release/install_release.sh /opt/hangzhouwan-bridge/releases/<version>-<commit>

# 5) 激活（原子切换 current，保留 previous）
sudo tools/release/activate_release.sh /opt/hangzhouwan-bridge/releases/<version>-<commit>

# 6) 仅重启 bridge
sudo systemctl restart hangzhouwan-bridge.service

# 7) 验证
bridge-ctl health
```

**回滚：**
```bash
sudo tools/release/activate_release.sh --force /opt/hangzhouwan-bridge/previous
sudo systemctl restart hangzhouwan-bridge.service
```

## 5. 安全红线

- **禁止** `systemctl restart hangzhouwan.target`（连带重启 video/business）。
- **禁止** 修改 `/home/linaro/hangzhouwan/`、`/opt/hangzhouwan/current/`、bridge_capture_app 源码。
- **禁止** 在 bridge.service 中声明 `RuntimeDirectory=hangzhouwan`。
- **禁止** 修改 `dual_stream_app`、`hangzhouwan-video.service`、`hangzhouwan-business.service`。
- 只允许 `sudo systemctl restart hangzhouwan-bridge.service`（必要时 `hangzhouwan-bridge-capture.service`）。
- 改生产配置前必须备份：`sudo cp -a /etc/hangzhouwan/bridge.yaml /etc/hangzhouwan/bridge.yaml.bak.$(date +%s)`

## 6. 常见开发任务

### 调整趋近门限

改 `config/bridge.example.yaml` 的 `approach.north/south` 参数：
```yaml
approach:
  north:
    arm_eta_sec: 90        # 提前 ARM 的 ETA 阈值（秒）
    max_distance_m: 800    # 跟踪范围
    min_samples: 3         # 确认趋近的最少 AIS 样本
```
改完跑 `approach_replay.py` 验证提前量合理（建议 60-150s）。

### 新增数据源

1. 继承 `bridge_crossing/sources/__init__.py::AisSource`。
2. 实现 `stream()`（yield `AisRecord`）和可选的 `stop()`/`stats()`。
3. 在 `build_source()` 工厂注册。
4. 在 `config.yaml` 的 `source_kind` 中可选。

### 新增告警类型

在 `bridge_crossing/store_alerts.py::AlertStore` 添加 `write_<type>` 方法，
调用 `self.write(kind, message, **extra)`。

## 7. Git 工作流

```bash
git checkout feat/approach-detector
# 修改 -> 测试 -> 提交
git add <files>
git commit -m "fix/feat(scope): description"
git push origin feat/approach-detector
```

提交信息规范：`type(scope): description`
- type: fix / feat / docs / test / refactor
- scope: systemd / config / capture / approach / ops / release / cli
- 不要 amend 已推送的 commit。
