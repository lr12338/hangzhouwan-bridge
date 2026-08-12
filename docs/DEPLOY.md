# 部署指南 (DEPLOY)

`hangzhouwan-bridge` v0.2.0 部署为 systemd 长驻服务，参考 `hangzhouwan-business` 的部署模式。

📦 仓库: <https://github.com/lr12338/hangzhouwan-bridge>

## 0. 前置条件

- Python 3.8+ (与现有 venv 一致)
- 用户 `hangzhouwan-business` (uid 997) 与组 `hangzhouwan` (gid 998) 已存在
- 写权限目录 `/data/hangzhouwan/bridge`
- `/run/hangzhouwan` 可写 (由 `/etc/tmpfiles.d/hangzhouwan.conf` 统一管理 root:hangzhouwan 0770；
  **不可** 在 bridge.service 里声明 RuntimeDirectory=hangzhouwan，否则会夺走 video 服务的 socket 写权限)
- 与 `hangzhouwan-business.service` 共用 broker 凭证

## 1. 安装路径

```
/opt/hangzhouwan-bridge/
├── current -> releases/v0.2.0
├── releases/v0.2.0/
│   ├── bin/bridge-ctl{,.py}
│   ├── bridge_crossing/...
│   ├── config/
│   ├── docs/
│   ├── systemd/hangzhouwan-bridge.service
│   ├── requirements.lock
│   ├── tests/
│   └── venv/
/etc/hangzhouwan/
├── bridge.env         # 凭证 (root:hangzhouwan 0640)
└── bridge.yaml        # 配置 (root:hangzhouwan 0640)
/etc/systemd/system/
└── hangzhouwan-bridge.service
/usr/local/bin/
└── bridge-ctl -> /opt/hangzhouwan-bridge/current/bin/bridge-ctl
/run/hangzhouwan/
└── bridge.sock        # 控制 socket (hangzhouwan-business:hangzhouwan 0660)
/data/hangzhouwan/bridge/logs/bridge/
├── crossings-{date}.jsonl
├── alerts-{date}.jsonl
└── crossings.schema.json
```

## 2. 安装步骤 (GitHub 克隆)

```bash
set -e

# 1) 克隆代码
sudo install -d -m 0755 /opt/hangzhouwan-bridge/releases
sudo git clone https://github.com/lr12338/hangzhouwan-bridge.git /opt/hangzhouwan-bridge/releases/v0.2.0
sudo ln -sfn /opt/hangzhouwan-bridge/releases/v0.2.0 /opt/hangzhouwan-bridge/current

# 2) venv (Python 3.10+ 直接 ensurepip 成功)
python3 -m venv /opt/hangzhouwan-bridge/current/venv
sudo chown -R hangzhouwan-business:hangzhouwan /opt/hangzhouwan-bridge/current/venv
sudo -u hangzhouwan-business /opt/hangzhouwan-bridge/current/venv/bin/pip install -r /opt/hangzhouwan-bridge/current/requirements.lock
```

> **Python 3.8 注意**：`python3 -m venv` 可能因 ensurepip 失败。详见 [§6 Python 3.8 特殊处理](#6-python-38-特殊处理)。

## 3. systemd 单元

```bash
sudo cp /opt/hangzhouwan-bridge/current/systemd/hangzhouwan-bridge.service /etc/systemd/system/
sudo systemctl daemon-reload
```

## 4. 配置文件

```bash
# 4.1) bridge.env — 凭证 (root:hangzhouwan 0640)
sudo tee /etc/hangzhouwan/bridge.env >/dev/null <<'EOF'
BRIDGE_MQTT_HOST=iot.hifleet.com
BRIDGE_MQTT_PORT=1883
BRIDGE_MQTT_CLIENT_ID=mqtt_hyw
BRIDGE_MQTT_USERNAME=mqtt_hyw
BRIDGE_MQTT_PASSWORD=mqtt_hyw
BRIDGE_MQTT_TOPICS=upAIS/#
BRIDGE_OUTPUT_DIR=/data/hangzhouwan/bridge/logs/bridge
EOF
sudo chown root:hangzhouwan /etc/hangzhouwan/bridge.env
sudo chmod 0640 /etc/hangzhouwan/bridge.env

# 4.2) bridge.yaml — 配置 (root:hangzhouwan 0640)
sudo cp /opt/hangzhouwan-bridge/current/config/bridge.example.yaml /etc/hangzhouwan/bridge.yaml
sudo chown root:hangzhouwan /etc/hangzhouwan/bridge.yaml
sudo chmod 0640 /etc/hangzhouwan/bridge.yaml

# 4.3) 数据目录
sudo install -d -m 0750 -o hangzhouwan-business -g hangzhouwan /data/hangzhouwan/bridge/logs/bridge
```

> **凭证说明**：PDF 中的 `hangzhouwan_lurui` 经测试返回 `Not authorized`。生产用 `mqtt_hyw` (hifleet 平台有效账号)。**真实凭证不写入仓库**，仅放 `/etc/hangzhouwan/bridge.env`。

## 5. CLI 软链

```bash
sudo ln -sf /opt/hangzhouwan-bridge/current/bin/bridge-ctl /usr/local/bin/bridge-ctl
```

## 6. Python 3.8 特殊处理

如果 `python3 -m venv` 报：
```
Failing command: ['/opt/.../venv/bin/python3', '-Im', 'ensurepip', '--upgrade', '--default-pip']
```

说明系统 Python 缺 ensurepip。手动装 pip：

```bash
# 1) 创建不带 pip 的 venv
python3 -m venv --without-pip /opt/hangzhouwan-bridge/current/venv
sudo chown -R hangzhouwan-business:hangzhouwan /opt/hangzhouwan-bridge/current/venv

# 2) 下载 Python 3.8 专用 get-pip.py
curl -sL https://bootstrap.pypa.io/pip/3.8/get-pip.py -o /tmp/get-pip.py
chmod a+r /tmp/get-pip.py

# 3) 用 venv 的 python 装 pip
sudo -u hangzhouwan-business /opt/hangzhouwan-bridge/current/venv/bin/python3 \
  /tmp/get-pip.py --target /opt/hangzhouwan-bridge/current/venv/lib/python3.8/site-packages

# 4) 现在可以装依赖
sudo -u hangzhouwan-business /opt/hangzhouwan-bridge/current/venv/bin/python3 -m pip install -r /opt/hangzhouwan-bridge/current/requirements.lock
```

> 注意：`--timeout 120` 在网络差时有用。

## 6.5 不可变发布工作流 (推荐，替代手工 cp)

v0.3.0 起提供 `tools/release/` 脚本，终止"直接 cp 源码到 releases/"的部署方式。

```bash
cd /data/hangzhouwan-bridge
# 构建 (含 VERSION/manifest.json/sha256sum.txt/venv，chmod a-w 不可变)
sudo tools/release/build_release.sh 0.3.0
# 校验 (sha256 自洽 + manifest + venv 冒烟)
sudo tools/release/verify_release.sh /opt/hangzhouwan-bridge/releases/0.3.0-<commit>
# 安装 systemd 单元 (备份现有 + daemon-reload，不切 current)
sudo tools/release/install_release.sh /opt/hangzhouwan-bridge/releases/0.3.0-<commit>
# 原子切换 current，保留 previous
sudo tools/release/activate_release.sh /opt/hangzhouwan-bridge/releases/0.3.0-<commit>
# 仅重启 bridge
sudo systemctl restart hangzhouwan-bridge.service
bridge-ctl health
```

- 回滚：`sudo tools/release/activate_release.sh /opt/hangzhouwan-bridge/previous`
- release 目录不可变 (a-w)；修改代码须重新 build 新版本，不得就地改 release。
- ensurepip 缺失时 build 自动回退克隆 current venv 并按 requirements.lock 同步。

部署顺序：source -> tests -> build -> verify -> install -> activate -> restart bridge only -> health。
**禁止** `systemctl restart hangzhouwan.target` (会重启 video/business)。

## 7. 启动

```bash
sudo systemctl enable --now hangzhouwan-bridge.service
```

## 8. 验证

```bash
# 1) systemd 状态
sudo systemctl status hangzhouwan-bridge.service

# 2) CLI 综合
bridge-ctl status
# 期望: active, HEALTHY, mqtt_connected=True

# 3) 健康 JSON
bridge-ctl health --json

# 4) 日志
journalctl -u hangzhouwan-bridge -f

# 5) 数据落地
ls -la /data/hangzhouwan/bridge/logs/bridge/
# 期望: crossings-YYYYMMDD.jsonl / alerts-YYYYMMDD.jsonl / crossings.schema.json

# 6) control socket
ls -la /run/hangzhouwan/bridge.sock
# 期望: srw-rw---- hangzhouwan-business hangzhouwan

# 7) 启动前自检
bridge-ctl preflight
```

## 9. 回滚

```bash
sudo systemctl stop hangzhouwan-bridge.service
sudo ln -sfn /opt/hangzhouwan-bridge/releases/<prev-version> /opt/hangzhouwan-bridge/current
sudo systemctl start hangzhouwan-bridge.service
```

## 10. 升级

```bash
# 1) 拉新版本到 releases/
cd /opt/hangzhouwan-bridge/releases
sudo git clone https://github.com/lr12338/hangzhouwan-bridge.git v0.3.0
sudo -u hangzhouwan-business /opt/hangzhouwan-bridge/releases/v0.3.0/venv/bin/pip install -r v0.3.0/requirements.lock
# (venv 共享 venv 即可，无需新建)

# 2) 切换
sudo systemctl stop hangzhouwan-bridge.service
sudo ln -sfn /opt/hangzhouwan-bridge/releases/v0.3.0 /opt/hangzhouwan-bridge/current
sudo systemctl start hangzhouwan-bridge.service

# 3) 验证
bridge-ctl version
# 0.3.0
```

## 11. 卸载

```bash
sudo systemctl disable --now hangzhouwan-bridge.service
sudo rm /etc/systemd/system/hangzhouwan-bridge.service
sudo rm /usr/local/bin/bridge-ctl
sudo rm -rf /opt/hangzhouwan-bridge
# 数据保留
# sudo rm -rf /data/hangzhouwan/bridge
```

## 12. 与 hangzhouwan.target 集成

systemd 单元已声明 `PartOf=hangzhouwan.target` 与 `WantedBy=hangzhouwan.target`。
- `systemctl start hangzhouwan.target` → 自动拉起本服务
- `systemctl stop hangzhouwan.target` → 一起停
- 已自动 enable 进 `hangzhouwan.target.wants/`

## 13. 常见部署期错误速查

| 错误 | 原因 | 解决 |
|---|---|---|
| `PermissionError: bridge.yaml` | 文件属主不是 root:hangzhouwan | `sudo chown root:hangzhouwan /etc/hangzhouwan/bridge.yaml` |
| `int() '0o660'` | YAML 八进制被解析为字符串 | 已在 v0.2.0+ 修复 (`ControlConfig.from_dict` 自动识别) |
| `drwx------` 目录 | `cp -r` 沿用了源目录 mode | `sudo chmod -R a+rX /opt/hangzhouwan-bridge/releases/v0.2.0` |
| `ensurepip` 失败 | Python 3.8 缺 ensurepip | 见 §6 手动装 pip |
| `pip ReadTimeoutError` | pypi 网络抖动 | 加 `--timeout 120` 重试 |
| `bridge-ctl: command not found` | 没建软链 | `sudo ln -sf .../bin/bridge-ctl /usr/local/bin/` |
| `Unit hangzhouwan-bridge.service not found` | 没装 systemd 单元 | `sudo cp .../systemd/*.service /etc/systemd/system/` |
| `bridge-ctl: No such file or directory '/usr/local/bin/bridge-ctl.py'` | sh 包装器路径错 | 改用 `/opt/.../bin/bridge-ctl` 直链，或修复包装器的 `$SCRIPT_DIR` |
| `Operation not supported` (journalctl) | linaro 不在 `systemd-journal` 组 | 用 `sudo journalctl` 或 `journalctl -u hangzhouwan-bridge` |
