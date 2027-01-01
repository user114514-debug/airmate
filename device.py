"""airmate 通信层 —— 斐讯社区固件（phicomm-io/iotcloud-community-firmware）HTTP API。

只按官方源码核实过的契约实现，不猜动作名。

信封
    POST /api/v1/command  {"request_id","action","params"}
      -> {"request_id","code","message","data"}
    code 取 ok / accepted；失败 invalid_params / unsupported / busy /
    conflict / storage_error。写操作必须带唯一 request_id。

读状态
    GET /api/v1/status  -> status.get 的 full 视图（含 filter / ssid / ip）

线格式（两套）
    v0.9.27 = JSON（application/json）
    v1.0.0  = MessagePack（application/msgpack，不做 JSON 降级）
    第一次请求按响应 Content-Type 判定，之后固定用同一套。

认证
    设了网页密码后走 Basic，用户名固定 admin。

A1 动作（源码 svc_capability_actions + service_product_mp.inc 核实）
    fan.set             {on?, speed? 0-100, mode? auto|manual}
    fan.mode.set        {mode}
    fan.mode.toggle     {}
    light.set           {enabled?, always_on?, brightness? 0-100, color?{r,g,b} 0-255}
    light_always.set    {enabled}
    child_lock.set      {enabled}
    light_effect.select {effect 0-5}   light_effect.next {}   light_effect.get {}
    filter.get {}       filter.reset {}   filter.set {lifetime_hours 1-20000}
    night.get {}        night.set {...}   sensors.average.get {}
    system.reboot {}    status.get {}     capabilities.get {}  config.get {}

status 关键字段（device_status.c encode_a1 核实）
    fan_on, speed(设定值), percentage(实际风速), applied_speed,
    fan_mode(auto|manual), fan_state(off|idle|running), auto_max_speed,
    led_enabled, led_visible, led_always_on, brightness(0-255),
    red/green/blue(0-255), child_lock,
    sensors{valid, pm25, formaldehyde, temperature, humidity, co2},
    filter{remaining_percent, lifetime_hours, used_seconds, replacement_due},
    name, version, device_id, ip, ssid, ap_active
"""

from __future__ import annotations

import json
import select
import socket
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FuturesTimeout, as_completed
from pathlib import Path

import httpx

from aqi import pm25_to_aqi

try:
    import msgpack  # 只跑 JSON 固件时可以不装
except Exception:  # pragma: no cover
    msgpack = None


JSON = "json"
MP = "msgpack"

_ACCEPT = (
    "application/msgpack, application/json" if msgpack is not None else "application/json"
)

_CODE_TEXT = {
    "invalid_params": "固件不接受该参数组合",
    "unsupported": "固件不支持该操作",
    "busy": "设备正忙，请稍后重试",
    "conflict": "设备状态已变更，已重新读取",
    "storage_error": "设备配置写入失败",
    "unauthorized": "设备认证密码错误",
    "not_found": "设备上不存在该接口",
}


class DeviceError(Exception):
    """给界面看的错误：只带中文短句，不暴露地址和堆栈。"""

    def __init__(self, message: str, kind: str = "net"):
        super().__init__(message)
        self.message = message
        self.kind = kind


def lan_prefix() -> str:
    """本机（或手机）当前所在局域网的 /24 前缀，例如 192.168.1。

    取不到就返回空串 —— 调用方据此提示"没有拿到局域网地址"。
    """
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("223.5.5.5", 80))
        ip = s.getsockname()[0]
    except OSError:
        ip = ""
    finally:
        s.close()
    parts = (ip or "").split(".")
    if len(parts) != 4 or parts[0] in ("", "0", "127"):
        return ""
    return ".".join(parts[:3])


def _tcp_open(host: str, port: int, timeout: float) -> bool:
    """先做一次纯 TCP connect 探测。

    比直接发 HTTP 快一个量级：不在线的主机在 connect 阶段就被 timeout 掐掉，
    不会拖到读响应阶段。
    """
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.settimeout(timeout)
    try:
        s.connect((host, port))
        return True
    except OSError:
        return False
    finally:
        try:
            s.close()
        except OSError:
            pass


def _tcp_open_any(host: str, ports, timeout: float) -> int | None:
    """多个端口同时非阻塞 connect，返回第一个连通的端口（都没有就 None）。

    为什么不用 _tcp_open 挨个试：Windows 上连一个 ARP 里不存在的主机，
    阻塞式 connect 的 settimeout 常常掐不断内核等 ARP 的那几秒，254 个地址
    叠起来就是半分钟。非阻塞 connect 交给 select 等，超时一定生效。
    """
    socks: list[tuple[socket.socket, int]] = []
    try:
        for port in ports:
            s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            s.setblocking(False)
            try:
                s.connect_ex((host, port))
            except OSError:
                pass
            socks.append((s, port))
        deadline = time.time() + timeout
        while socks:
            left = deadline - time.time()
            if left <= 0:
                return None
            _, wlist, xlist = select.select([], [s for s, _ in socks], [s for s, _ in socks], left)
            for item in list(socks):
                s, port = item
                if s not in wlist and s not in xlist:
                    continue
                socks.remove(item)
                try:
                    err = s.getsockopt(socket.SOL_SOCKET, socket.SO_ERROR)
                except OSError:
                    err = -1
                s.close()
                if err == 0:
                    return port
        return None
    except OSError:
        return None
    finally:
        for s, _ in socks:
            try:
                s.close()
            except OSError:
                pass


def _read_device(host: str, port: int) -> dict | None:
    """对一个已确认端口通的地址，尝试按 v0.9.27 JSON 线格式读设备信息。"""
    try:
        with httpx.Client(timeout=1.5, trust_env=False) as c:
            r = c.get(f"http://{host}:{port}/api/v1/status")
        if r.status_code != 200:
            return None
        body = r.content or b""
        if not body.strip().startswith(b"{"):
            return None
        payload = json.loads(body)
    except Exception:
        return None
    data = payload.get("data") if isinstance(payload, dict) else None
    if not isinstance(data, dict):
        data = payload if isinstance(payload, dict) else None
    if not isinstance(data, dict):
        return None
    dev = str(data.get("device_id") or "").replace(":", "").lower()
    if len(dev) < 12:
        return None
    addr = host if port == 80 else f"{host}:{port}"
    return {
        "host": addr,
        "device_id": dev[:12],
        "name": data.get("name") or "",
        "model": str(data.get("model") or "").lower(),
        "version": data.get("version") or "",
        "ssid": data.get("ssid") or "",
    }


def _lan_self_ip() -> str:
    """本机当前局域网 IP；拿不到返回空串。"""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("223.5.5.5", 80))
        return s.getsockname()[0] or ""
    except OSError:
        return ""
    finally:
        s.close()


def scan_lan(
    timeout: float = 0.25,
    workers: int = 255,
    ports=(80, 8000),
    budget: float = 8.0,
) -> dict:
    """扫本网段 1–254，找能把 /api/v1/status 正常回出来的设备。

    只认 JSON 线格式（v0.9.27 稳定版）：APK 里没有 msgpack，
    扫到 MessagePack 固件也解析不了，直接跳过更诚实。
    不依赖任何发现协议，只看 HTTP 能不能通 —— 换网段、DHCP 变了都能重新找到。

    端口按固件默认值试：A1 走 80，M1 走 8000（官方文档里 M1 的热点地址就是
    http://10.0.0.1:8000），只扫 80 会漏掉 M1。两个端口在同一次 select 里
    并行等待，串行试会把最坏耗时翻倍。

    M1 接进路由器后是否仍在 8000 上监听，官方没写明；真机扫不到就把它的
    端口补进 ports —— 这是唯一要改的一处。

    budget 是整次扫描的硬上限：到点就带着已找到的结果返回，绝不让界面
    无限转圈。
    """
    prefix = lan_prefix()
    if not prefix:
        return {"prefix": "", "local": "", "devices": [], "elapsed": 0.0}

    t0 = time.time()
    self_ip = _lan_self_ip()

    hosts = [f"{prefix}.{n}" for n in range(1, 255)]
    hosts = [h for h in hosts if h != self_ip]

    found: list[dict] = []

    def probe(host: str) -> dict | None:
        port = _tcp_open_any(host, ports, timeout)
        if port is None:
            return None
        return _read_device(host, port)

    ex = ThreadPoolExecutor(max_workers=min(workers, max(1, len(hosts))))
    try:
        futs = [ex.submit(probe, h) for h in hosts]
        try:
            for f in as_completed(futs, timeout=budget):
                try:
                    r = f.result()
                except Exception:
                    r = None
                if r:
                    found.append(r)
        except FuturesTimeout:
            pass  # 到点了，用已经扫到的
    finally:
        ex.shutdown(wait=False)

    found.sort(key=lambda d: d["host"])
    return {
        "prefix": prefix,
        "local": f"{prefix}.0/24",
        "devices": found,
        "elapsed": round(time.time() - t0, 2),
    }


# 同一件事，官方两份文档写法不同：common/README 写 binding.config.get/set，
# webui-contract 写 binding.get/set。真机以 capabilities 报的为准，这里只留候选顺序。
ACTION_ALIASES = {
    "binding.get": ("binding.config.get", "binding.get"),
    "binding.set": ("binding.config.set", "binding.set"),
    "linkage.get": ("linkage.config.get", "linkage.get"),
    "linkage.set": ("linkage.config.set", "linkage.set"),
    "fan.mode.set": ("fan.mode.set", "fan.mode.toggle"),
    "set_mode": ("fan.mode.set", "fan.mode.toggle"),
}


class DeviceClient:
    """一台设备的 HTTP 客户端（A1 与 M1 同一套固件，类复用）。"""

    def __init__(
        self,
        host: str,
        port: int = 80,
        password: str | None = None,
        timeout: float = 4.0,
    ):
        self.host = host.strip()
        self.port = int(port or 80)
        self.password = (password or "").strip() or None
        self.timeout = timeout
        self.wire: str | None = None
        self.meta: dict = {}
        self._lock = threading.Lock()
        self._caps_actions: set | None = None

    # ---------- 底层 ----------
    @property
    def base(self) -> str:
        return f"http://{self.host}:{self.port}"

    def _auth(self):
        return ("admin", self.password) if self.password else None

    def _decode(self, resp) -> dict:
        ctype = (resp.headers.get("content-type") or "").lower()
        raw = resp.content
        if ctype.startswith("text/html"):
            raise DeviceError("该地址并非设备接口，可能是路由器或其他网页", "format")
        if "msgpack" in ctype:
            if msgpack is None:
                raise DeviceError("该固件使用 MessagePack 编码，当前缺少 msgpack 库", "format")
            try:
                return msgpack.unpackb(raw, raw=False, strict_map_key=False)
            except Exception:
                raise DeviceError("无法解析设备返回的数据", "format")
        if ctype.startswith("application/json") or ctype.startswith("text/"):
            try:
                return json.loads(raw.decode("utf-8"))
            except Exception:
                raise DeviceError("无法解析设备返回的数据", "format")
        # 没给 Content-Type：先当 JSON，再当 MessagePack
        try:
            return json.loads(raw.decode("utf-8"))
        except Exception:
            pass
        if msgpack is not None:
            try:
                return msgpack.unpackb(raw, raw=False, strict_map_key=False)
            except Exception:
                pass
        raise DeviceError("无法解析设备返回的数据", "format")

    def _encode(self, payload: dict):
        if self.wire == MP:
            if msgpack is None:
                raise DeviceError("该固件使用 MessagePack 编码，当前缺少 msgpack 库", "format")
            return msgpack.packb(payload, use_bin_type=True), "application/msgpack"
        return json.dumps(payload).encode("utf-8"), "application/json"

    def _send(self, method: str, path: str, payload: dict | None = None):
        headers = {"Accept": _ACCEPT}
        body = None
        if payload is not None:
            body, ctype = self._encode(payload)
            headers["Content-Type"] = ctype
        try:
            resp = httpx.request(
                method,
                f"{self.base}{path}",
                content=body,
                headers=headers,
                auth=self._auth(),
                timeout=self.timeout,
            )
        except httpx.TimeoutException:
            raise DeviceError("设备无响应，请确认与本机处于同一局域网")
        except httpx.HTTPError:
            raise DeviceError("无法连接设备，请检查 IP 地址与电源状态")
        if resp.status_code == 401:
            raise DeviceError("设备认证密码错误", "auth")
        if resp.status_code == 403:
            raise DeviceError("设备已拒绝该请求", "refused")
        return resp

    @staticmethod
    def _unwrap(payload):
        """命令/查询的回包可能带信封，也可能直接是 data 本体。"""
        if isinstance(payload, dict) and ("code" in payload or "data" in payload):
            code = payload.get("code")
            if code not in (None, "ok", "accepted"):
                raise DeviceError(_CODE_TEXT.get(code, "设备未接受该指令"), code)
            data = payload.get("data")
            return payload if data is None else data
        return payload

    # ---------- 探测 ----------
    def probe(self) -> dict:
        """读一次 status：定线格式、拿设备身份。失败抛 DeviceError。"""
        with self._lock:
            resp = self._send("GET", "/api/v1/status")
            if resp.status_code == 404:
                raise DeviceError("该地址上未找到固件接口", "format")
            if resp.status_code >= 400:
                raise DeviceError("设备返回错误，请稍后重试", "format")
            ctype = (resp.headers.get("content-type") or "").lower()
            self.wire = MP if "msgpack" in ctype else JSON
            data = self._unwrap(self._decode(resp))
            self.meta = data if isinstance(data, dict) else {}
            return self.meta

    # ---------- 读 ----------
    def status(self) -> dict:
        resp = self._send("GET", "/api/v1/status")
        if resp.status_code >= 400:
            raise DeviceError("设备返回错误，请稍后重试", "format")
        data = self._unwrap(self._decode(resp))
        if not isinstance(data, dict):
            raise DeviceError("无法解析设备返回的数据", "format")
        return data

    def capabilities(self) -> dict:
        resp = self._send("GET", "/api/v1/capabilities")
        if resp.status_code >= 400:
            raise DeviceError("设备返回错误，请稍后重试", "format")
        data = self._unwrap(self._decode(resp))
        return data if isinstance(data, dict) else {}

    def config(self) -> dict:
        resp = self._send("GET", "/api/v1/config")
        if resp.status_code >= 400:
            raise DeviceError("设备返回错误，请稍后重试", "format")
        data = self._unwrap(self._decode(resp))
        return data if isinstance(data, dict) else {}

    def set_mqtt(
        self,
        host: str,
        port: int,
        user: str,
        password: str | None = None,
        enabled: bool | None = None,
    ):
        """写 MQTT 段。固件要求 host / port / user 三个键。

        password 传 None 表示不带该键，设备保留原密码；传空串则是显式清除。
        host 与 user 必填（空用户名表示 local 作用域，允许空串），
        port 必须在 1–65535；enabled 只在设备确实支持该键时才传。
        联动的授权会话走这条连接，但读数仍优先走局域网 UDP。
        """
        host = (host or "").strip()
        if not host:
            raise DeviceError("MQTT 服务地址不能为空", "invalid_params")
        try:
            port = int(port)
        except Exception:
            raise DeviceError("MQTT 端口需为 1–65535", "invalid_params")
        if not 1 <= port <= 65535:
            raise DeviceError("MQTT 端口需为 1–65535", "invalid_params")
        values = {
            "host": host,
            "port": port,
            "user": (user or "").strip(),
        }
        if password is not None:
            values["password"] = password
        if enabled is not None:
            values["enabled"] = bool(enabled)
        return self.command("config.set", {"section": "mqtt", "values": values})

    # ---------- 写 ----------
    def actions(self) -> set:
        """固件 capabilities.get 里声明的动作名集合（缓存）。

        官方文档对同一件事有两套写法（binding.get 与 binding.config.get），
        真实动作以设备自报的能力表为准，不要硬编码。
        """
        if self._caps_actions is not None:
            return self._caps_actions
        acts: set = set()
        try:
            caps = self.capabilities()
        except Exception:
            return set()
        for holder in (caps, caps.get("data") if isinstance(caps, dict) else None):
            if isinstance(holder, dict) and isinstance(holder.get("actions"), list):
                acts = {str(a) for a in holder["actions"]}
                break
        self._caps_actions = acts
        return acts

    def _candidates(self, action: str) -> list[str]:
        alts = ACTION_ALIASES.get(action)
        if not alts:
            return [action]
        acts = self.actions()
        if acts:
            prefer = [a for a in alts if a in acts]
            if prefer:
                return prefer + [a for a in alts if a not in acts]
        return list(alts)

    def command(self, action: str, params: dict | None = None, request_id: str | None = None):
        """发一条命令；动作名有多种写法时，按能力表选中的那个发。

        命中 unsupported 再换下一个候选重试一次——真机上把包打出去才知道
        哪个名字被实现，比在这里猜准。
        """
        last: Exception | None = None
        for name in self._candidates(action):
            try:
                return self._command_once(name, params, request_id)
            except DeviceError as ex:
                last = ex
                if str(getattr(ex, "kind", "")) != "unsupported":
                    raise
        if last is not None:
            raise last
        return {}

    def _command_once(self, action: str, params: dict | None = None, request_id: str | None = None):
        body = {
            "request_id": request_id or uuid.uuid4().hex,
            "action": action,
            "params": params or {},
        }
        resp = self._send("POST", "/api/v1/command", body)
        if resp.status_code >= 400:
            raise DeviceError("设备返回错误，请稍后重试", "format")
        payload = self._decode(resp)
        code = payload.get("code") if isinstance(payload, dict) else None
        if code not in (None, "ok", "accepted"):
            raise DeviceError(_CODE_TEXT.get(code, "设备未接受该指令"), str(code))
        data = payload.get("data") if isinstance(payload, dict) else None
        return data if isinstance(data, dict) else {}

    # ---------- A1 语义 ----------
    def set_power(self, on: bool):
        return self.command("fan.set", {"on": bool(on)})

    def set_speed(self, percent: int):
        """手动风速。0-100。自动模式下不要调，固件自己算。"""
        return self.command("fan.set", {"speed": max(0, min(100, int(percent)))})

    def set_mode(self, mode: str):
        return self.command(
            "fan.mode.set", {"mode": "auto" if mode == "auto" else "manual"}
        )

    def toggle_mode(self):
        return self.command("fan.mode.toggle")

    # ---------- 定时任务（倒计时 / 定时关机都由固件执行）----------
    def schedules(self) -> list:
        """读任务列表。不同固件把列表放在 tasks/schedules/items 里，逐个试。"""
        data = self.command("schedules.get")
        for key in ("tasks", "schedules", "items", "list"):
            val = data.get(key)
            if isinstance(val, list):
                return val
        return []

    def schedule_put(self, task: dict) -> dict:
        """写一条任务。countdown 用 {trigger:'countdown', seconds}，
        到点执行 action/params；返回版本号之类的回执。"""
        return self.command("schedules.put", task)

    def schedule_delete(self, task_id) -> dict:
        return self.command("schedules.delete", {"id": task_id})

    def schedule_enable(self, task_id, enabled: bool = True) -> dict:
        return self.command("schedules.enable", {"id": task_id, "enabled": bool(enabled)})

    def find_countdown(self, action: str = "", params_match: tuple | None = None) -> dict | None:
        """在任务列表里找出属于本应用的那条倒计时任务。

        params_match 给 (键, 值) 时，用 params 里的这个键值来区分
        「关机倒计时」和「猛抽恢复」两条不同的倒计时。
        """
        for task in self.schedules():
            if (task.get("trigger") or "") != "countdown":
                continue
            if action and (task.get("action") or "") != action:
                continue
            if params_match is not None:
                key, want = params_match
                got = (task.get("params") or {}).get(key)
                if got != want:
                    continue
            return task
        return None

    def set_light(
        self,
        enabled: bool | None = None,
        always_on: bool | None = None,
        brightness: int | None = None,
        color: tuple[int, int, int] | None = None,
    ):
        params: dict = {}
        if enabled is not None:
            params["enabled"] = bool(enabled)
        if always_on is not None:
            params["always_on"] = bool(always_on)
        if brightness is not None:
            params["brightness"] = max(0, min(100, int(brightness)))
        if color is not None:
            r, g, b = color
            params["color"] = {
                "r": max(0, min(255, int(r))),
                "g": max(0, min(255, int(g))),
                "b": max(0, min(255, int(b))),
            }
        if not params:
            raise DeviceError("未提供需要下发的灯光参数", "invalid_params")
        return self.command("light.set", params)

    def set_light_always(self, on: bool):
        return self.command("light_always.set", {"enabled": bool(on)})

    def set_child_lock(self, on: bool):
        return self.command("child_lock.set", {"enabled": bool(on)})

    def select_effect(self, effect: int):
        return self.command(
            "light_effect.select", {"effect": max(0, min(5, int(effect)))}
        )

    def next_effect(self):
        return self.command("light_effect.next")

    def effect(self) -> dict:
        return self.command("light_effect.get")

    def filter_info(self) -> dict:
        return self.command("filter.get")

    def reset_filter(self):
        return self.command("filter.reset")

    def set_filter_life(self, hours: int):
        return self.command(
            "filter.set", {"lifetime_hours": max(1, min(20000, int(hours)))}
        )

    def night(self) -> dict:
        return self.command("night.get")

    def night_set(self, params: dict):
        return self.command("night.set", params)

    def sensors_average(self) -> dict:
        return self.command("sensors.average.get")

    # ---------- 联动（数据源绑定 + 自动调速规则）----------
    def binding(self) -> dict:
        """读 A1 的数据源配置：peers / members / group / revision。"""
        return self.command("binding.get")

    def binding_set(self, config: dict):
        """整包回写，必须带上读到的 revision，冲突时设备返回 conflict。"""
        return self.command("binding.set", config)

    def binding_status(self) -> dict:
        """读联动实时状态：peers 的 transport/fresh、average、linkage_status。"""
        return self.command("binding.status.get")

    def binding_probe(self, mac: str) -> dict:
        """让 A1 立刻重新探测某台数据源。"""
        return self.command("binding.probe", {"mac": str(mac)})

    def linkage(self) -> dict:
        """读自动调速规则：enabled / metrics / mode / 阈值 / PID / 统计策略。"""
        return self.command("linkage.get")

    def linkage_set(self, config: dict):
        return self.command("linkage.set", config)

    def reboot(self):
        return self.command("system.reboot")


class Link:
    """把设备的真实状态同步进 STATE，并把 App 的操作变成真实命令。

    - 后台线程轮询（默认 2 秒），另一条线程跑命令，互不堵
    - STATE 是唯一真源，界面只读 STATE
    - 设备拒绝或参数不对，错误落在 dev[dev]["err"]，界面如实显示
    """

    POLL_SECONDS = 2.0
    CONFIRM_SECONDS = 5.0

    def __init__(self, state: dict):
        self.state = state
        self.a1: DeviceClient | None = None
        self.m1: DeviceClient | None = None
        self._cmds: list = []
        self._cmd_lock = threading.Lock()
        self._stop = threading.Event()
        self._threads: list[threading.Thread] = []
        self._wake = threading.Event()
        self._link_lock = threading.Lock()
        # App 自己的采样落盘：重启后还能看到上一次采到的曲线。
        # 这只是本机记录，不是设备历史——设备端不存趋势，界面上要标清楚。
        self._hist_saved_at = 0.0
        self._history_file = Path(__file__).resolve().parent / "history.json"
        self._load_history()

    # ---------- 采样落盘 ----------
    def _load_history(self):
        try:
            raw = json.loads(self._history_file.read_text(encoding="utf-8"))
            pts = raw.get("pm25") if isinstance(raw, dict) else None
            vals = [float(x) for x in (pts or []) if isinstance(x, (int, float))]
        except Exception:
            return
        if not vals:
            return
        self.state["history"] = vals[-1800:]
        self.state["history_resumed"] = True

    def _save_history(self, force: bool = False):
        now = time.time()
        if not force and now - self._hist_saved_at < 60:
            return
        self._hist_saved_at = now
        try:
            vals = [float(x) for x in (self.state.get("history") or [])][-1800:]
            self._history_file.write_text(
                json.dumps({"pm25": vals, "saved_at": int(now)}, ensure_ascii=False),
                encoding="utf-8",
            )
        except Exception:
            pass

    # ---------- 配置 ----------
    @staticmethod
    def _split_host(host: str) -> tuple[str, int]:
        """允许用户填 '192.168.0.1' 或 '192.168.0.1:8080'。"""
        host = (host or "").strip()
        if ":" in host:
            h, _, p = host.partition(":")
            try:
                return h.strip(), int(p)
            except ValueError:
                return h.strip(), 80
        return host, 80

    def configure(
        self,
        a1_host: str = "",
        a1_pw: str = "",
        m1_host: str = "",
        m1_pw: str = "",
    ):
        """换地址/密码就重建客户端（线格式要重新协商）。"""
        a1_host, a1_port = self._split_host(a1_host)
        m1_host, m1_port = self._split_host(m1_host)
        if self.a1 is None or self.a1.host != a1_host or (self.a1.password or "") != (a1_pw or ""):
            self.a1 = DeviceClient(a1_host, a1_port, a1_pw) if a1_host else None
        if self.m1 is None or self.m1.host != m1_host or (self.m1.password or "") != (m1_pw or ""):
            self.m1 = DeviceClient(m1_host, m1_port, m1_pw) if m1_host else None
        dev = self.state.setdefault("dev", {})
        dev.setdefault("a1", {})["host"] = a1_host + (f":{a1_port}" if a1_port != 80 else "")
        dev.setdefault("m1", {})["host"] = m1_host + (f":{m1_port}" if m1_port != 80 else "")
        self._wake.set()

    def start(self):
        if self._threads:
            return
        for target in (self._poll_loop, self._cmd_loop):
            t = threading.Thread(target=target, daemon=True)
            t.start()
            self._threads.append(t)

    def stop(self):
        self._stop.set()
        self._wake.set()

    def nudge(self):
        """把轮询线程从睡眠里叫醒，立刻拉一次。

        手机息屏 / 切后台时 Python 线程会被系统冻住，回来以后数据可能已经过期；
        界面检测到"很久没刷新"就调这个，比等下一个 2 秒节拍快。
        """
        self._wake.set()

    # ---------- WiFi 配网（同步，UI 用 asyncio.to_thread 调）----------
    def _dev_or_fail(self, dev: str = "a1") -> DeviceClient:
        """按设备取客户端，没配地址就如实报离线。"""
        client = self.a1 if dev == "a1" else self.m1
        if client is None:
            raise DeviceError(
                "尚未配置 A1 地址" if dev == "a1" else "尚未配置 M1 地址", "offline"
            )
        return client

    def wifi_scan(self, wait: float = 8.0, dev: str = "a1") -> list[dict]:
        """发起一次扫描并等结果。返回 [{ssid, rssi}]，按信号从强到弱。"""
        client = self._dev_or_fail(dev)
        client.command("wifi.scan")
        deadline = time.time() + wait
        while time.time() < deadline:
            data = client.command("wifi.scan.get")
            if not data.get("scanning"):
                nets = list(data.get("networks") or [])
                nets.sort(key=lambda n: -(n.get("rssi") or -120))
                return nets
            time.sleep(0.5)
        return []

    def wifi_state(self, dev: str = "a1") -> dict:
        """当前网络：脱敏配置里的 ssid，加上状态里的 ssid / ip / 连接与热点标志。"""
        client = self._dev_or_fail(dev)
        cfg = {}
        try:
            cfg = client.config()
        except DeviceError:
            pass
        st = client.status()
        ssid = st.get("ssid") or cfg.get("ssid") or ""
        return {
            "ssid": ssid,
            "ip": st.get("ip") or "",
            "wifi_connected": bool(st.get("wifi_connected")),
            "ap_active": bool(st.get("ap_active")),
            "password_set": bool(cfg.get("wifi_password_set")),
            "host": client.host,
        }

    def wifi_connect(self, ssid: str, password: str = "", dev: str = "a1") -> dict:
        """config.set 写 WiFi，然后等设备真正连上。

        固件语义：ssid 必填；password 为空表示开放网络，非空必须 8–63 位；
        换 SSID 会先清空旧密码。写入后设备先去试连，这期间其它写命令返回 busy。
        """
        client = self._dev_or_fail(dev)
        ssid = (ssid or "").strip()
        if not ssid:
            raise DeviceError("请选择或填写 WiFi 名称")
        pw = password or ""
        if pw and not (8 <= len(pw) <= 63):
            raise DeviceError("WiFi 密码需为 8–63 位")
        client.command(
            "config.set", {"section": "wifi", "values": {"ssid": ssid, "password": pw}}
        )
        deadline = time.time() + 25
        last = {}
        while time.time() < deadline:
            time.sleep(1.2)
            try:
                last = client.status()
            except DeviceError:
                continue
            if last.get("ssid") == ssid and last.get("wifi_connected"):
                return {
                    "ok": True,
                    "ssid": ssid,
                    "ip": last.get("ip") or "",
                    "ap_active": bool(last.get("ap_active")),
                }
        return {
            "ok": False,
            "ssid": ssid,
            "ip": "",
            "ap_active": bool(last.get("ap_active")),
        }

    # ---------- 联动读写（同步，UI 用 asyncio.to_thread 调）----------
    def _a1_or_fail(self) -> DeviceClient:
        if self.a1 is None:
            raise DeviceError("尚未配置 A1 地址", "offline")
        return self.a1

    def scan(self) -> dict:
        """扫一遍当前局域网里的设备。同步执行，UI 侧用 asyncio.to_thread 调。"""
        return scan_lan()

    def mqtt_read(self, dev: str) -> dict:
        """读某台设备的 MQTT 段（脱敏，只有密码是否已设的标记）。"""
        client = self.a1 if dev == "a1" else self.m1
        if client is None:
            raise DeviceError("设备未连接", "offline")
        cfg = client.config()
        return {
            "host": cfg.get("mqtt_host") or "",
            "port": cfg.get("mqtt_port") or 1883,
            "user": cfg.get("mqtt_user") or "",
            "password_set": bool(cfg.get("mqtt_password_set")),
            "enabled": cfg.get("mqtt_enabled"),
        }

    def mqtt_write(
        self,
        dev: str,
        host: str,
        port: int,
        user: str,
        password: str | None = None,
        enabled: bool | None = None,
    ):
        client = self.a1 if dev == "a1" else self.m1
        if client is None:
            raise DeviceError("设备未连接", "offline")
        return client.set_mqtt(host, port, user, password, enabled)

    def binding_read(self) -> dict:
        return self._a1_or_fail().binding()

    def binding_write(self, config: dict) -> dict:
        """写数据源配置。成功后顺手刷新一次缓存，界面立刻跟到新值。"""
        data = self._a1_or_fail().binding_set(config)
        with self._link_lock:
            self._dev("a1")["binding"] = data or {}
        self._wake.set()
        return data

    def binding_status_read(self) -> dict:
        data = self._a1_or_fail().binding_status()
        with self._link_lock:
            self._dev("a1")["bind_status"] = data or {}
        return data

    def binding_probe(self, mac: str) -> dict:
        return self._a1_or_fail().binding_probe(mac)

    def linkage_read(self) -> dict:
        return self._a1_or_fail().linkage()

    # ---------- 倒计时（交给固件执行，App 关了也生效）----------
    def countdown_set(self, seconds: int, action: str = "fan.set", params: dict | None = None) -> dict:
        """写一条倒计时任务：到时由固件执行 action。

        先删掉同类的旧任务（同 action、同 params 判定的那条），再写新的，
        免得任务名额（与普通定时共用 8 个）被占满。
        """
        client = self._a1_or_fail()
        seconds = max(60, min(86400, int(seconds)))
        task = {
            "trigger": "countdown",
            "seconds": seconds,
            "enabled": True,
            "action": action,
            "params": dict(params or {}),
        }
        match = next(iter((params or {}).items()), None)
        try:
            old = client.find_countdown(action, match)
            if old and old.get("id") is not None:
                client.schedule_delete(old["id"])
        except DeviceError:
            pass
        return client.schedule_put(task)

    def countdown_clear(self, action: str = "fan.set", params: dict | None = None) -> bool:
        """撤销本应用写的那条倒计时任务。返回是否确实删掉了一条。"""
        client = self._a1_or_fail()
        match = next(iter((params or {}).items()), None)
        try:
            old = client.find_countdown(action, match)
        except DeviceError:
            return False
        if not old or old.get("id") is None:
            return False
        client.schedule_delete(old["id"])
        return True

    def linkage_write(self, config: dict) -> dict:
        data = self._a1_or_fail().linkage_set(config)
        with self._link_lock:
            self._dev("a1")["linkage"] = data or {}
        self._wake.set()
        return data

    # ---------- 入队 ----------
    def send_a1(self, action: str, params: dict | None = None, pending: tuple | None = None):
        self._enqueue("a1", action, params, pending)

    def send_m1(self, action: str, params: dict | None = None, pending: tuple | None = None):
        self._enqueue("m1", action, params, pending)

    def _enqueue(self, dev: str, action: str, params, pending):
        with self._cmd_lock:
            if len(self._cmds) > 24:  # 用户猛拖滑块时别无限堆
                return
            self._cmds.append((dev, action, params, pending))

    # ---------- 线程 ----------
    def _dev(self, key: str) -> dict:
        return self.state.setdefault("dev", {}).setdefault(key, {})

    def _poll_loop(self):
        while not self._stop.is_set():
            try:
                self._poll_a1()
                self._poll_m1()
            except Exception:
                pass
            self._wake.wait(self.POLL_SECONDS)
            self._wake.clear()

    def _cmd_loop(self):
        while not self._stop.is_set():
            with self._cmd_lock:
                job = self._cmds.pop(0) if self._cmds else None
            if job is None:
                time.sleep(0.05)
                continue
            dev, action, params, pending = job
            client = self.a1 if dev == "a1" else self.m1
            if client is None:
                continue
            d = self._dev(dev)
            if pending:
                key, target = pending
                d.setdefault("pending", {})[key] = {"target": target, "ts": time.time()}
            try:
                client.command(action, params)
                d["err"] = ""
                d["err_ts"] = 0.0
            except DeviceError as e:
                d["err"] = e.message
                d["err_ts"] = time.time()
                if pending:
                    d.setdefault("pending", {}).pop(pending[0], None)
            self._wake.set()

    # ---------- 轮询 ----------
    def _poll_a1(self):
        # 演示模式：完全不碰网络，STATE 里那台假设备由 home 的演示循环推进
        if self.state.get("demo_mode"):
            self._sync()
            return
        d = self._dev("a1")
        if self.a1 is None:
            if d.get("ok"):
                d["ok"] = False
                d["st"] = {}
            self._sync()
            return
        try:
            st = self.a1.status()
        except DeviceError as e:
            d["ok"] = False
            d["err"] = e.message
            d["err_ts"] = time.time()
            d["st"] = {}
            self._sync()
            return
        d["ok"] = True
        d["err"] = ""
        d["err_ts"] = 0.0
        d["ts"] = time.time()
        d["st"] = st
        # 灯效 / 夜间 / 联动这类配置结构不在 status 里，隔几轮拉一次（用于读-改-写）
        self._n = getattr(self, "_n", 0) + 1
        if self._n % 3 == 0:
            for key, action in (
                ("effect", "light_effect.get"),
                ("night", "night.get"),
                ("binding", "binding.get"),
                ("linkage", "linkage.get"),
            ):
                try:
                    d[key] = self.a1.command(action)
                except DeviceError:
                    pass
        if self._n % 2 == 0:
            # 联动实时状态（各数据源是走局域网还是掉到 MQTT、读数是否新鲜）变化更快，
            # 单独按两轮一次的节奏拉，别跟配置混在同一批
            try:
                d["bind_status"] = self.a1.command("binding.status.get")
            except DeviceError:
                pass
        if not self.state.get("demo_mode"):
            self._project_a1(st)
            self._project_extra(d)
        self._settle("a1")
        self._sync()

    def _poll_m1(self):
        if self.state.get("demo_mode"):
            self._sync()
            return
        d = self._dev("m1")
        if self.m1 is None:
            d["ok"] = False
            d["st"] = {}
            self._sync()
            return
        try:
            st = self.m1.status()
        except DeviceError as e:
            d["ok"] = False
            d["err"] = e.message
            d["err_ts"] = time.time()
            d["st"] = {}
            self._sync()
            return
        d["ok"] = True
        d["err"] = ""
        d["ts"] = time.time()
        d["st"] = st
        if not self.state.get("demo_mode"):
            self._project_m1(st)
        self._sync()

    def _sync(self):
        fn = self.state.get("sync_conn")
        if callable(fn):
            try:
                fn()
            except Exception:
                pass

    # ---------- 投影 ----------
    def _project_a1(self, st: dict):
        s = self.state
        sens = st.get("sensors") or {}
        pm = sens.get("pm25")
        s["power"] = bool(st.get("fan_on"))
        s["mode"] = "auto" if st.get("fan_mode") == "auto" else "manual"
        s["speed"] = int(st.get("speed") or 0)
        s["hw_speed"] = int(st.get("percentage") or 0)
        s["fan_state"] = st.get("fan_state") or "off"
        s["auto_max_speed"] = int(st.get("auto_max_speed") or 0)
        if sens.get("valid") and isinstance(pm, (int, float)):
            s["pm25"] = float(pm)
            s["aqi"] = pm25_to_aqi(float(pm))
            s["hcho"] = sens.get("formaldehyde")
            s["temp"] = sens.get("temperature")
            s["humidity"] = sens.get("humidity")
            # 历史曲线是 App 自己采的样：每轮一条，留最近 1 小时
            hist = s.setdefault("history", [])
            hist.append(float(pm))
            if len(hist) > 1800:
                del hist[: len(hist) - 1800]
            self._save_history()
        f = st.get("filter") or {}
        if f:
            s["filter_percent"] = int(f.get("remaining_percent") or 0)
            s["filter_hours"] = int((f.get("used_seconds") or 0) // 3600)
            s["filter_life_hours"] = int(f.get("lifetime_hours") or 4320)
            s["filter_due"] = bool(f.get("replacement_due"))
        s["led_on"] = bool(st.get("led_enabled"))
        s["led_always_on"] = bool(st.get("led_always_on"))
        s["led_visible"] = bool(st.get("led_visible"))
        if st.get("brightness") is not None:
            s["led_brightness"] = int(round(int(st["brightness"]) * 100 / 255))
        s["led_color"] = "#%02X%02X%02X" % (
            int(st.get("red") or 0),
            int(st.get("green") or 0),
            int(st.get("blue") or 0),
        )
        s["child_lock"] = bool(st.get("child_lock"))
        s["a1_name"] = st.get("name") or ""
        s["a1_version"] = st.get("version") or ""
        s["a1_ip"] = st.get("ip") or ""
        s["last_update"] = time.time()

    def _project_extra(self, d: dict):
        """灯效 / 夜间这类配置的真值：只用设备自己报的键，不猜字段名。"""
        s = self.state
        night = d.get("night")
        if isinstance(night, dict):
            for k in ("enabled", "on", "active", "night"):
                if isinstance(night.get(k), bool):
                    s["night"] = night[k]
                    break
        eff = d.get("effect")
        if isinstance(eff, dict):
            if isinstance(eff.get("effect"), int):
                s["led_effect"] = int(eff["effect"])
            if isinstance(eff.get("speed"), int):
                s["led_speed"] = int(eff["speed"])

    def _project_m1(self, st: dict):
        s = self.state
        m = s.setdefault("m1", {})
        m["pm25"] = st.get("pm25")
        m["hcho"] = st.get("formaldehyde")
        m["temp"] = st.get("temperature")
        m["humidity"] = st.get("humidity")
        co2 = (st.get("scd40") or {}).get("co2_ppm")
        if co2 is None:
            cd = st.get("co2_display") or {}
            if cd.get("mcu_data_valid"):
                co2 = cd.get("mcu_co2_ppm")
        m["co2"] = co2
        m["pressure"] = (st.get("barometer") or {}).get("pressure_hpa")
        m["sensor_valid"] = bool(st.get("sensor_valid"))
        m["uart_ready"] = bool(st.get("uart_ready"))
        m["ts"] = time.time()

    # ---------- 确认 ----------
    def _settle(self, dev_key: str):
        """命令的目标值被设备确认（或超时）后清掉"确认中"。"""
        d = self._dev(dev_key)
        pend = d.get("pending") or {}
        now = time.time()
        for key, item in list(pend.items()):
            cur = self.state.get(key)
            target = item.get("target")
            same = cur == target
            if not same and isinstance(cur, (int, float)) and isinstance(target, (int, float)):
                same = abs(float(cur) - float(target)) < 0.6
            if same or now - item.get("ts", now) > self.CONFIRM_SECONDS:
                pend.pop(key, None)
