"""主页：三张卡（AQI / 主控 / 滤芯）+ 入场动画 + 数值 count-up。"""

from __future__ import annotations

import asyncio
import time

import flet as ft

from aqi import pm25_to_aqi
from i18n import level_text, t
from theme import (
    CARD_BG,
    CARD_RADIUS,
    PAGE_BG,
    SHADOW_SOFT,
    T_BASE,
    T_FAST,
    TEXT_MAIN,
    TEXT_SUB,
    level_color,
)


async def count_up(page: ft.Page, target: float, apply, duration: float = 0.7, fps: int = 60):
    """把某个数从 0 滚到 target，apply 负责把中间值写进控件。"""
    steps = max(1, int(duration * fps))
    for i in range(steps + 1):
        t = i / steps
        eased = 1 - (1 - t) ** 3
        apply(target * eased)
        page.update()
        await asyncio.sleep(1 / fps)


async def swap_text(page: ft.Page, ctrl: ft.Text, new_value: str, dy: float = 0.45):
    """Material 3 的内容替换：旧文字淡出并上移，新文字从下方淡入。

    出场 90ms / 入场 210ms，曲线 EASE_IN → EASE_OUT，跟 fade through 同一套节奏。
    M3 里状态文字、数值标签的切换就是这么做的，不是硬切。
    """
    ctrl.animate_opacity = ft.Animation(90, ft.AnimationCurve.EASE_IN)
    ctrl.animate_offset = ft.Animation(90, ft.AnimationCurve.EASE_IN)
    ctrl.opacity = 0
    ctrl.offset = ft.Offset(0, -dy)
    page.update()
    await asyncio.sleep(0.09)

    ctrl.value = new_value
    ctrl.offset = ft.Offset(0, dy)
    ctrl.animate_opacity = ft.Animation(210, ft.AnimationCurve.EASE_OUT)
    ctrl.animate_offset = ft.Animation(210, ft.AnimationCurve.EASE_OUT)
    ctrl.opacity = 1
    ctrl.offset = ft.Offset(0, 0)
    page.update()
    await asyncio.sleep(0.24)


async def tween_number(page: ft.Page, ctrl: ft.Text, start: float, target: float, fmt, duration: float = 0.5, fps: int = 60):
    """连续数值变化：从 start 平滑滚到 target。

    传感器读数一直在变，这种要用插值滚动，不能用淡入淡出——否则每 5 秒闪一次。
    """
    if abs(target - start) < 1e-9:
        ctrl.value = fmt(target)
        page.update()
        return
    steps = max(1, int(duration * fps))
    for i in range(steps + 1):
        t = i / steps
        eased = 1 - (1 - t) ** 3
        ctrl.value = fmt(start + (target - start) * eased)
        page.update()
        await asyncio.sleep(1 / fps)


class Odometer(ft.Row):
    """逐位滚动的数字：每位一个裁切窗口，值变了那一位就上滚一格。

    给 AQI 这种大数字用，观感接近里程表 / Android 时钟。
    """

    LINE_FACTOR = 1.34

    def __init__(self, size=64, color=TEXT_MAIN, weight=ft.FontWeight.W_700, value="0", spacing=1, slot_width=None):
        super().__init__(spacing=spacing, alignment=ft.MainAxisAlignment.CENTER)
        self._size = size
        self._color = color
        self._weight = weight
        self._slot_width = slot_width
        self._line = round(size * self.LINE_FACTOR)
        self._text = str(value)
        self._slots: list[ft.Container] = []
        self._build(self._text)

    def _ch(self, ch: str) -> ft.Text:
        return ft.Text(ch, size=self._size, color=self._color, weight=self._weight)

    def _build(self, text: str):
        self._text = str(text)
        self._slots = [
            ft.Container(alignment=ft.Alignment.CENTER, content=self._ch(ch))
            for ch in self._text
        ]
        self.controls = self._slots

    async def roll_to(self, text: str, page: ft.Page, duration: int = 260):
        text = str(text)
        if text == self._text:
            return
        if len(text) != len(self._text):
            self._build(text)
            page.update()
            return

        jobs = []
        for slot, old, new in zip(self._slots, self._text, text):
            if old == new:
                continue
            jobs.append(swap_text(page, slot.content, new, dy=0.3))
        if not jobs:
            self._text = text
            return
        await asyncio.gather(*jobs)
        self._text = text


class MiniClock(ft.Row):
    """倒计时用的时钟数字：分、秒各一段，变化的那个自己上滑淡出、新值从下滑入。

    不用裁切窗口那种里程表方案——1.0.1 里裁剪对溢出的子控件不可靠，会露出半行。
    """

    def __init__(self, size=15, color=TEXT_MAIN, weight=ft.FontWeight.W_600):
        super().__init__(
            spacing=0,
            alignment=ft.MainAxisAlignment.START,
            vertical_alignment=ft.CrossAxisAlignment.CENTER,
        )
        self.mm = ft.Text("00", size=size, color=color, weight=weight)
        self.ss = ft.Text("00", size=size, color=color, weight=weight)
        self.colon = ft.Text(":", size=size, color=color, weight=weight)
        self.controls = [self.mm, self.colon, self.ss]

    async def set(self, mm: str, ss: str, page: ft.Page):
        jobs = []
        if self.mm.value != mm:
            jobs.append(swap_text(page, self.mm, mm, dy=0.25))
        if self.ss.value != ss:
            jobs.append(swap_text(page, self.ss, ss, dy=0.25))
        if jobs:
            await asyncio.gather(*jobs)


def card(content, delay_index: int = 0):
    """统一卡片外壳：色调分层 + 极轻阴影（M3 风格，不用国内厂商重阴影）。"""
    c = ft.Container(
        bgcolor=CARD_BG,
        border_radius=CARD_RADIUS,
        padding=20,
        shadow=[SHADOW_SOFT],
        content=content,
        opacity=0,
        offset=ft.Offset(0, 0.10),
        animate_opacity=ft.Animation(T_BASE, curve=ft.AnimationCurve.EASE_IN_OUT_CUBIC),
        animate_offset=ft.Animation(T_BASE, curve=ft.AnimationCurve.EASE_IN_OUT_CUBIC),
    )
    c.data = delay_index
    return c


GREEN = "#1F8A5B"

# 固件里灯环的能力：RGB 全彩（原生亮度 0–255）+ 常亮 + 默认灯效
# 官方文档：空气质量灯光 / 呼吸与彩虹跑马灯（速度 1–10 档，默认 5）/ 分段灯带 / 自定义颜色量程
LED_COLORS = [
    ("#00C8B4", "c_cyan"), ("#2ECC71", "c_green"), ("#F5C542", "c_yellow"), ("#FF8A3D", "c_orange"),
    ("#E5484D", "c_red"), ("#8E6CF0", "c_purple"), ("#F2F4F8", "c_white"),
]

# 灯环效果在固件里是 6 档（light_effect.select 只收 effect 0–5）。
# 官方文档能对上的前四类：空气质量 / 固定色 / 呼吸 / 彩虹跑马灯 —— 映射 0/1/2/3，
# 剩下两档不猜名字，用「下一个」（light_effect.next）遍历。
EFFECTS = [
    ("eff_aqi", 0), ("eff_fixed", 1), ("eff_breath", 2), ("eff_rainbow", 3),
]

# 灯环是发光体，用饱和亮色，不用卡片上的深色文字色
AQI_LED = ["#2ECC71", "#F5C542", "#FF8A3D", "#E5484D", "#8E6CF0", "#8C2F39"]


def aqi_led_color(aqi: int) -> str:
    from theme import LEVELS

    for i, (limit, *_rest) in enumerate(LEVELS):
        if aqi <= limit:
            return AQI_LED[i]
    return AQI_LED[-1]


class Chip(ft.Container):
    def __init__(self, text: str, value, on_pick, selected: bool = False):
        super().__init__(
            border_radius=999,
            padding=ft.Padding.symmetric(horizontal=13, vertical=7),
            animate=ft.Animation(150, ft.AnimationCurve.EASE_OUT),
            on_click=lambda e: on_pick(value),
        )
        self.value = value
        self.label = ft.Text(text, size=12, weight=ft.FontWeight.W_600)
        self.content = self.label
        self.set_on(selected)

    def set_on(self, on: bool):
        self.bgcolor = GREEN if on else "#EEF0F5"
        self.label.color = "#FFFFFF" if on else "#5A6170"


class ChipGroup(ft.Row):
    """一排可换的 chip，单选。M3 filter chip 的观感。"""

    def __init__(self, options, selected, on_pick):
        super().__init__(wrap=True, spacing=8, run_spacing=8)
        self.value = selected
        self._on_pick = on_pick
        self.chips = [Chip(t, v, self._pick, v == selected) for t, v in options]
        self.controls = self.chips

    def _pick(self, value):
        if self.value == value:
            return
        self.value = value
        for c in self.chips:
            c.set_on(c.value == value)
        self._on_pick(value)


class ColorDots(ft.Row):
    """灯环颜色：七个实心圆点，选中的那个外面套一圈绿环。"""

    def __init__(self, selected, on_pick):
        super().__init__(spacing=8, wrap=True, run_spacing=8)
        self.value = selected
        self._on_pick = on_pick
        self._outers = []
        for color, name in LED_COLORS:
            inner = ft.Container(border_radius=999, bgcolor=color, tooltip=t(name))
            outer = ft.Container(
                width=34, height=34, border_radius=999, padding=3,
                bgcolor=GREEN if color == selected else "#FFFFFF",
                animate=ft.Animation(150, ft.AnimationCurve.EASE_OUT),
                shadow=[SHADOW_SOFT],
                content=inner,
                on_click=lambda e, c=color: self._pick(c),
            )
            outer.data = color
            self._outers.append(outer)
            self.controls.append(outer)

    def _pick(self, color):
        self.value = color
        for o in self._outers:
            o.bgcolor = GREEN if o.data == color else "#FFFFFF"
        self._on_pick(color)


class HomeView(ft.Column):
    def __init__(self, page: ft.Page, state: dict):
        super().__init__(spacing=14, scroll=ft.ScrollMode.AUTO, expand=True)
        self.page_ref = page
        self.state = state
        self.gen = state.get("ui_gen", 0)   # 换语言/重建界面时旧循环自己退出
        if not state.get("m1_ready", True):
            state["mode"] = "manual"

        pm = state["pm25"]
        aqi = pm25_to_aqi(pm)
        state["aqi"] = aqi
        name, fg, bg = level_color(aqi)

        # ---------- 1. AQI 大卡 ----------
        self.aqi_num = ft.Text("0", size=64, weight=ft.FontWeight.W_700, color=TEXT_MAIN)
        self.aqi_odo = Odometer(size=64, value="0")
        self.aqi_holder = ft.Container(content=self.aqi_num)
        self.level_chip_text = ft.Text(level_text(name), size=13, weight=ft.FontWeight.W_600, color=fg)
        self.level_chip = ft.Container(
            content=self.level_chip_text,
            bgcolor=bg,
            border_radius=999,
            padding=ft.Padding.symmetric(horizontal=12, vertical=6),
            animate=ft.Animation(320, ft.AnimationCurve.EASE_IN_OUT_CUBIC),
        )
        self._level_name = name
        self.pm_line = ft.Text(f"PM2.5  0 μg/m³", size=13, color=TEXT_SUB)
        self.updated_text = ft.Text(t("just_now"), size=12, color=TEXT_SUB)

        demo_banner = (
            ft.Container(
                bgcolor="#FFF6E0",
                border_radius=10,
                padding=ft.Padding.symmetric(horizontal=10, vertical=6),
                margin=ft.Margin.only(top=6),
                content=ft.Row(
                    spacing=6,
                    vertical_alignment=ft.CrossAxisAlignment.CENTER,
                    controls=[
                        ft.Icon(ft.Icons.SCIENCE, size=13, color="#8A6D1F"),
                        ft.Text(t("demo_badge"), size=11, color="#8A6D1F"),
                    ],
                ),
            )
            if state.get("demo_mode", False)
            else ft.Container(height=0)
        )

        aqi_card = card(
            ft.Column(
                spacing=6,
                controls=[
                    ft.Row(
                        alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                        controls=[
                            ft.Text(t("air_quality"), size=13, color=TEXT_SUB),
                            self.level_chip,
                        ],
                    ),
                    self.aqi_holder,
                    self.pm_line,
                    demo_banner,
                    ft.Row(
                        spacing=6,
                        vertical_alignment=ft.CrossAxisAlignment.CENTER,
                        controls=[
                            ft.Icon(ft.Icons.SENSORS, size=14, color=TEXT_SUB),
                            ft.Text("M1 ·", size=12, color=TEXT_SUB),
                            self.updated_text,
                            ft.Container(expand=True),
                            ft.Icon(ft.Icons.CHEVRON_RIGHT, size=16, color=TEXT_SUB),
                        ],
                    ),
                ],
            )
        )
        aqi_card.on_click = self._goto_history

        # ---------- 2. 主控卡 ----------
        self.power_icon = ft.Icon(ft.Icons.POWER_SETTINGS_NEW, size=32, color="#FFFFFF")
        self.power_ring = ft.Container(
            width=76,
            height=76,
            border_radius=999,
            bgcolor="#1F8A5B",
            alignment=ft.Alignment.CENTER,
            shadow=[
                ft.BoxShadow(
                    blur_radius=18, color="#331F8A5B", offset=ft.Offset(0, 6)
                )
            ],
            content=self.power_icon,
            animate=ft.Animation(T_FAST, curve=ft.AnimationCurve.EASE_IN_OUT_CUBIC),
            on_click=self._toggle_power,
        )

        self.speed_text = ft.Text("0%", size=22, weight=ft.FontWeight.W_600, color=TEXT_MAIN)
        self.speed_slider = ft.Slider(
            min=0,
            max=100,
            divisions=100,
            value=0,
            active_color="#1F8A5B",
            disabled=(state.get("mode", "auto") == "auto"),
            on_change=self._on_speed_change,
        )
        self.auto_hint = ft.Text(
            t("hint_auto")
            if state.get("m1_ready", True) and state.get("mode", "auto") == "auto"
            else t("hint_manual", n=state.get("last_manual_speed", 60)),
            size=12,
            color=TEXT_SUB,
        )

        # 在线状态点：掉线变红，在线绿点呼吸
        self.online_dot = ft.Container(
            width=8,
            height=8,
            border_radius=999,
            bgcolor="#2ECC71",
            animate=ft.Animation(500, ft.AnimationCurve.EASE_IN_OUT_CUBIC),
        )
        self.online_text = ft.Text(t("online"), size=11, color=TEXT_SUB)

        # 猛抽模式：一键 100% + 30 分钟，到点回原风速
        self.boost_icon = ft.Icon(
            ft.Icons.LOCAL_FIRE_DEPARTMENT, size=16, color="#E5484D"
        )
        self.boost_label = ft.Text(
            t("boost_30"), size=12, weight=ft.FontWeight.W_600, color="#C2410C"
        )
        self.boost_btn = ft.Container(
            border_radius=999,
            padding=ft.Padding.symmetric(horizontal=16, vertical=9),
            bgcolor="#FFF1E8",
            animate=ft.Animation(200, ft.AnimationCurve.EASE_OUT),
            on_click=self._toggle_boost,
            content=ft.Row(
                spacing=6,
                alignment=ft.MainAxisAlignment.CENTER,
                vertical_alignment=ft.CrossAxisAlignment.CENTER,
                controls=[self.boost_icon, self.boost_label],
            ),
        )

        self.seg_auto = ft.Segment(
            value="auto",
            label=ft.Text(t("auto")),
            disabled=not state.get("m1_ready", True),
        )
        if not state.get("m1_ready", True):
            state["mode"] = "manual"
        self.mode_seg = ft.SegmentedButton(
            selected=[state.get("mode", "auto")],
            segments=[
                self.seg_auto,
                ft.Segment(value="manual", label=ft.Text(t("manual"))),
            ],
            on_change=self._on_mode_change,
        )
        self._m1_last = state.get("m1_ready", True)
        self._no_data = not state.get("m1_ready", True)
        # 真值推送用的上一帧快照
        self._power_last = bool(state.get("power"))
        self._mode_last = state.get("mode", "manual")
        self._speed_ts = 0.0
        self._bright_ts = 0.0
        self._pm_last = float(state.get("pm25") or 0.0)
        # AQI 的插值起点只能取自界面侧：STATE 里的 aqi 是后台线程写好的终值，
        # 拿它当起点会让插值退化成原地不动（数字硬跳）
        self._aqi_last = int(state.get("aqi") or 0)
        self._filter_last = int(state.get("filter_percent") or 0)
        self._painted_speed = -1

        self.card_power = card(
            ft.Column(
                spacing=14,
                controls=[
                    ft.Row(
                        alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                        vertical_alignment=ft.CrossAxisAlignment.CENTER,
                        controls=[
                            ft.Text(t("main_control"), size=13, color=TEXT_SUB),
                            ft.Row(
                                spacing=6,
                                vertical_alignment=ft.CrossAxisAlignment.CENTER,
                                controls=[self.online_dot, self.online_text],
                            ),
                        ],
                    ),
                    ft.Row(
                        alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                        vertical_alignment=ft.CrossAxisAlignment.CENTER,
                        controls=[
                            self.power_ring,
                            ft.Column(
                                spacing=2,
                                horizontal_alignment=ft.CrossAxisAlignment.END,
                                controls=[
                                    self.speed_text,
                                    ft.Text(t("current_speed"), size=12, color=TEXT_SUB),
                                ],
                            ),
                        ],
                    ),
                    self.mode_seg,
                    self.speed_slider,
                    self.auto_hint,
                    ft.Row(
                        alignment=ft.MainAxisAlignment.CENTER,
                        controls=[self.boost_btn],
                    ),
                ],
            )
        )

        # ---------- 3. 滤芯卡 ----------
        self.filter_pct = ft.Text("0%", size=18, weight=ft.FontWeight.W_600, color=TEXT_MAIN)
        self.filter_ring = ft.ProgressRing(
            value=0, width=64, height=64, stroke_width=7, color="#1F8A5B", bgcolor="#E9EBF1"
        )
        self.filter_hours = ft.Text(t("filter_hours_short", n=0), size=12, color=TEXT_SUB)
        self.filter_warn = ft.Container(
            visible=False,
            bgcolor="#FFF6D9",
            border_radius=12,
            padding=ft.Padding.symmetric(horizontal=12, vertical=9),
            content=ft.Row(
                spacing=8,
                vertical_alignment=ft.CrossAxisAlignment.CENTER,
                controls=[
                    ft.Icon(ft.Icons.WARNING_AMBER_ROUNDED, size=16, color="#8D6E00"),
                    ft.Text(t("filter_warn"), size=12, color="#8D6E00"),
                ],
            ),
        )

        self.card_filter = card(
            ft.Column(
                spacing=14,
                controls=[
                    ft.Text(t("filter"), size=13, color=TEXT_SUB),
                    ft.Row(
                        vertical_alignment=ft.CrossAxisAlignment.CENTER,
                        spacing=16,
                        controls=[
                            ft.Stack(
                                width=64,
                                height=64,
                                controls=[
                                    self.filter_ring,
                                    ft.Container(
                                        alignment=ft.Alignment.CENTER,
                                        content=self.filter_pct,
                                    ),
                                ],
                            ),
                            ft.Column(
                                spacing=4,
                                expand=True,
                                controls=[
                                    ft.Text(t("filter_remain"), size=13, color=TEXT_MAIN),
                                    self.filter_hours,
                                ],
                            ),
                            ft.TextButton(t("reset"), on_click=self._reset_filter),
                        ],
                    ),
                    self.filter_warn,
                ],
            )
        )

        # ---------- 4. 灯环卡（从设置页挪过来）----------
        self.led_preview = ft.Container(
            width=12,
            height=12,
            border_radius=999,
            bgcolor=state.get("led_color", "#00C8B4"),
            animate=ft.Animation(420, ft.AnimationCurve.EASE_IN_OUT_CUBIC),
        )
        self.led_switch = ft.Switch(
            value=state.get("led_on", True),
            active_color=GREEN,
            on_change=self._on_led_toggle,
        )
        self.effect_group = ChipGroup(
            [(t(k), v) for k, v in EFFECTS], state.get("led_effect", "aqi"), self._on_effect
        )
        self.color_dots = ColorDots(state.get("led_color", "#00C8B4"), self._on_color)
        self.color_row = ft.Column(
            spacing=8,
            visible=False,
            controls=[ft.Text(t("color"), size=11, color=TEXT_SUB), self.color_dots],
        )
        self.bright_text = ft.Text("70%", size=12, color=TEXT_MAIN)
        self.bright_slider = ft.Slider(
            min=0, max=100, divisions=100, value=70, active_color=GREEN,
            on_change=self._on_bright,
        )
        self.led_speed_text = ft.Text(t("gear", n=5), size=12, color=TEXT_MAIN)
        self.led_speed_slider = ft.Slider(
            min=1, max=10, divisions=9, value=5, active_color=GREEN,
            on_change=self._on_led_speed,
        )
        self.led_speed_row = ft.Column(
            spacing=2,
            visible=False,
            controls=[
                ft.Row(
                    alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                    controls=[
                        ft.Text(t("change_speed"), size=11, color=TEXT_SUB),
                        self.led_speed_text,
                    ],
                ),
                self.led_speed_slider,
            ],
        )

        self.card_light = card(
            ft.Column(
                spacing=14,
                controls=[
                    ft.Row(
                        alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                        vertical_alignment=ft.CrossAxisAlignment.CENTER,
                        controls=[
                            ft.Row(
                                spacing=8,
                                vertical_alignment=ft.CrossAxisAlignment.CENTER,
                                controls=[
                                    self.led_preview,
                                    ft.Text(t("light_ring"), size=13, color=TEXT_SUB),
                                ],
                            ),
                            self.led_switch,
                        ],
                    ),
                    self.effect_group,
                    self.color_row,
                    ft.Column(
                        spacing=0,
                        controls=[
                            ft.Row(
                                alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                                controls=[
                                    ft.Text(t("brightness"), size=11, color=TEXT_SUB),
                                    self.bright_text,
                                ],
                            ),
                            self.bright_slider,
                        ],
                    ),
                    self.led_speed_row,
                ],
            )
        )

        # ---------- 5. 定时 · 童锁 · 夜间 ----------
        self.cd_status = ft.Text(t("not_set"), size=12, color=TEXT_SUB)
        self.cd_clock = MiniClock(size=15, color=TEXT_MAIN)
        self.cd_clock.visible = False
        self.count_chips = ChipGroup(
            [
                (t("m30"), 1800), (t("h1"), 3600), (t("h2"), 7200),
                (t("h4"), 14400), (t("cancel"), 0),
            ],
            None,
            self._pick_countdown,
        )
        self.lock_switch = ft.Switch(
            value=state.get("child_lock", False),
            active_color=GREEN,
            on_change=self._on_lock,
        )
        self.night_switch = ft.Switch(
            value=state.get("night", False),
            active_color=GREEN,
            on_change=self._on_night,
        )

        self.card_extra = card(
            ft.Column(
                spacing=12,
                controls=[
                    ft.Text(t("timers_lock_night"), size=13, color=TEXT_SUB),
                    self.count_chips,
                    ft.Row(
                        spacing=8,
                        vertical_alignment=ft.CrossAxisAlignment.CENTER,
                        controls=[
                            ft.Icon(ft.Icons.TIMER_OUTLINED, size=14, color=TEXT_SUB),
                            self.cd_status,
                            self.cd_clock,
                        ],
                    ),
                    ft.Divider(height=1, color="#EEF0F5"),
                    self._switch_row(
                        t("child_lock"), t("child_lock_desc"), self.lock_switch
                    ),
                    self._switch_row(
                        t("night"), t("night_desc"), self.night_switch
                    ),
                ],
            )
        )

        self.card_aqi = aqi_card
        self.cards = [
            aqi_card, self.card_power, self.card_light, self.card_extra, self.card_filter,
        ]

        # ---------- 6. 未连接整页空态：没配对就没有"运行态"，不给半真半假的卡 ----------
        self.offline_panel = self._build_offline()
        self.controls = list(self.cards) if state.get("online") else [self.offline_panel]
        self._online_last = bool(state.get("online"))
        if not state.get("online"):
            self._no_data = True


    def _switch_row(self, name: str, desc: str, sw: ft.Switch):
        return ft.Row(
            alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
            vertical_alignment=ft.CrossAxisAlignment.CENTER,
            controls=[
                ft.Column(
                    spacing=2,
                    controls=[
                        ft.Text(name, size=14, color=TEXT_MAIN),
                        ft.Text(desc, size=11, color=TEXT_SUB),
                    ],
                ),
                sw,
            ],
        )

    # ---------- 未连接空态 ----------
    def _build_offline(self):
        dev = (self.state.get("dev") or {}).get("a1") or {}
        host = dev.get("host") or ""
        self.offline_host = ft.Text(
            t("pair_host", host=host) if host else t("pair_no_host"),
            size=11,
            color=TEXT_SUB,
            text_align=ft.TextAlign.CENTER,
        )
        self.offline_err = ft.Text(
            dev.get("err") or "", size=11, color="#B3261E", text_align=ft.TextAlign.CENTER
        )
        return ft.Container(
            bgcolor=CARD_BG,
            border_radius=CARD_RADIUS,
            padding=24,
            shadow=[SHADOW_SOFT],
            content=ft.Column(
                spacing=10,
                horizontal_alignment=ft.CrossAxisAlignment.CENTER,
                controls=[
                    ft.Container(
                        width=64,
                        height=64,
                        border_radius=32,
                        bgcolor="#F0F2F6",
                        alignment=ft.Alignment.CENTER,
                        content=ft.Icon(ft.Icons.AIR, size=28, color="#9AA3B0"),
                    ),
                    ft.Container(height=2),
                    ft.Text(
                        t("a1_empty_title"),
                        size=17,
                        weight=ft.FontWeight.W_600,
                        color=TEXT_MAIN,
                    ),
                    ft.Text(
                        t("a1_empty_desc"),
                        size=12,
                        color=TEXT_SUB,
                        text_align=ft.TextAlign.CENTER,
                    ),
                    self.offline_host,
                    self.offline_err,
                    ft.Container(height=6),
                    ft.Container(
                        bgcolor=GREEN,
                        border_radius=999,
                        padding=ft.Padding.symmetric(horizontal=22, vertical=11),
                        on_click=self._goto_pair,
                        content=ft.Text(
                            t("pair_now"),
                            size=13,
                            color="#FFFFFF",
                            weight=ft.FontWeight.W_600,
                        ),
                    ),
                ],
            ),
        )

    def _goto_pair(self, e):
        go = self.state.get("goto")
        if go:
            go(3)

    def _set_online(self, online: bool):
        """A1 掉线 → 整页换成"未连接设备"；重新连上 → 卡片回来，数字等 _poll 推。"""
        self._online_last = online
        self._no_data = not online
        self.controls = list(self.cards) if online else [self.offline_panel]
        for c in self.cards:
            c.opacity = 1 if online else 0
            c.offset = ft.Offset(0, 0)
        try:
            self.page_ref.update()
        except Exception:
            pass

    def _sync_offline_text(self):
        dev = (self.state.get("dev") or {}).get("a1") or {}
        host = dev.get("host") or ""
        want_host = t("pair_host", host=host) if host else t("pair_no_host")
        want_err = dev.get("err") or ""
        changed = False
        if self.offline_host.value != want_host:
            self.offline_host.value = want_host
            changed = True
        if self.offline_err.value != want_err:
            self.offline_err.value = want_err
            changed = True
        return changed

    # ---------- 动画 ----------
    async def play_intro(self):
        gen = self.gen
        # 没连上 A1：不演数，直接空态；三个循环照样跑起来，等设备上线自己接管
        if not self.state.get("online"):
            self._set_online(False)
            self.page_ref.run_task(self._poll)
            self.page_ref.run_task(self._preview_loop)
            self.page_ref.run_task(self._tick_loop)
            return
        # 三卡错峰滑入
        for c in self.cards:
            await asyncio.sleep(0.08)
            # 期间界面被重建（切语言 / 演示模式）：这一轮作废，别再碰旧控件
            if self.state.get("ui_gen", 0) != gen:
                return
            c.opacity = 1
            c.offset = ft.Offset(0, 0)
            self.page_ref.update()
        await asyncio.sleep(0.1)
        if self.state.get("ui_gen", 0) != gen:
            return

        # 一开机就没 M1：不演数，直接进无数据态
        if getattr(self, "_no_data", False):
            sp = int(self.state.get("hw_speed", 0) or 0)
            if self.state.get("mode") == "manual":
                sp = int(self.state.get("speed", 0) or 0)
            self.speed_text.value = f"{sp}%"
            self.speed_slider.value = float(sp)
            self._apply_no_data()
            self.page_ref.run_task(self._poll)
            self.page_ref.run_task(self._preview_loop)
            self.page_ref.run_task(self._tick_loop)
            self._sync_filter_warn()
            return

        pm = self.state["pm25"]
        aqi = self.state["aqi"]
        # 入场动画的目标值必须是设备真实回报的百分比，不能自己算一个
        speed = (
            int(self.state.get("hw_speed", 0) or 0)
            if self.state["mode"] == "auto" and self.state.get("online", True)
            else self.state.get("last_manual_speed", 45)
        )
        pct = self.state["filter_percent"]
        hours = self.state["filter_hours"]

        def apply_aqi2(v):
            self.aqi_num.value = f"{int(round(v))}"
            ratio = (v / aqi) if aqi else 0
            self.pm_line.value = f"PM2.5  {pm * ratio:.0f} μg/m³"

        def apply_speed(v):
            self.speed_text.value = f"{int(round(v))}%"
            self.speed_slider.value = v

        def apply_pct(v):
            self.filter_pct.value = f"{int(round(v))}%"
            self.filter_ring.value = v / 100

        def apply_hours(v):
            self.filter_hours.value = t("filter_hours_short", n=int(round(v)))

        await count_up(self.page_ref, aqi, apply_aqi2, duration=0.75)
        await asyncio.gather(
            count_up(self.page_ref, speed, apply_speed, duration=0.6),
            count_up(self.page_ref, pct, apply_pct, duration=0.7),
            count_up(self.page_ref, hours, apply_hours, duration=0.7),
        )
        self.aqi_num.value = str(aqi)
        self._aqi_last = aqi
        self._sync_holder()
        self.page_ref.update()
        self.page_ref.run_task(self._poll)
        self.page_ref.run_task(self._preview_loop)
        self.page_ref.run_task(self._tick_loop)
        self._sync_filter_warn()

    def _sync_holder(self):
        """按设置里的动效风格，决定 AQI 那个位置用 Text 还是 Odometer。"""
        if getattr(self, "_no_data", False):
            return
        style = self.state.get("num_style", "tween")
        if style == "odometer":
            if self.aqi_holder.content is not self.aqi_odo:
                self.aqi_odo._build(str(self.state["aqi"]))
                self.aqi_holder.content = self.aqi_odo
                self.page_ref.update()
        else:
            if self.aqi_holder.content is not self.aqi_num:
                self.aqi_holder.content = self.aqi_num
                self.page_ref.update()

    # ---------- 数据刷新 ----------
    @staticmethod
    def _mock_hw_speed(aqi: int) -> int:
        """接真机前的占位曲线，模拟固件自动调速的结果（AQI 越高风越大）。

        真机上这个百分比来自 GET /api/v1/status 的风扇档位，不在本地算。
        """
        if aqi <= 50:
            return 30
        if aqi <= 100:
            return 55
        if aqi <= 150:
            return 80
        return 100

    def _speed_shown(self) -> float | None:
        """当前风速文字里的数字；显示的是"关机"这类词时返回 None。"""
        raw = str(self.speed_text.value or "").strip()
        if raw.endswith("%"):
            raw = raw[:-1]
        try:
            return float(raw)
        except ValueError:
            return None

    async def _roll_speed(self, pct: int):
        """风速读数的切换动画，跟空气质量走同一套。

        自动模式下固件每隔几秒自己调一档，用换字的淡换动画会变成
        "数字一直往上顶一下"，很硬。这里跟 AQI 完全一致：
        平滑 = 0.5s 插值滚到新值，逐位 / 关闭按设置走。
        """
        pct = max(0, min(100, int(pct)))
        want = f"{pct}%"
        cur = self._speed_shown()
        style = self.state.get("num_style", "tween")
        if cur is None or style == "none" or abs(cur - pct) < 0.5:
            if str(self.speed_text.value) != want:
                self.speed_text.value = want
                self.page_ref.update()
            return
        await tween_number(
            self.page_ref,
            self.speed_text,
            cur,
            float(pct),
            lambda v: f"{int(round(v))}%",
            duration=0.5,
        )

    async def _apply_hw_speed(self, pct: int):
        """把设备上报的实际风速显示出来。

        自动模式下这是只读的：数字跟着设备走，滑块同步挪位置但仍然锁着，
        App 不发任何转速命令，只负责显示。
        """
        pct = max(0, min(100, int(pct)))
        if pct == self._painted_speed:
            return
        self._painted_speed = pct
        if int(self.speed_slider.value or 0) != pct:
            self.speed_slider.value = float(pct)
        self.page_ref.update()
        await self._roll_speed(pct)

    async def _poll(self):
        """把 device.Link 轮询到的真值推到界面（数据本身在后台线程写 STATE）。

        演示模式仍然在这里造抖动，方便没设备时看动画；真机走 _sync_frame。
        """
        import random

        await asyncio.sleep(0.8)
        while self.state.get("ui_gen", 0) == self.gen:
            await asyncio.sleep(1.2)
            try:
                if not self.state.get("online"):
                    continue
                if self.state.get("demo_mode", False):
                    s = self.state
                    base = float(s.get("pm25") or 24.0)
                    pm = max(3.0, min(380.0, base + random.uniform(-10, 24)))
                    aqi = int(pm25_to_aqi(pm))
                    s["pm25"] = pm
                    s["aqi"] = aqi
                    # 风速：模拟一台按 AQI 自行调档的固件
                    s["hw_speed"] = int(self._mock_hw_speed(aqi))
                    # 滤芯：按演示时长缓慢下降（每小时 2%，最低 5%）
                    elapsed = max(0.0, time.time() - float(s.get("demo_t0") or time.time()))
                    s["filter_percent"] = int(max(5, 78 - elapsed / 3600 * 2))
                    s["filter_hours"] = int(320 + elapsed / 60)
                    # M1：PM2.5 与 AQI 卡同源，其余读数只做轻微漂移
                    m1d = dict(s.get("m1") or {})
                    m1d["pm25"] = round(pm, 1)
                    m1d["co2"] = round(560 + min(180.0, pm * 1.2), 1)
                    m1d["temp"] = round(26.4 + random.uniform(-0.3, 0.3), 1)
                    m1d["humidity"] = round(55.0 + random.uniform(-2, 2), 1)
                    m1d["sensor_valid"] = True
                    m1d["ts"] = time.time()
                    s["m1"] = m1d
                    s["last_update"] = time.time()
                    await self._sync_frame()
                    continue
                await self._sync_frame()
            except Exception:
                pass

    # ---------- 真值 → 控件 ----------
    def _pending(self, key: str) -> bool:
        dev = (self.state.get("dev") or {}).get("a1") or {}
        return key in (dev.get("pending") or {})

    def _send(self, action: str, params=None, pending=None) -> bool:
        """所有控件动作的唯一出口：发真命令给固件，成功只代表"已下发"。

        演示模式下不碰网络，改由 _demo_apply 写进本地那台假设备，
        界面照样有反应，但一条命令都不会发出去。
        """
        if self.state.get("demo_mode"):
            self._demo_apply(action, params or {})
            return True
        link = self.state.get("link")
        if link is None:
            return False
        link.send_a1(action, params, pending)
        return True

    def _demo_apply(self, action: str, params: dict):
        """演示模式用的本地假固件：按官方动作名把命令落到 STATE。

        只处理界面会发的那几个动作，语义对齐 A1 固件；不认识的动作静默忽略。
        """
        s = self.state
        if action == "fan.set":
            if "on" in params:
                s["power"] = bool(params["on"])
                s["fan_state"] = "on" if s["power"] else "off"
            if "speed" in params:
                sp = max(0, min(100, int(params["speed"])))
                s["speed"] = sp
                s["last_manual_speed"] = sp
            if "mode" in params:
                s["mode"] = str(params["mode"])
        elif action == "fan.mode.set":
            s["mode"] = str(params.get("mode") or s.get("mode") or "manual")
        elif action == "fan.mode.toggle":
            s["mode"] = "manual" if s.get("mode") == "auto" else "auto"
        elif action == "light.set":
            if "enabled" in params:
                s["led_on"] = bool(params["enabled"])
            if "always_on" in params:
                s["led_always_on"] = bool(params["always_on"])
            if "brightness" in params:
                s["led_brightness"] = max(0, min(100, int(params["brightness"])))
            col = params.get("color")
            if isinstance(col, dict):
                r, g, b = (int(col.get(k, 0)) & 255 for k in ("r", "g", "b"))
                s["led_color"] = f"#{r:02X}{g:02X}{b:02X}"
        elif action == "light_effect.select":
            if "effect" in params:
                s["led_effect"] = int(params["effect"])
        elif action == "light_effect.next":
            s["led_effect"] = (int(s.get("led_effect") or 0) + 1) % 6
        elif action == "child_lock.set":
            for k in ("enabled", "on", "locked"):
                if k in params:
                    s["child_lock"] = bool(params[k])
        elif action.startswith("night.set"):
            for k in ("enabled", "on", "night", "active"):
                if k in params:
                    s["night"] = bool(params[k])
        elif action == "filter.reset":
            s["filter_percent"] = 100
            s["filter_hours"] = 0
            s["filter_due"] = False

    def _dev_conf(self, key: str) -> dict:
        dev = (self.state.get("dev") or {}).get("a1") or {}
        conf = dev.get(key)
        return conf if isinstance(conf, dict) else {}

    def _send_conf_flip(self, conf_key: str, action: str, value: bool):
        """开关类动作：读设备自己报的结构，只翻布尔键，再把整份写回去。

        字段名不猜——用的就是 /night.get、/light_effect.get 返回的那份键。
        演示模式下没有真实配置结构，直接按 enabled 写进假设备。
        """
        if self.state.get("demo_mode"):
            self._send(action, {"enabled": value})
            return True
        conf = self._dev_conf(conf_key)
        if not conf:
            return False
        params = {k: v for k, v in conf.items() if k != "request_id"}
        keys = [k for k in ("enabled", "on", "active", "night", "always_on") if isinstance(params.get(k), bool)]
        if not keys:
            return False
        for k in keys:
            params[k] = value
        self._send(action, params)
        return True

    def _paint_power(self, on: bool):
        self.power_ring.bgcolor = "#1F8A5B" if on else "#B8BEC9"
        self.power_ring.shadow = [
            ft.BoxShadow(
                blur_radius=18 if on else 6,
                color="#331F8A5B" if on else "#14000000",
                offset=ft.Offset(0, 6 if on else 2),
            )
        ]

    async def _sync_frame(self):
        """STATE 里的真值同步到控件：只推变化的部分，动画不重复播。"""
        s = self.state
        power = bool(s.get("power"))
        if power != self._power_last and not self._pending("power"):
            self._power_last = power
            self._paint_power(power)

        mode = s.get("mode", "manual")
        if mode != self._mode_last:
            self._mode_last = mode
            self.mode_seg.selected = [mode]
            self.speed_slider.disabled = mode == "auto"
            self.auto_hint.value = (
                t("hint_auto")
                if mode == "auto"
                else t("hint_manual", n=int(s.get("speed") or 0))
            )
            self.page_ref.update()

        # 风速：自动模式读设备上报的实际风速，手动模式读设定值。
        # 手指正拖着或命令还没被确认时，不把值抢回来。
        if time.time() - self._speed_ts > 1.5 and not self._pending("speed"):
            sp = int(s.get("hw_speed") or 0) if mode == "auto" else int(s.get("speed") or 0)
            if not power:
                if self.speed_text.value != t("power_off"):
                    await swap_text(self.page_ref, self.speed_text, t("power_off"))
                if int(self.speed_slider.value or 0) != 0:
                    self.speed_slider.value = 0
                    self.page_ref.update()
            else:
                if int(self.speed_slider.value or 0) != sp:
                    self.speed_slider.value = float(sp)
                if self.speed_text.value != f"{sp}%":
                    await self._roll_speed(sp)

        # AQI / PM2.5：只有有效数据源才推，否则整个读数位落空
        if s.get("m1_ready"):
            if getattr(self, "_no_data", False):
                self._apply_data()
            pm = float(s.get("pm25") or 0.0)
            if abs(pm - self._pm_last) >= 1.0:
                await self._apply_reading(pm)
        elif not getattr(self, "_no_data", False):
            self._apply_no_data()

        # 滤芯 / 灯环 / 童锁 / 夜间
        self._sync_aux()

        try:
            self.page_ref.update()
        except Exception:
            pass


    def _sync_aux(self):
        """滤芯 / 灯环 / 童锁 / 夜间：只回填数值和开关状态，是否 update 由调用方决定。"""
        s = self.state
        f = int(s.get("filter_percent") or 0)
        if f != self._filter_last:
            self._filter_last = f
            self.filter_pct.value = f"{f}%"
            self.filter_ring.value = f / 100
            self.filter_hours.value = t(
                "filter_hours_short", n=int(s.get("filter_hours") or 0)
            )
            self._sync_filter_warn()

        led_on = bool(s.get("led_on"))
        if led_on != bool(self.led_switch.value):
            self.led_switch.value = led_on
        br = int(s.get("led_brightness") or 0)
        if time.time() - self._bright_ts > 1.5 and abs(
            br - int(self.bright_slider.value or 0)
        ) >= 1:
            self.bright_slider.value = float(br)
            self.bright_text.value = f"{br}%"

        lock = bool(s.get("child_lock"))
        if lock != bool(self.lock_switch.value):
            self.lock_switch.value = lock
        night = bool(s.get("night"))
        if night != bool(self.night_switch.value):
            self.night_switch.value = night

    async def _apply_reading(self, pm: float):
        if getattr(self, "_no_data", False):
            return
        old_pm = self._pm_last
        old_aqi = self._aqi_last
        new_aqi = pm25_to_aqi(pm)
        style = self.state.get("num_style", "tween")
        self._sync_holder()

        def pm_fmt(v):
            return f"PM2.5  {v:.0f} μg/m³"

        if style == "odometer":
            await asyncio.gather(
                self.aqi_odo.roll_to(str(new_aqi), self.page_ref),
                tween_number(self.page_ref, self.pm_line, old_pm, pm, pm_fmt, duration=0.44),
            )
        elif style == "none":
            self.aqi_num.value = str(new_aqi)
            self.pm_line.value = pm_fmt(pm)
            self.page_ref.update()
        else:
            await asyncio.gather(
                tween_number(
                    self.page_ref, self.aqi_num, old_aqi, new_aqi,
                    lambda v: f"{int(round(v))}", duration=0.5,
                ),
                tween_number(self.page_ref, self.pm_line, old_pm, pm, pm_fmt, duration=0.5),
            )

        self._pm_last = pm
        self._aqi_last = new_aqi
        self.state["pm25"] = pm
        self.state["aqi"] = new_aqi

        # 自动模式：转速是固件的事，这里只把设备上报的实际风速显示出来
        if self.state.get("mode", "manual") == "auto":
            await self._apply_hw_speed(int(self.state.get("hw_speed") or 0))

        name, fg, bg = level_color(new_aqi)
        if name != self._level_name:
            self._level_name = name
            self.level_chip.bgcolor = bg
            self.level_chip_text.color = fg
            self.page_ref.update()
            await swap_text(self.page_ref, self.level_chip_text, level_text(name), dy=0.3)

    # ---------- M1 掉线：AQI 卡变无数据 ----------
    def _apply_no_data(self):
        """没有数据源就没有读数，别拿旧值冒充新鲜的。"""
        self._no_data = True
        self.aqi_holder.content = ft.Text(
            "—", size=64, weight=ft.FontWeight.W_700, color="#C3C7D1"
        )
        self.pm_line.value = "PM2.5  — μg/m³"
        self._level_name = "离线"
        self.level_chip_text.value = t("offline")
        self.level_chip_text.color = "#7A818F"
        self.level_chip.bgcolor = "#EDEEF3"
        self.updated_text.value = t("no_data")
        self.page_ref.update()

    def _apply_data(self):
        self._no_data = False
        self.aqi_num.value = str(self.state["aqi"])
        # 从空态回到有数据：起点直接对齐当前值，别让掉线期间攒下的旧值滚一大段
        self._aqi_last = int(self.state.get("aqi") or 0)
        self._pm_last = float(self.state.get("pm25") or 0.0)
        self.pm_line.value = f"PM2.5  {self.state['pm25']:.0f} μg/m³"
        name, fg, bg = level_color(self.state["aqi"])
        self._level_name = name
        self.level_chip_text.value = level_text(name)
        self.level_chip_text.color = fg
        self.level_chip.bgcolor = bg
        self.updated_text.value = t("just_now")
        self._sync_holder()
        self.page_ref.update()

    # ---------- 交互 ----------
    async def _toggle_power(self, e):
        if not self.state.get("online") and not self.state.get("demo_mode"):
            return
        on = not bool(self.state.get("power"))
        self._send("fan.set", {"on": on}, ("power", on))
        # 先按目标值给反馈（确认中），设备回值后 _sync_frame 再校正
        self.state["power"] = on
        self._power_last = on
        self._paint_power(on)
        self.page_ref.update()
        label = f"{int(self.speed_slider.value)}%" if on else t("power_off")
        await swap_text(self.page_ref, self.speed_text, label)

    async def _on_mode_change(self, e):
        sel = e.control.selected
        mode = sel[0] if isinstance(sel, (list, tuple, set)) else str(sel)
        if isinstance(sel, set):
            mode = list(sel)[0]
        if mode == "auto" and not self.state.get("m1_ready", True):
            self.mode_seg.selected = ["manual"]
            self.state["mode"] = "manual"
            self.speed_slider.disabled = False
            self.page_ref.update()
            await swap_text(
                self.page_ref,
                self.auto_hint,
                t("hint_m1_lock2"),
                dy=0.3,
            )
            return
        # 模式是固件状态：下发 fan.mode.set，界面先按目标值反馈
        self._send("fan.mode.set", {"mode": mode}, ("mode", mode))
        self.state["mode"] = mode
        self._mode_last = mode
        last = int(self.state.get("speed") or 0)
        if mode == "auto":
            self.speed_slider.disabled = True
            self.page_ref.update()
            await swap_text(
                self.page_ref,
                self.auto_hint,
                t("hint_auto"),
                dy=0.3,
            )
            # 切过去立刻把设备当前的实际风速读出来显示，不要留着手动那个数
            self._painted_speed = -1
            self.page_ref.run_task(
                self._apply_hw_speed, int(self.state.get("hw_speed") or 0)
            )
        else:
            self.speed_slider.disabled = False
            self.speed_slider.value = float(last)
            self.page_ref.update()
            await swap_text(
                self.page_ref, self.auto_hint, t("hint_manual", n=last), dy=0.3
            )
            await swap_text(self.page_ref, self.speed_text, f"{last}%")

    def _on_speed_change(self, e):
        v = int(e.control.value)
        self.speed_text.value = f"{v}%"
        self._send_speed(v)
        self.page_ref.update()

    def _send_speed(self, pct: int):
        """App 唯一能写转速的出口，所有地方都必须走这里。

        - 自动模式：转速由固件按 AQI 自己算，这里直接不发，App 只读不写；
        - 手动模式：只发你手指停下时的那一个值，之后由固件维持，不持续推送。
        """
        if self.state.get("mode") != "manual":
            return
        pct = max(0, min(100, int(pct)))
        self.state["last_manual_speed"] = pct
        self.state["speed"] = pct
        self._speed_ts = time.time()
        self._painted_speed = pct
        self._send("fan.set", {"speed": pct}, ("speed", pct))

    def _reset_filter(self, e):
        """清零用量交给固件的 filter.reset，界面等设备回值，不自己改数字。"""
        self._send("filter.reset")

    def _sync_filter_warn(self):
        pct = self.state["filter_percent"]
        self.filter_warn.visible = pct <= 10
        try:
            self.filter_warn.update()
        except RuntimeError:
            # 控件已经不在页面上（界面刚被重建），这一帧不用刷
            pass

    # ---------- AQI 卡整卡可点 ----------
    def _goto_history(self, e):
        goto = self.state.get("goto")
        if goto:
            goto(2)

    # ---------- 猛抽模式 ----------
    def _paint_boost(self):
        if self.state.get("boost"):
            left = max(0, self.state.get("boost_left", 0))
            self.boost_label.value = t("boost_left", mm=f"{left // 60:02d}", ss=f"{left % 60:02d}")
            self.boost_btn.bgcolor = "#C2410C"
            self.boost_icon.color = "#FFFFFF"
            self.boost_label.color = "#FFFFFF"
        else:
            self.boost_label.value = t("boost_30")
            self.boost_btn.bgcolor = "#FFF1E8"
            self.boost_icon.color = "#E5484D"
            self.boost_label.color = "#C2410C"

    def _toggle_boost(self, e):
        if self.state.get("boost"):
            self._cancel_boost()
            return
        self.state["boost"] = True
        self.state["boost_gen"] = self.state.get("boost_gen", 0) + 1
        self.state["boost_left"] = 1800
        self.state["boost_prev_speed"] = int(self.speed_slider.value)

        # 猛抽要真的吹起来：开机、切手动、拉满（手动模式才发转速）
        self._send("fan.set", {"on": True}, ("power", True))
        self._send("fan.mode.set", {"mode": "manual"}, ("mode", "manual"))
        self.state["power"] = True
        self.state["mode"] = "manual"
        self._power_last = True
        self._mode_last = "manual"
        self._send_speed(100)
        self._paint_power(True)
        self.mode_seg.selected = ["manual"]
        self.speed_slider.disabled = False
        self.speed_slider.value = 100
        self.speed_text.value = "100%"
        self.auto_hint.value = t("hint_boost")
        self._paint_boost()
        self.page_ref.update()
        self.page_ref.run_task(self._boost_arm, 1800, int(self.state.get("boost_prev_speed", 45)))
        self.page_ref.run_task(self._boost_loop, self.state["boost_gen"])

    async def _boost_arm(self, seconds: int, prev: int):
        """把"到点回原风速"也写成固件倒计时任务：App 关了也能回落。"""
        link = self.state.get("link")
        if link is None or self.state.get("demo_mode"):
            return
        try:
            await asyncio.to_thread(link.countdown_set, seconds, "fan.set", {"speed": int(prev)})
        except Exception:
            pass

    async def _boost_clear(self, prev: int):
        link = self.state.get("link")
        if link is None or self.state.get("demo_mode"):
            return
        try:
            await asyncio.to_thread(link.countdown_clear, "fan.set", {"speed": int(prev)})
        except Exception:
            pass

    async def _boost_loop(self, gen: int):
        while (
            self.state.get("boost")
            and self.state.get("boost_gen") == gen
            and self.state.get("boost_left", 0) > 0
            and self.state.get("ui_gen", 0) == self.gen
        ):
            self.state["boost_left"] = self.state.get("boost_left", 1) - 1
            self._paint_boost()
            self.page_ref.update()
            await asyncio.sleep(1)
        if self.state.get("boost_gen") != gen:
            return
        await self._finish_boost()

    async def _finish_boost(self):
        prev = int(self.state.get("boost_prev_speed", 45))
        self.state["boost"] = False
        self.state["boost_gen"] = self.state.get("boost_gen", 0) + 1
        self.state["boost_left"] = 0
        self.speed_slider.value = prev
        self._send_speed(prev)
        self._paint_boost()
        self.page_ref.update()
        self.page_ref.run_task(self._boost_clear, prev)
        await swap_text(self.page_ref, self.speed_text, f"{prev}%")
        await swap_text(
            self.page_ref, self.auto_hint, t("hint_manual", n=prev), dy=0.3
        )

    def _cancel_boost(self):
        prev = int(self.state.get("boost_prev_speed", 45))
        self.state["boost"] = False
        self.state["boost_gen"] = self.state.get("boost_gen", 0) + 1
        self.state["boost_left"] = 0
        self.speed_slider.value = prev
        self._send_speed(prev)
        self.page_ref.run_task(self._boost_clear, prev)
        self.speed_text.value = f"{prev}%"
        self.auto_hint.value = t("hint_manual", n=prev)
        self._paint_boost()
        self.page_ref.update()

    # ---------- 每秒刷新：更新时间 + 在线呼吸点 ----------
    async def _tick_loop(self):
        n = 0
        last_tick = time.time()
        while self.state.get("ui_gen", 0) == self.gen:
            try:
                n += 1
                now = time.time()
                gap = now - last_tick
                last_tick = now
                if gap > 6:
                    # 息屏一夜 / 从后台切回来：后台轮询线程被系统冻过，数据是陈的。
                    # 立刻唤醒它拉一次，别让人盯着"58 分钟前更新"。
                    try:
                        self.state["link"].nudge()
                    except Exception:
                        pass
                online = bool(self.state.get("online"))
                if online != self._online_last:
                    # A1 掉线：整页换成"未连接设备"，不留半真半假的运行态
                    self._set_online(online)

                if not online:
                    if self._sync_offline_text():
                        self.page_ref.update()
                    await asyncio.sleep(0.5)
                    continue

                ready = bool(self.state.get("m1_ready"))
                if ready != self._m1_last:
                    self._m1_last = ready
                    self.seg_auto.disabled = not ready
                    if not ready:
                        self.state["mode"] = "manual"
                        self.mode_seg.selected = ["manual"]
                        self.speed_slider.disabled = False
                        self.auto_hint.value = t("hint_m1_lock")
                        self._apply_no_data()
                    else:
                        self.auto_hint.value = t(
                            "hint_manual", n=int(self.state.get("speed") or 0)
                        )
                        self._apply_data()

                self.online_dot.bgcolor = "#2ECC71"
                self.online_text.value = t("online")
                self.online_dot.opacity = 1 if n % 2 == 0 else 0.35
                if n % 2 == 0:
                    if getattr(self, "_no_data", False):
                        self.updated_text.value = t("no_data")
                    else:
                        secs = int(
                            time.time() - float(self.state.get("last_update") or 0)
                        )
                        self.updated_text.value = (
                            t("just_now") if secs < 3 else t("secs_ago", n=secs)
                        )
                self.page_ref.update()
            except Exception:
                pass
            await asyncio.sleep(0.5)


    # ---------- 灯环交互 ----------
    def _on_led_toggle(self, e):
        on = bool(e.control.value)
        self.state["led_on"] = on
        self.led_preview.opacity = 1 if on else 0.15
        self.page_ref.update()
        self._send("light.set", {"enabled": on}, ("led_on", on))

    def _on_effect(self, value):
        n = int(value)
        self.state["led_effect"] = n
        self.color_row.visible = n == 1
        self.led_speed_row.visible = n in (2, 3)
        self.page_ref.update()
        self._send("light_effect.select", {"effect": n}, ("led_effect", n))

    def _on_color(self, color):
        self.state["led_color"] = color
        if int(self.state.get("led_effect") or 0) != 3:
            self.led_preview.bgcolor = color
        self.page_ref.update()
        try:
            raw = color.lstrip("#")
            r, g, b = int(raw[0:2], 16), int(raw[2:4], 16), int(raw[4:6], 16)
        except Exception:
            return
        self._send("light.set", {"color": {"r": r, "g": g, "b": b}})

    def _on_bright(self, e):
        v = int(e.control.value)
        self.state["led_brightness"] = v
        self.bright_text.value = f"{v}%"
        self._bright_ts = time.time()
        self.page_ref.update()
        self._send("light.set", {"brightness": v}, ("led_brightness", v))

    def _on_led_speed(self, e):
        v = int(e.control.value)
        self.state["led_speed"] = v
        self.led_speed_text.value = t("gear", n=v)
        self.page_ref.update()
        self._send_effect_speed(v)

    def _send_effect_speed(self, v: int):
        """灯效变化速度（1–10 档）走 light_effect.set：读设备现状、只改速度键、写回。"""
        conf = self._dev_conf("effect")
        if not conf:
            return
        key = None
        for k in ("speed", "rate", "gear", "level"):
            if isinstance(conf.get(k), int):
                key = k
                break
        if key is None:
            return
        params = {k2: v2 for k2, v2 in conf.items() if k2 != "request_id"}
        params[key] = max(1, min(10, int(v)))
        self._send("light_effect.set", params)

    async def _preview_loop(self):
        """标题旁那个小圆点，按当前灯效自己跑一遍——让用户在 App 里就看见效果。"""
        palette = [c for c, _ in LED_COLORS]
        i = 0
        while self.state.get("ui_gen", 0) == self.gen:
            try:
                if not self.state.get("led_on", True):
                    if self.led_preview.opacity != 0.15:
                        self.led_preview.opacity = 0.15
                        self.page_ref.update()
                    await asyncio.sleep(0.8)
                    continue

                effect = int(self.state.get("led_effect") or 0)
                if effect == 3:
                    self.led_preview.bgcolor = palette[i % len(palette)]
                    self.led_preview.opacity = 1
                    i += 1
                    self.page_ref.update()
                    speed = self.state.get("led_speed", 5)
                    await asyncio.sleep(max(0.07, 0.40 - (speed - 1) * 0.035))
                    continue

                if effect == 2:
                    self.led_preview.bgcolor = self.state.get("led_color", "#00C8B4")
                    self.led_preview.opacity = 1
                    self.page_ref.update()
                    await asyncio.sleep(0.75)
                    self.led_preview.opacity = 0.25
                    self.page_ref.update()
                    await asyncio.sleep(0.75)
                    continue

                if effect == 0:
                    color = (
                        "#5A6170"
                        if getattr(self, "_no_data", False)
                        else aqi_led_color(self.state["aqi"])
                    )
                else:
                    color = self.state.get("led_color", "#00C8B4")
                if self.led_preview.bgcolor != color or self.led_preview.opacity != 1:
                    self.led_preview.bgcolor = color
                    self.led_preview.opacity = 1
                    self.page_ref.update()
                await asyncio.sleep(0.6)
            except Exception:
                await asyncio.sleep(1)

    # ---------- 倒计时 ----------
    def _pick_countdown(self, seconds):
        gen = self.state.get("countdown_gen", 0) + 1
        self.state["countdown_gen"] = gen
        seconds = int(seconds)
        if seconds <= 0:
            self.state["countdown_left"] = 0
            self.state["countdown_end"] = 0
            self.cd_clock.visible = False
            self.cd_status.value = t("cancelled")
            self.cd_status.color = TEXT_SUB
            self.page_ref.update()
            self.page_ref.run_task(self._cd_clear)
            return
        self.state["countdown_left"] = seconds
        self.state["countdown_end"] = time.monotonic() + seconds
        self.cd_status.value = t("remaining")
        self.cd_status.color = TEXT_SUB
        self.cd_clock.mm.value = f"{seconds // 60:02d}"
        self.cd_clock.ss.value = f"{seconds % 60:02d}"
        self.cd_clock.visible = True
        self.page_ref.update()
        # 同时写一条倒计时任务进固件：手机被系统杀掉、App 关了，到点照样关机
        self.page_ref.run_task(self._cd_arm, seconds)
        self.page_ref.run_task(self._countdown_loop, gen)

    async def _cd_arm(self, seconds: int):
        link = self.state.get("link")
        self.state["cd_fw"] = False
        if link is None or self.state.get("demo_mode"):
            return
        try:
            await asyncio.to_thread(link.countdown_set, seconds, "fan.set", {"on": False})
            self.state["cd_fw"] = True
        except Exception:
            self.state["cd_fw"] = False

    async def _cd_clear(self):
        link = self.state.get("link")
        self.state["cd_fw"] = False
        if link is None or self.state.get("demo_mode"):
            return
        try:
            await asyncio.to_thread(link.countdown_clear, "fan.set", {"on": False})
        except Exception:
            pass

    async def _countdown_loop(self, gen: int):
        while (
            self.state.get("countdown_gen") == gen
            and self.state.get("ui_gen", 0) == self.gen
        ):
            end = self.state.get("countdown_end", 0)
            left = max(0, int(round(end - time.monotonic())))
            self.state["countdown_left"] = left
            if left <= 0:
                break
            await self.cd_clock.set(
                f"{left // 60:02d}", f"{left % 60:02d}", self.page_ref
            )
            await asyncio.sleep(0.45)

        if self.state.get("countdown_gen") != gen:
            return
        self.state["countdown_left"] = 0
        self.cd_clock.visible = False
        self.cd_status.value = t("time_up_off")
        self.cd_status.color = TEXT_SUB
        self.page_ref.update()
        if self.state.get("cd_fw"):
            # 固件负责关机：这里只等它落地，然后把真实状态拉回来
            await asyncio.sleep(1.5)
            try:
                self.state["link"].nudge()
            except Exception:
                pass
            return
        # 没写进固件（演示模式 / 写入失败）才本地兜底关机
        self._send("fan.set", {"on": False}, ("power", False))
        self.state["power"] = False
        self._power_last = False
        self._paint_power(False)
        self.page_ref.update()
        await swap_text(self.page_ref, self.speed_text, t("power_off"))

    # ---------- 童锁 / 夜间 ----------
    def _on_lock(self, e):
        on = bool(e.control.value)
        self.state["child_lock"] = on
        self.page_ref.update()
        self._send("child_lock.set", {"enabled": on}, ("child_lock", on))

    def _on_night(self, e):
        on = bool(e.control.value)
        self.state["night"] = on
        self.page_ref.update()
        # 夜间结构没读到就先拉一次，读到之后这个开关才真正写进去
        if not self._send_conf_flip("night", "night.set", on):
            self._send("night.get")
