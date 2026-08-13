# -*- coding: utf-8 -*-
"""基于 paho-mqtt v2 的 AIS 数据源。

连接 broker 后将每条 payload 解码为 AisRecord 推入内部队列，
``stream()`` 以生成器方式 yield 给上层消费者。
"""
from __future__ import annotations

import logging
import queue
import threading
import time
from typing import Iterator, List, Optional

from ..decoder import decode_payload
from ..models import AisRecord
from . import AisSource

_LOG = logging.getLogger("bridge_crossing.mqtt")


def _rc_value(rc):
    """兼容 paho-mqtt 1.x (int) 与 2.x (ReasonCode)。"""
    return int(getattr(rc, "value", rc) or 0)


def _on_connect(client, userdata, flags, reason_code, properties=None):
    rc = _rc_value(reason_code)
    if rc == 0:
        userdata["connected"].set()
        for t in userdata["topics"]:
            client.subscribe(t, qos=1)
            _LOG.info("subscribed %s", t)
    else:
        _LOG.warning("MQTT connect failed reason_code=%s", rc)
        userdata["connected"].clear()


def _on_disconnect(client, userdata, flags, reason_code, properties=None):
    userdata["connected"].clear()
    rc = _rc_value(reason_code)
    if rc != 0:
        _LOG.warning("MQTT disconnected reason_code=%s", rc)


def _on_message(client, userdata, msg):
    userdata["received"] += 1
    try:
        payload = msg.payload.decode("ascii", errors="ignore")
    except Exception:
        return
    data = decode_payload(payload)
    if not data:
        return
    userdata["decoded"] += 1
    rec = AisRecord(
        mmsi=data["mmsi"],
        lon=data["lon"],
        lat=data["lat"],
        speed=data.get("speed", 0.0),
        course=data.get("course", 0.0),
        heading=data.get("heading", 511),
        ais_timestamp=data.get("ais_timestamp", 0),
        receive_timestamp=int(time.time() * 1000),
        source_topic=msg.topic or "",
        ship_name=data.get("ship_name", ""),
        decode_status="ok",
        ship_type=int(data.get("ship_type", 0) or 0),
    )
    try:
        userdata["queue"].put_nowait(rec)
    except queue.Full:
        userdata["dropped"] += 1


class MqttAisSource(AisSource):
    def __init__(
        self,
        host: str,
        port: int = 1883,
        client_id: str = "hangzhouwan_bridge",
        username: str = "",
        password: str = "",
        topics: Optional[List[str]] = None,
        keepalive: int = 60,
        reconnect_sec: float = 5.0,
        queue_size: int = 10000,
    ) -> None:
        self.host = host
        self.port = int(port)
        self.client_id = client_id
        self.username = username
        self.password = password
        self.topics = list(topics or ["upAIS/#"])
        self.keepalive = int(keepalive)
        self.reconnect_sec = float(reconnect_sec)
        self._userdata = {
            "queue": queue.Queue(maxsize=queue_size),
            "connected": threading.Event(),
            "topics": self.topics,
            "received": 0,
            "decoded": 0,
            "dropped": 0,
        }
        self._queue: "queue.Queue[AisRecord]" = self._userdata["queue"]
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._client = None

    # ---- 对外 ----
    def stream(self) -> Iterator[AisRecord]:
        self._ensure_started()
        while not self._stop.is_set():
            try:
                rec = self._queue.get(timeout=1.0)
            except queue.Empty:
                # 队列空时也 yield 一次空操作，让调用方的 next() 有机会返回
                # 但更稳妥的做法：调用方用 for 循环而不是 next()，所以这里
                # 直接让 _queue.get 真正等到数据或停止
                if self._stop.is_set():
                    return
                continue
            yield rec

    def stop(self) -> None:
        self._stop.set()
        if self._client is not None:
            try:
                self._client.disconnect()
            except Exception:
                pass

    def stats(self) -> dict:
        return {
            "received": self._userdata["received"],
            "decoded": self._userdata["decoded"],
            "dropped": self._userdata["dropped"],
            "connected": self._userdata["connected"].is_set(),
        }

    # ---- 内部 ----
    def _ensure_started(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._thread = threading.Thread(
            target=self._run, name="mqtt-ais-source", daemon=True
        )
        self._thread.start()
        # 等待首次连接，避免上层在刚启动时立即超时
        self._userdata["connected"].wait(timeout=10.0)

    def _run(self) -> None:
        try:
            import paho.mqtt.client as mqtt  # type: ignore
        except ImportError as e:
            _LOG.error("paho-mqtt not installed: %s", e)
            return

        client = mqtt.Client(
            callback_api_version=mqtt.CallbackAPIVersion.VERSION2,
            client_id=self.client_id,
        )
        self._client = client
        if self.username:
            client.username_pw_set(self.username, self.password)
        client.user_data_set(self._userdata)
        client.on_connect = _on_connect
        client.on_message = _on_message
        client.on_disconnect = _on_disconnect

        while not self._stop.is_set():
            try:
                client.connect(self.host, self.port, keepalive=self.keepalive)
                client.loop_start()
                # paho-mqtt 内部线程负责接收消息；这里只等 stop
                while not self._stop.is_set():
                    time.sleep(0.5)
                client.loop_stop()
                try:
                    client.disconnect()
                except Exception:
                    pass
            except Exception as e:
                _LOG.warning("MQTT connect error: %s; retry in %ss", e, self.reconnect_sec)
                self._userdata["connected"].clear()
            if not self._stop.is_set():
                time.sleep(self.reconnect_sec)
