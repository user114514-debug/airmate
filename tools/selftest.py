"""通信层自测：拉起本地固件桩，验证探测、读状态、下发命令、状态真变。

跑法（项目根目录）：
    .venv\\Scripts\\python.exe tools\\selftest.py
全部输出 PASS 才算这套协议实现真的能用。
"""

from __future__ import annotations

import os
import sys
import threading
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tools"))

import mock_firmware  # noqa: E402
from device import DeviceClient, DeviceError  # noqa: E402

FAILS: list[str] = []


def check(name: str, ok: bool, got=None):
    mark = "PASS" if ok else "FAIL"
    extra = "" if got is None else f"  -> {got}"
    print(f"[{mark}] {name}{extra}")
    if not ok:
        FAILS.append(name)


def main(wire: str):
    mock_firmware.WIRE = wire
    mock_firmware.reset_state()
    mode = "msgpack" if wire == "msgpack" else "json"
    srv = threading.Thread(
        target=mock_firmware.serve, kwargs={"port": 8901}, daemon=True
    )
    srv.start()
    time.sleep(0.4)

    c = DeviceClient("127.0.0.1", 8901)
    st = c.probe()
    check(f"[{mode}] probe 判出线格式", c.wire == mode, c.wire)
    check(f"[{mode}] status 有 pm25", st.get("sensors", {}).get("pm25") == 42)
    check(f"[{mode}] status 有 filter", st.get("filter", {}).get("remaining_percent") == 62)

    c.set_speed(80)
    st = c.status()
    check(f"[{mode}] fan.set speed=80 生效", st.get("speed") == 80, st.get("speed"))
    check(f"[{mode}] percentage 跟着走", st.get("percentage") == 80)

    c.set_power(False)
    st = c.status()
    check(f"[{mode}] 关机能落到 fan_on=False", st.get("fan_on") is False)
    check(f"[{mode}] 关机后 percentage=0", st.get("percentage") == 0)

    c.set_power(True)
    c.set_mode("auto")
    st = c.status()
    check(f"[{mode}] fan.mode.set auto", st.get("fan_mode") == "auto")

    c.set_light(brightness=70)
    st = c.status()
    check(f"[{mode}] brightness 70% -> 178", st.get("brightness") == 178, st.get("brightness"))

    c.set_light(color=(0, 200, 120))
    st = c.status()
    check(f"[{mode}] 颜色写入", (st.get("red"), st.get("green"), st.get("blue")) == (0, 200, 120))

    c.set_child_lock(True)
    check(f"[{mode}] 童锁", c.status().get("child_lock") is True)

    c.select_effect(3)
    check(f"[{mode}] 灯效选到 3", c.effect().get("effect") == 3)
    c.next_effect()
    check(f"[{mode}] next 到 4", c.effect().get("effect") == 4)

    c.reset_filter()
    st = c.status()
    check(f"[{mode}] 滤芯重置到 100%", st["filter"]["remaining_percent"] == 100)

    night = c.night()
    night["enabled"] = True
    c.night_set(night)
    check(f"[{mode}] 夜间开关写回", c.night().get("enabled") is True)

    caps = c.capabilities()
    check(f"[{mode}] capabilities 有动作表", "fan.set" in (caps.get("actions") or []))

    # 错误码要变成中文短句，而不是抛原始异常
    try:
        c.command("no.such.action", {})
        check(f"[{mode}] 未知动作被拒绝", False)
    except DeviceError as e:
        check(f"[{mode}] 未知动作给出中文提示", "不支持" in e.message, e.message)

    # 断线要给出可读错误
    dead = DeviceClient("127.0.0.1", 8999, timeout=1.0)
    try:
        dead.status()
        check(f"[{mode}] 连不上时报错", False)
    except DeviceError as e:
        check(f"[{mode}] 连不上给出中文提示", bool(e.message), e.message)

    print("-" * 46)


if __name__ == "__main__":
    main("json")
    main("msgpack")
    print("ALL PASS" if not FAILS else f"FAILED: {FAILS}")
    sys.exit(0 if not FAILS else 1)
