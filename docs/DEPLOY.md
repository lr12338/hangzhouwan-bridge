# 部署指南 (DEPLOY)

将 `hangzhouwan-bridge` v0.2.0 部署为 systemd 长驻服务。

## 0. 前置条件

- Python 3.8+ (与现有 venv 一致)
- 用户 `hangzhouwan-business` (uid 997) 与组 `hangzhouwan` (gid 998) 已存在
- 写权限目录 `/data/hangzhouwan/bridge`
- `/run/hangzhouwan` 可写 (systemd RuntimeDirectory 自动创建)
- 与 `hangzhouwan-business.service` 共用 broker 凭证

## 1. 安装路径

```
/opt/hangzhouwan-bridge/
├── current -> releases/v0.2.0
├── releases/
│   └── v0.2.0/
│       ├── bin/bridge-ctl
│       ├── bridge_crossing/...
│       ├── config/
│       ├── systemd/hangzhouwan-bridge.service
│       ├── venv/
│       └── requirements.lock
```

## 2. 一键安装 (示例)

```bash
set -e
PROJECT=/data/hangzhouwan-bridge
TARGET=/opt/hangzhouwan-bridge
REL=v0.2.0

# 1) 装代码
sudo install -d -m 0755 -o root -g root $TARGET/releases/$REL
sudo cp -r $PROJECT/* $TARGET/releases/$REL/
sudo ln -sfn $TARGET/releases/$REL $TARGET/current

# 2) 独立 venv
sudo -u hangzhouwan-business python3 -m venv $TARGET/current/venv
sudo -u hangzhouwan-business $TARGET/current/venv/bin/pip install -r $TARGET/current/requirements.lock

# 3) systemd 单元
sudo cp $PROJECT/systemd/hangzhouwan-bridge.service /etc/systemd/system/
sudo systemctl daemon-reload

# 4) 配置
sudo install -d -m 0750 /etc/hangzhouwan
sudo tee /etc/hangzhouwan/bridge.env >/dev/null <<'EOF'
BRIDGE_MQTT_HOST=iot.hifleet.com
BRIDGE_MQTT_PORT=1883
BRIDGE_MQTT_CLIENT_ID=mqtt_hyw
BRIDGE_MQTT_USERNAME=mqtt_hyw
BRIDGE_MQTT_PASSWORD=mqtt_hyw
BRIDGE_MQTT_TOPICS=upAIS/#
BRIDGE_OUTPUT_DIR=/data/hangzhouwan/bridge/logs/bridge
EOF
sudo chmod 0640 /etc/hangzhouwan/bridge.env
sudo cp $PROJECT/config/bridge.example.yaml /etc/hangzhouwan/bridge.yaml
sudo chmod 0640 /etc/hangzhouwan/bridge.yaml

# 5) 数据目录
sudo install -d -m 0750 -o hangzhouwan-business -g hangzhouwan /data/hangzhouwan/bridge/logs/bridge
```

## 3. 启动

```bash
sudo systemctl enable --now hangzhouwan-bridge.service
```

## 4. 验证

```bash
# 1) 状态
sudo systemctl status hangzhouwan-bridge.service
sudo -u hangzhouwan-business /opt/hangzhouwan-bridge/current/bin/bridge-ctl status

# 2) 健康
sudo -u hangzhouwan-business /opt/hangzhouwan-bridge/current/bin/bridge-ctl health

# 3) 日志
journalctl -u hangzhouwan-bridge -f

# 4) 数据落地
ls -la /data/hangzhouwan/bridge/logs/bridge/

# 5) 控制 socket
ls -la /run/hangzhouwan/bridge.sock
```

## 5. 回滚

```bash
# 停当前
sudo systemctl stop hangzhouwan-bridge.service
# 切回上一版本
sudo ln -sfn /opt/hangzhouwan-bridge/releases/<prev-version> /opt/hangzhouwan-bridge/current
sudo systemctl start hangzhouwan-bridge.service
```

## 6. 升级到 v0.3.0+

```bash
# 1) 装新版本
sudo install -d -m 0755 /opt/hangzhouwan-bridge/releases/v0.3.0
sudo cp -r v0.3.0/* /opt/hangzhouwan-bridge/releases/v0.3.0/
sudo -u hangzhouwan-business /opt/hangzhouwan-bridge/releases/v0.3.0/venv/bin/pip install -r v0.3.0/requirements.lock

# 2) 切换
sudo systemctl stop hangzhouwan-bridge.service
sudo ln -sfn /opt/hangzhouwan-bridge/releases/v0.3.0 /opt/hangzhouwan-bridge/current
sudo systemctl start hangzhouwan-bridge.service

# 3) 验证
sudo -u hangzhouwan-business /opt/hangzhouwan-bridge/current/bin/bridge-ctl version
```

## 7. 卸载

```bash
sudo systemctl disable --now hangzhouwan-bridge.service
sudo rm /etc/systemd/system/hangzhouwan-bridge.service
sudo rm -rf /opt/hangzhouwan-bridge
# 数据保留
# sudo rm -rf /data/hangzhouwan/bridge
```

## 8. 集成到 hangzhouwan.target (可选)

systemd 单元已声明 `PartOf=hangzhouwan.target` 与 `WantedBy=hangzhouwan.target`，
启动 hangzhouwan.target 时会自动拉起本服务，hangzhouwan.target 停止时也会一并停。
