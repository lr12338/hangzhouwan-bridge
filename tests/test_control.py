# -*- coding: utf-8 -*-
"""ControlServer / ControlClient 单元测试。"""
import os
import stat
import sys
import tempfile
import threading
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from bridge_crossing.control import ControlServer, ControlClient


def test_ping_roundtrip():
    with tempfile.TemporaryDirectory() as tmp:
        path = os.path.join(tmp, "bridge.sock")
        srv = ControlServer(path)
        srv.start()
        try:
            cli = ControlClient(path)
            r = cli.call("ping")
            assert r["pong"] is True
            assert "ts_ms" in r
        finally:
            srv.stop()


def test_socket_file_mode():
    with tempfile.TemporaryDirectory() as tmp:
        path = os.path.join(tmp, "bridge.sock")
        srv = ControlServer(path, socket_mode=0o660)
        srv.start()
        try:
            mode = stat.S_IMODE(os.stat(path).st_mode)
            assert mode == 0o660
        finally:
            srv.stop()


def test_unknown_cmd_returns_error():
    with tempfile.TemporaryDirectory() as tmp:
        path = os.path.join(tmp, "bridge.sock")
        srv = ControlServer(path)
        srv.start()
        try:
            r = ControlClient(path).call("nope")
            assert "error" in r
            assert r["code"] == -1
        finally:
            srv.stop()


def test_health_handler_override():
    with tempfile.TemporaryDirectory() as tmp:
        path = os.path.join(tmp, "bridge.sock")
        srv = ControlServer(path)
        srv.set_handler("health", lambda req: {"status": "OK", "k": 1})
        srv.start()
        try:
            r = ControlClient(path).call("health")
            assert r["status"] == "OK" and r["k"] == 1
        finally:
            srv.stop()


def test_bad_json_returns_error():
    """server 接收到无法解析的协议时返回 error 而不是崩溃。"""
    import socket
    with tempfile.TemporaryDirectory() as tmp:
        path = os.path.join(tmp, "bridge.sock")
        srv = ControlServer(path)
        srv.start()
        try:
            s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            s.connect(path)
            # 发 4 字节长度 = 0 (空 body)
            import struct
            s.sendall(struct.pack("!I", 0))
            s.settimeout(3)
            data = b""
            while True:
                chunk = s.recv(4096)
                if not chunk: break
                data += chunk
            s.close()
            assert b"error" in data
        finally:
            srv.stop()
