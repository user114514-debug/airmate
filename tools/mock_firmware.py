"""本地固件桩：按 phicomm-io 社区固件核实过的契约应答，用来在没有真机时联调。

它不是 App 的数据源，App 默认永远不会连它 —— 只有你把设备地址手动填成
127.0.0.1:8899 时才会连上。

    python tools/mock_firmware.py            # JSON 线格式（v0.9.27 那种）
    set WIRE=msgpack && python tools/mock_firmware.py   # MessagePack 线格式

动作与字段都照 device.py 顶部注释里的契约实现；命令会真的改桩里的状态，
所以可以验证"下发命令 → 状态变化"的闭环。
"""

from __future__ import annotations

import json
import os
import threading
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

try:
    import msgpack
except Exception:
    msgpack = None

WIRE = os.environ.get("WIRE", "json").lower()
PORT = int(os.environ.get("PORT", "8899"))

ST = {
    "model": "a1",
    "name": "A1-Stub",
    "version": "0.9.27-community",
    "device_id": "aa:bb:cc:dd:ee:ff",
    "ip": "127.0.0.1",
    "ssid": "TestHome",
    "wifi_connected": True,
    "ap_active": False,
    "fan_on": True,
    "speed": 60,
    "percentage": 60,
    "applied_speed": 60,
    "fan_mode": "manual",
    "fan_state": "running",
    "auto_max_speed": 100,
    "led_enabled": True,
    "led_visible": True,
    "led_always_on": False,
    "brightness": 200,
    "red": 255,
    "green": 180,
    "blue": 60,
    "child_lock": False,
    "sensors": {
        "valid": True,
        "pm25": 42,
        "formaldehyde": 0.021,
        "temperature": 18.4,
        "humidity": 57,
        "co2": 720,
        "sample_count": 30,
    },
    "filter": {
        "remaining_percent": 62,
        "lifetime_hours": 4320,
        "used_seconds": 1641600,
        "replacement_due": False,
    },
}
NIGHT = {"enabled": False, "start_minute": 1380, "end_minute": 420, "brightness": 40}
EFFECT = {"effect": 1, "speed": 5}
# 扫描是异步的：wifi.scan 起头，wifi.scan.get 先返回 scanning=True 若干次，再给结果
SCAN = {"ticks": 0}
WIFI = {"password_set": False}
SCAN_RESULT = [
    {"ssid": "TestHome", "rssi": -42},
    {"ssid": "ChinaNet-8f3a", "rssi": -61},
    {"ssid": "TP-LINK_2.4G", "rssi": -77},
    {"ssid": "Neighbour-5G", "rssi": -88},
]
LOCK = threading.Lock()

_INIT = json.loads(json.dumps(ST))


def reset_state():
    """把桩恢复成初始状态，方便自测跑两轮（json / msgpack）互不影响。"""
    with LOCK:
        ST.clear()
        ST.update(json.loads(json.dumps(_INIT)))
        NIGHT.update({"enabled": False, "start_minute": 1380, "end_minute": 420, "brightness": 40})
        EFFECT.update({"effect": 1, "speed": 5})
        SCAN["ticks"] = 0
        WIFI["password_set"] = False


def _sync_fan():
    on = bool(ST["fan_on"])
    ST["fan_state"] = "running" if on and ST["speed"] > 0 else ("idle" if on else "off")
    ST["percentage"] = ST["speed"] if on else 0
    ST["applied_speed"] = ST["percentage"]


def do_command(action: str, params: dict) -> dict:
    with LOCK:
        if action == "status.get":
            return ST
        if action == "capabilities.get":
            return {
                "model": ST["model"],
                "actions": [
                    "status.get", "fan.set", "fan.mode.set", "fan.mode.toggle",
                    "light.set", "light_always.set", "child_lock.set",
                    "light_effect.select", "light_effect.next", "light_effect.get",
                    "filter.get", "filter.reset", "night.get", "night.set",
                    "wifi.scan", "wifi.scan.get", "config.set", "config.get",
                ],
            }
        if action == "fan.set":
            if "on" in params:
                ST["fan_on"] = bool(params["on"])
            if "speed" in params:
                ST["speed"] = max(0, min(100, int(params["speed"])))
            if "mode" in params:
                ST["fan_mode"] = "auto" if params["mode"] == "auto" else "manual"
            _sync_fan()
            return ST
        if action == "fan.mode.set":
            ST["fan_mode"] = "auto" if params.get("mode") == "auto" else "manual"
            return ST
        if action == "fan.mode.toggle":
            ST["fan_mode"] = "manual" if ST["fan_mode"] == "auto" else "auto"
            return ST
        if action == "light.set":
            if "enabled" in params:
                ST["led_enabled"] = bool(params["enabled"])
            if "always_on" in params:
                ST["led_always_on"] = bool(params["always_on"])
            if "brightness" in params:
                pct = max(0, min(100, int(params["brightness"])))
                # 固件里是 brightness = percent * 255 / 100（整数截断）
                ST["brightness"] = int(pct * 255 / 100)
            if "color" in params:
                c = params["color"]
                ST["red"] = max(0, min(255, int(c.get("r", 0))))
                ST["green"] = max(0, min(255, int(c.get("g", 0))))
                ST["blue"] = max(0, min(255, int(c.get("b", 0))))
            return ST
        if action == "light_always.set":
            ST["led_always_on"] = bool(params.get("enabled"))
            return ST
        if action == "child_lock.set":
            ST["child_lock"] = bool(params.get("enabled"))
            return ST
        if action == "light_effect.get":
            return dict(EFFECT)
        if action == "light_effect.select":
            EFFECT["effect"] = max(0, min(5, int(params.get("effect", 0))))
            return dict(EFFECT)
        if action == "light_effect.next":
            EFFECT["effect"] = (int(EFFECT["effect"]) + 1) % 6
            return dict(EFFECT)
        if action == "light_effect.set":
            if isinstance(params.get("speed"), int):
                EFFECT["speed"] = max(1, min(10, int(params["speed"])))
            return dict(EFFECT)
        if action == "night.get":
            return dict(NIGHT)
        if action == "night.set":
            for k, v in (params or {}).items():
                if k in NIGHT and isinstance(v, type(NIGHT[k])):
                    NIGHT[k] = v
            return dict(NIGHT)
        if action == "filter.get":
            return dict(ST["filter"])
        if action == "filter.reset":
            ST["filter"]["used_seconds"] = 0
            ST["filter"]["remaining_percent"] = 100
            ST["filter"]["replacement_due"] = False
            return dict(ST["filter"])
        if action == "filter.set":
            h = int(params.get("lifetime_hours", 4320))
            ST["filter"]["lifetime_hours"] = max(1, min(20000, h))
            return dict(ST["filter"])
        if action == "sensors.average.get":
            return {"pm25": ST["sensors"]["pm25"], "sample_count": 30}
        if action == "config.get":
            return {
                "ssid": ST.get("ssid") or "",
                "wifi_password_set": bool(WIFI["password_set"]),
                "name": ST.get("name") or "",
                "language": "zh",
            }
        if action == "wifi.scan":
            SCAN["ticks"] = 2
            return {}
        if action == "wifi.scan.get":
            if SCAN["ticks"] > 0:
                SCAN["ticks"] -= 1
                return {"scanning": True, "networks": []}
            return {"scanning": False, "networks": list(SCAN_RESULT)}
        if action == "config.set":
            section = params.get("section")
            values = params.get("values") or {}
            if section != "wifi":
                raise KeyError("unsupported")
            ssid = (values.get("ssid") or "").strip()
            pw = values.get("password") or ""
            # 固件语义：ssid 必填非空；密码为空=开放网络，非空需 8–63 位
            if not ssid or (pw and not (8 <= len(pw) <= 63)):
                raise KeyError("invalid_params")
            ST["ssid"] = ssid
            ST["wifi_connected"] = True
            ST["ap_active"] = False
            ST["ip"] = "192.168.1.88"
            WIFI["password_set"] = bool(pw)
            return {}
        raise KeyError(action)


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _reply(self, obj, code=200):
        if WIRE == "msgpack":
            if msgpack is None:
                body = b"{}"
                ctype = "application/json"
            else:
                body = msgpack.packb(obj, use_bin_type=True)
                ctype = "application/msgpack"
        else:
            body = json.dumps(obj).encode("utf-8")
            ctype = "application/json"
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        path = self.path.split("?")[0]
        if path == "/api/v1/status":
            with LOCK:
                self._reply(json.loads(json.dumps(ST)))
            return
        if path == "/api/v1/capabilities":
            self._reply(do_command("capabilities.get", {}))
            return
        if path == "/api/v1/config":
            with LOCK:
                self._reply(
                    {
                        "product": "a1",
                        "ssid": ST.get("ssid") or "",
                        "wifi_password_set": bool(WIFI["password_set"]),
                        "name": ST.get("name") or "",
                        "language": "zh",
                    }
                )
            return
        self._reply({"code": "not_found", "message": "no such path"}, 404)

    def do_POST(self):
        path = self.path.split("?")[0]
        if path != "/api/v1/command":
            self._reply({"code": "not_found", "message": "no such path"}, 404)
            return
        n = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(n)
        ctype = (self.headers.get("Content-Type") or "").lower()
        if "msgpack" in ctype:
            if msgpack is None:
                self._reply({"code": "unsupported"}, 400)
                return
            body = msgpack.unpackb(raw, raw=False, strict_map_key=False)
        else:
            body = json.loads(raw.decode("utf-8"))
        rid = body.get("request_id") or uuid.uuid4().hex
        action = body.get("action") or ""
        params = body.get("params") or {}
        try:
            data = do_command(action, params)
            self._reply({"request_id": rid, "code": "ok", "message": "ok", "data": data})
        except KeyError as ex:
            code = str(ex.args[0]) if ex.args else "unsupported"
            if code not in ("invalid_params", "unsupported", "busy", "conflict", "storage_error"):
                code = "unsupported"
            self._reply({"request_id": rid, "code": code, "message": code, "data": {}})


def serve(port: int = PORT):
    srv = ThreadingHTTPServer(("127.0.0.1", port), H)
    srv.serve_forever()


if __name__ == "__main__":
    print(f"stub on http://127.0.0.1:{PORT} wire={WIRE}")
    serve()
