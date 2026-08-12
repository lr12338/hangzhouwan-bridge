# MQTT AIS 消息格式 (MQTT_FORMATS)

broker `iot.hifleet.com:1883` 的 `upAIS/#` topic 下推送两种 AIS 消息格式，bridge_crossing 同时支持。

📦 项目: <https://github.com/lr12338/hangzhouwan-bridge>

## 格式 A: AIVDM (NMEA 0183) — 大部分 topic

### 示例
```
!AIVDM,1,1,,A,15MwkT7P00Dqof3FwwQbWt7L0F8S,0*3E*1786503602
```

### 字段说明
- `!AIVDM` 起始符
- `1` 片段数
- `1` 片段号
- `` 空 = sequence id
- `A` 信道
- `15MwkT7P00Dqof3FwwQbWt7L0F8S` 6-bit ASCII 编码负载
- `0*3E` 校验和
- `*1786503602` (可选) Unix 时间戳秒，hifleet 自定义后缀

### 解析
- 主路径：`pyais` 库 (>=2.0)
- 后备：自研 6-bit 解码 (类型 1/2/3/18)

### 支持的消息类型
- 类型 1/2/3 — 位置报告 (Class A)
- 类型 18 — 位置报告 (Class B)

### Topic 分布
| Topic | 格式 | 船名 |
|---|---|---|
| `upAIS/base_2222` | AIVDM | ❌ (类型 1 不含船名) |
| `upAIS/base_2245` | AIVDM | ❌ |
| `upAIS/base_2246` | AIVDM | ❌ |
| `upAIS/base_4444` | AIVDM | ❌ |
| `upAIS/yi_feng` | AIVDM | ❌ |
| `upAIS/dtu_shui_yu` | **JSON (格式 B)** | ✅ UTF-8 中文船名 |

### 解析字段
```python
{
    "mmsi": "352006115",
    "lon": -14.02880, "lat": 10.16100,
    "speed": 0.0, "course": 61.7, "heading": 61,
    "ship_name": "",       # AIVDM 类型 1/2/3 不携带
    "ais_timestamp": 0,    # 无时间戳后缀则为 0
}
```

## 格式 B: hifleet 自定义 JSON — `upAIS/dtu_shui_yu`

### 示例
```json
{
  "shipName": "沪环货205",
  "time": "2026-08-12 11:00:53",
  "mmsi": 413966366,
  "longitude": 121.54912666666667,
  "latitude": 31.335308333333334,
  "course": 206.5,
  "heading": 511,
  "speed": 0.0,
  "companyId": ""
}
```

### 字段说明
| 字段 | 类型 | 含义 |
|---|---|---|
| `shipName` | string (UTF-8) | 船名 (中文) |
| `time` | string `"YYYY-MM-DD HH:MM:SS"` | 时间 (UTC) |
| `mmsi` | int | MMSI |
| `longitude` / `latitude` | float | 十进制度 |
| `course` | float | 航向 (度, 0-359.9) |
| `heading` | int | 船首向 (0-359, 511=不可用) |
| `speed` | float | 速度 (节) |
| `companyId` | string | 公司 ID (常为空) |

### 解析
- `bridge_crossing/decoder.py::_decode_json`
- 优先于 AIVDM 解析 (如果 payload 以 `{` 开头)

### 解析字段
```python
{
    "mmsi": "413966366",
    "lon": 121.549..., "lat": 31.335...,
    "speed": 0.0, "course": 206.5, "heading": 511,
    "ship_name": "沪环货205",
    "ais_timestamp": <ms>,   # 从 time 解析
}
```

### 已知 ship_name 字符集
- 中文船名：`沪环货205`、`城投环境109`、`世纪之明21` 等
- 英文/数字：`SMOKE-1000` (本项目 demo)

## 解码优先级

`bridge_crossing/decoder.py::decode_payload(payload)` 流程：

```
1. 如果 payload 看起来是 JSON ({[ 开头) → 调 _decode_json
2. 否则如果是 str 形式 AIVDM → 调 pyais.decode
3. 失败 → 调 _decode_fallback (6-bit 自研)
4. 全部失败 → 返回 None
```

## 异常与静默忽略

- 空 payload → None
- 不以 `!AIVDM` 开头又不是 JSON → 静默返回 None
- 无效 JSON → 静默返回 None
- 无效 6-bit → 静默返回 None

这些消息在 mqtt_source 的 stats 中 `received` 增加但 `decoded` 不变。

## 扩展新格式

如果 broker 上线新格式：

1. 在 `bridge_crossing/decoder.py` 加新分支 (如 `_decode_xml`)
2. 在 `decode_payload` 流程里增加 dispatch
3. 加 `tests/test_decoder_<format>.py` 单测
4. 更新本文档

## 引用

- pyais: <https://github.com/M0r13n/pyais>
- ITU-R M.1371: AIS 技术规范
- hifleet: <https://www.hifleet.com>
