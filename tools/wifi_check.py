"""配网链路自检：对本地固件桩跑 读状态 → 扫描 → config.set → 状态确认。

    python tools/wifi_check.py

桩是 tools/mock_firmware.py，它按固件契约应答：
wifi.scan / wifi.scan.get 返回 {scanning, networks:[{ssid,rssi}]}；
config.set{section:"wifi", values:{ssid,password}} 写入后状态里的 ssid / ip 变化。
"""

from __future__ import annotations

import os
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from device import DeviceError, Link  # noqa: E402

PORT = 8899


def run(wire: str) -> None:
    env = dict(os.environ, WIRE=wire, PORT=str(PORT))
    proc = subprocess.Popen(
        [sys.executable, str(ROOT / "tools" / "mock_firmware.py")],
        env=env,
        cwd=str(ROOT),
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    time.sleep(1.2)
    try:
        state: dict = {"dev": {}}
        link = Link(state)
        link.configure(f"127.0.0.1:{PORT}", "", "", "")
        assert link.a1 is not None
        meta = link.a1.probe()
        print(f"[{wire}] probe  wire={link.a1.wire} model={meta.get('model')}")

        info = link.wifi_state()
        print(f"[{wire}] 当前网络  ssid={info['ssid']} ip={info['ip']} ap={info['ap_active']}")
        assert info["ssid"] == "TestHome", info

        nets = link.wifi_scan()
        names = [n.get("ssid") for n in nets]
        print(f"[{wire}] 扫描结果  {names}")
        assert nets and names[0] == "TestHome", nets
        assert all("rssi" in n for n in nets), nets

        res = link.wifi_connect("ChinaNet-8f3a", "password123")
        print(f"[{wire}] 配网结果  {res}")
        assert res["ok"], res
        assert res["ip"] == "192.168.1.88", res

        info2 = link.wifi_state()
        print(f"[{wire}] 配网后    ssid={info2['ssid']} ip={info2['ip']} pwd_set={info2['password_set']}")
        assert info2["ssid"] == "ChinaNet-8f3a"
        assert info2["password_set"] is True

        # 密码非法要在本地就拦住，别发给设备
        blocked = False
        try:
            link.wifi_connect("ChinaNet-8f3a", "short")
        except DeviceError as ex:
            blocked = True
            print(f"[{wire}] 短密码被拦  {ex}")
        assert blocked

        print(f"[{wire}] PASS")
    finally:
        proc.terminate()
        proc.wait(timeout=5)


if __name__ == "__main__":
    fails = 0
    for w in ("json", "msgpack"):
        try:
            run(w)
        except Exception as ex:  # noqa: BLE001
            fails += 1
            print(f"[{w}] FAIL  {type(ex).__name__}: {ex}")
    print("ALL PASS" if not fails else f"{fails} FAILED")
    sys.exit(1 if fails else 0)
