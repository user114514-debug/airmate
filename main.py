"""airmate —— 斐讯悟净 A1 + 悟空 M1 的自写遥控器。

启动逻辑：
- 读 config.json（语言、是否完成首次引导、设备地址）
- 没引导过 → 开屏欢迎 → 选语言（强制）→ 连 A1（可跳过）→ 连 M1（可跳过）→ 开始使用
- 引导过 → 直接进主界面。设置页改语言会整个界面重建，不用重启。

数据来源只有一个：dev.Link 后台轮询设备的真实 status，写进 STATE；
界面只读 STATE，控件动作全部走 Link 下发的真实命令。
"""

from __future__ import annotations

import asyncio
import json
import os
import time
from pathlib import Path

import flet as ft

from device import DeviceClient, DeviceError, Link
from i18n import lang, set_lang, t
from theme import PAGE_BG, stagger_in
from views.history import HistoryView
from views.home import HomeView
from views.m1 import M1View
from views.onboarding import OnboardingView
from views.settings import SettingsView

def _cfg_dir() -> Path:
    """配置必须写到真正可写的目录。

    桌面上就是 main.py 旁边；打包成 APK 后 __file__ 落在只读的 app 包里，
    往那儿写会静默失败（语言、设备地址、引导状态每次重启全丢），
    所以移动端优先用 Flet 注入的可写目录。
    """
    for env in ("FLET_APP_STORAGE_DATA", "FLET_APP_STORAGE_TEMP"):
        p = os.getenv(env)
        if p:
            try:
                d = Path(p)
                d.mkdir(parents=True, exist_ok=True)
                return d
            except Exception:
                continue
    return Path(__file__).parent


CFG_PATH = _cfg_dir() / "config.json"

# 界面显示用的单一真源。真实值由 Link 轮询回填；没连上时 online=False 走空态。
STATE = {
    "pm25": 0.0,
    "aqi": 0,
    "power": False,
    "mode": "manual",
    "speed": 0,
    "hw_speed": 0,           # 设备上报的实际风速（百分比）
    "fan_state": "off",
    "last_manual_speed": 60,
    "filter_percent": 0,
    "filter_hours": 0,
    "filter_life_hours": 4320,
    "filter_due": False,
    "online": False,         # A1 在线
    "a1_online": False,
    "m1_online": False,      # M1 直连在线
    "m1_ready": False,       # A1 有有效数据源（决定 AQI 可读 + 自动模式可用）
    "demo_mode": False,      # 没有真机时看界面用，默认关且不持久化
    "link_m1": True,
    "num_style": "tween",    # tween 平滑 / odometer 逐位 / none 直接跳
    # 灯环（真实值由 status 回填）
    "led_on": False,
    "led_always_on": False,
    "led_visible": False,
    "led_effect": 0,         # 固件 effect 0–5
    "led_color": "#FFFFFF",
    "led_brightness": 0,
    "led_speed": 5,
    "child_lock": False,
    "night": False,
    # 设备身份
    "a1_name": "",
    "a1_version": "",
    "a1_ip": "",
    # 猛抽模式：30 分钟 100%，到点回原风速
    "boost": False,
    "boost_left": 0,
    "boost_prev_speed": 0,
    "last_update": 0.0,
    # 设备侧状态
    "dev": {
        "a1": {"host": "", "ok": False, "err": "", "err_ts": 0.0, "st": {}, "pending": {}, "ts": 0.0},
        "m1": {"host": "", "ok": False, "err": "", "err_ts": 0.0, "st": {}, "ts": 0.0},
    },
    "m1": {},
    # 引导
    "lang": "zh",
    "onb_step": 0,
    "onb_a1": "idle",
    "onb_m1": "idle",
    "ui_gen": 1,
}

# Material 3 fade through 时长（毫秒）
T_OUT = 90
T_IN = 210

LINK = Link(STATE)


def load_cfg() -> dict:
    try:
        return json.loads(CFG_PATH.read_text("utf-8"))
    except Exception:
        return {}


def save_cfg(cfg: dict):
    try:
        CFG_PATH.write_text(
            json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8"
        )
    except Exception:
        pass


def main(page: ft.Page):
    page.title = "airmate"
    page.bgcolor = PAGE_BG
    page.padding = 0
    page.theme_mode = ft.ThemeMode.LIGHT
    try:
        # 手机上窗口就是整块屏，硬设 400×840 会被系统忽略或压成一条
        _plat = str(getattr(page, "platform", "")).lower()
        if "android" not in _plat and "ios" not in _plat:
            page.window.width = 400
            page.window.height = 840
    except Exception:
        pass

    cfg = load_cfg()
    if cfg.get("lang"):
        set_lang(cfg["lang"])
    STATE["lang"] = lang()
    STATE["last_update"] = 0.0

    def apply_conn():
        """真实连接状态 → 界面看到的 online / m1_ready / m1_online。

        只写布尔，不碰界面；Link 线程每次轮询后都会调一次。
        """
        dev = STATE.setdefault("dev", {})
        demo = bool(STATE.get("demo_mode"))
        a1 = dev.setdefault("a1", {})
        m1 = dev.setdefault("m1", {})
        a1_ok = bool(a1.get("ok"))
        m1_ok = bool(m1.get("ok"))
        STATE["a1_online"] = bool(demo or a1_ok)
        STATE["m1_online"] = bool(demo or m1_ok)
        STATE["online"] = STATE["a1_online"]
        st = a1.get("st") or {}
        sens = st.get("sensors") or {}
        has_sensor = bool(sens.get("valid")) and isinstance(
            sens.get("pm25"), (int, float)
        )
        STATE["m1_ready"] = bool(demo or (a1_ok and has_sensor))
        if not STATE["m1_ready"]:
            STATE["mode"] = "manual"

    STATE["sync_conn"] = apply_conn
    apply_conn()

    # 设备地址：填过的优先，没填过就留空 → 界面走"还没填设备地址"，不顶着一条红字报错
    a1_host = cfg.get("a1_host") or ""
    m1_host = cfg.get("m1_host") or ""
    LINK.configure(a1_host, cfg.get("a1_pw", ""), m1_host, cfg.get("m1_pw", ""))
    STATE["dev"]["a1"]["host"] = a1_host
    STATE["dev"]["m1"]["host"] = m1_host
    LINK.start()

    root = ft.Container(expand=True)
    page.add(root)

    # 盖在整页之上的一层：设置页里的联动面板这类子页挂这里。
    # 用 Stack 而不是 page.overlay，子页的 expand 才有确定的父级尺寸。
    sheet_host = ft.Container(expand=True, visible=False)

    def set_root(content):
        root.content = ft.Stack(
            expand=True, fit=ft.StackFit.EXPAND, controls=[content, sheet_host]
        )

    def open_sheet(control):
        sheet_host.content = control
        sheet_host.visible = True
        try:
            page.update()
        except Exception:
            pass

    def close_sheet():
        sheet_host.content = None
        sheet_host.visible = False
        try:
            page.update()
        except Exception:
            pass
        STATE["ui_gen"] = STATE.get("ui_gen", 0) + 1

    def save_hosts(a1: str, a1_pw: str, m1: str, m1_pw: str):
        cfg["a1_host"] = a1.strip()
        cfg["a1_pw"] = a1_pw
        cfg["m1_host"] = m1.strip()
        cfg["m1_pw"] = m1_pw
        save_cfg(cfg)
        LINK.configure(cfg["a1_host"], a1_pw, m1.strip(), m1_pw)

    def patch_host(which: str, host: str):
        """只改一台设备的地址：另一台的地址与两台的密码都保持原样。"""
        a1 = cfg.get("a1_host", "")
        m1 = cfg.get("m1_host", "")
        if which == "a1":
            a1 = host
        else:
            m1 = host
        save_hosts(a1, cfg.get("a1_pw", ""), m1, cfg.get("m1_pw", ""))

    def probe(kind: str) -> str:
        """同步探一次设备，返回空串表示成功，否则返回中文失败原因。"""
        host = (
            cfg.get("a1_host", "") if kind == "a1" else cfg.get("m1_host", "")
        ).strip()
        if not host:
            return t("pair_no_host")
        try:
            # 允许填 "192.168.0.1:8080"，端口要拆出来，否则会拼成非法 URL
            h, port = Link._split_host(host)
            client = DeviceClient(
                h, port, cfg.get("a1_pw", "") if kind == "a1" else cfg.get("m1_pw", "")
            )
            client.probe()
            return ""
        except DeviceError as e:
            return e.message
        except Exception:
            return t("ob_failed")

    def demo_seed():
        """把 STATE 灌成一台完整的演示假设备。

        只在打开演示模式那一刻调一次；之后动态量（PM2.5 / 风速 / 滤芯寿命）由
        HomeView 的演示循环自己推进。设备真值在演示模式下会被 Link 跳过，
        所以这份状态不会被真机覆盖。
        """
        S = STATE
        S["pm25"] = 24.0
        S["aqi"] = 31
        S["power"] = True
        S["fan_state"] = "on"
        S["mode"] = "auto"          # 开局落在自动，方便看风速跟着 AQI 走
        S["speed"] = 60
        S["last_manual_speed"] = 60
        S["hw_speed"] = 30
        S["filter_percent"] = 78
        S["filter_hours"] = 320
        S["filter_life_hours"] = 4320
        S["filter_due"] = False
        S["led_on"] = True
        S["led_visible"] = True
        S["led_always_on"] = True
        S["led_effect"] = 0
        S["led_color"] = "#2FD1B8"
        S["led_brightness"] = 78       # 界面里的 0–100（固件原生 0–255 已在投影时换算）
        S["led_speed"] = 5
        S["child_lock"] = False
        S["night"] = False
        S["a1_name"] = "A1-Demo"
        S["a1_version"] = "0.9.27-community"
        S["a1_ip"] = "192.168.0.1"
        S["m1"] = {
            "pm25": 24.0,
            "hcho": 0.021,
            "co2": 612.0,
            "temp": 26.4,
            "humidity": 55.0,
            "pressure": 1008.2,
            "sensor_valid": True,
            "ts": time.time(),
        }
        S["demo_t0"] = time.time()      # 滤芯按演示时长缓慢下降
        S["last_update"] = time.time()
        apply_conn()

    STATE["link"] = LINK
    STATE["save_hosts"] = save_hosts
    STATE["patch_host"] = patch_host
    STATE["probe"] = probe
    STATE["apply_conn"] = apply_conn
    STATE["demo_seed"] = demo_seed
    STATE["open_sheet"] = open_sheet
    STATE["close_sheet"] = close_sheet

    # ---------- 主界面 ----------
    def build_main():
        home = HomeView(page, STATE)
        views = [
            home,
            M1View(page, STATE),
            HistoryView(page, STATE),
            SettingsView(page, STATE),
        ]
        panels = [ft.Container(content=v, expand=True) for v in views]

        start_idx = int(STATE.get("nav_idx", 0) or 0)
        if start_idx < 0 or start_idx >= len(panels):
            start_idx = 0

        holder = ft.Container(
            expand=True,
            padding=ft.Padding.only(left=16, right=16, top=14, bottom=0),
            content=panels[start_idx],
        )

        nav_state = {"idx": start_idx, "busy": False}
        nav = None

        async def switch_to(idx: int):
            nonlocal nav
            if nav_state["busy"] or idx == nav_state["idx"]:
                return
            nav_state["busy"] = True
            old = panels[nav_state["idx"]]
            new = panels[idx]

            # 1) 新页先就位，透明 + 缩到 0.92，但这一帧不能有动画
            new.opacity = 0
            new.scale = 0.92
            new.animate_opacity = None
            new.animate_scale = None

            # 2) 旧页挂上出场动画（90ms）
            old.animate_opacity = ft.Animation(T_OUT, ft.AnimationCurve.EASE_IN)
            old.animate_scale = ft.Animation(T_OUT, ft.AnimationCurve.EASE_IN)

            holder.content = ft.Stack([old, new], expand=True, fit=ft.StackFit.EXPAND)
            page.update()
            await asyncio.sleep(0.02)

            # 3) 旧页淡出 + 缩小
            old.opacity = 0
            old.scale = 0.92
            page.update()
            await asyncio.sleep(T_OUT / 1000)

            # 4) 新页淡入 + 放大回 100%（210ms）
            new.animate_opacity = ft.Animation(T_IN, ft.AnimationCurve.EASE_OUT)
            new.animate_scale = ft.Animation(T_IN, ft.AnimationCurve.EASE_OUT)
            new.opacity = 1
            new.scale = 1
            page.update()
            await asyncio.sleep((T_IN + 40) / 1000)

            # 5) 收尾：只留新页，把临时动画属性清干净
            holder.content = new
            old.opacity = 1
            old.scale = 1
            old.animate_opacity = None
            old.animate_scale = None
            new.animate_opacity = None
            new.animate_scale = None
            nav_state["idx"] = idx
            STATE["nav_idx"] = idx
            nav_state["busy"] = False
            if nav is not None:
                nav.selected_index = idx
            page.update()

            # 每页第一次进来，顶层卡片错峰淡入上浮（之后再进来只走页面 fade through）
            seen = STATE.setdefault("staggered_pages", set())
            if idx not in seen:
                seen.add(idx)
                kids = getattr(views[idx], "controls", None)
                if isinstance(kids, list) and 0 < len(kids) <= 8:
                    stagger_in(page, list(kids))

        async def on_nav(e):
            await switch_to(e.control.selected_index)

        nav = ft.NavigationBar(
            selected_index=nav_state["idx"],
            on_change=on_nav,
            bgcolor="#FFFFFF",
            indicator_color="#DCF0E4",
            destinations=[
                ft.NavigationBarDestination(icon=ft.Icons.AIR, label=t("nav_a1")),
                ft.NavigationBarDestination(icon=ft.Icons.SENSORS, label=t("nav_m1")),
                ft.NavigationBarDestination(
                    icon=ft.Icons.SHOW_CHART, label=t("nav_history")
                ),
                ft.NavigationBarDestination(
                    icon=ft.Icons.SETTINGS, label=t("nav_settings")
                ),
            ],
        )

        # 让 A1 页里的卡能直接把底部导航切到别的 Tab（AQI 卡整卡可点 → 历史）
        STATE["goto"] = lambda i: page.run_task(switch_to, i)
        STATE["rebuild"] = rebuild

        set_root(ft.Column([holder, nav], expand=True, spacing=0))
        page.update()
        # 首页的入场动画由 HomeView 自己负责（三卡错峰 + 数值滚动），先登记掉
        STATE.setdefault("staggered_pages", set()).add(start_idx)
        page.run_task(home.play_intro)

    # ---------- 引导 ----------
    def build_onboarding():
        STATE["rebuild"] = rebuild
        set_root(OnboardingView(page, STATE, on_finish))
        # 开屏交棒过来时这里没有别的地方会 update：不补这一次，界面会停在白的
        try:
            page.update()
        except Exception:
            pass

    def on_finish(result: dict):
        cfg.update({"lang": lang(), "onboarded": True})
        save_cfg(cfg)
        STATE["onb_step"] = 0
        apply_conn()
        rebuild()

    # ---------- 重建（切语言 / 演示模式 / 完成引导）----------
    boot = {"splash_done": False}

    def rebuild():
        STATE["ui_gen"] = STATE.get("ui_gen", 1) + 1
        STATE["lang"] = lang()
        apply_conn()
        # 语言改了就存盘，下次开还是这个语言
        if cfg.get("lang") != lang():
            cfg["lang"] = lang()
            save_cfg(cfg)
        root.content = None
        try:
            page.update()
        except Exception:
            pass
        target = build_main if cfg.get("onboarded") else build_onboarding
        if not boot["splash_done"]:
            # 只在启动那一刻放一次开屏；切语言、开关演示模式这种重建不再重播
            boot["splash_done"] = True
            show_splash(target)
            return
        target()
        try:
            page.update()
        except Exception:
            pass

    def show_splash(then):
        from views.splash import SplashView

        splash = SplashView(page, on_done=then)
        set_root(splash)
        page.run_task(splash.play)

    rebuild()


ft.run(main)
