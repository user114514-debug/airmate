"""联动与配对：真实读写 A1 的 binding / linkage 配置。

这一页不发任何猜测参数，全部按官方社区固件的动作来：
- binding.get / binding.set / binding.status.get / binding.probe
- linkage.get / linkage.set
读-改-写，整包带上读到的 revision，冲突时设备返回 conflict 由界面提示重读。
"""

from __future__ import annotations

import asyncio

import flet as ft

from device import scan_lan
from i18n import t
from theme import (
    CARD_BG,
    CARD_BG_ALT,
    CARD_RADIUS,
    EASE,
    OUTLINE,
    PAGE_BG,
    SHADOW_SOFT,
    T_BASE,
    TEXT_MAIN,
    TEXT_SUB,
    soft_set,
)

GREEN = "#1F8A5B"
RED = "#B3261E"
AMBER = "#B26A00"

METRIC_PM = 1
METRIC_HCHO = 2
METRIC_CO2 = 4

MODE_FIXED = 0
MODE_RANGE = 1
MODE_PID = 2

STAT_NAMES = ["mean", "max", "min", "median", "trimmed", "failover"]


def normalize_mac(raw: str) -> str:
    """B0:F8:93:28:64:B6 / b0-f8-93-28-64-b6 → b0f8932864b6；非法返回空串。"""
    s = "".join(ch for ch in (raw or "") if ch.isalnum()).lower()
    if len(s) != 12:
        return ""
    return s if all(c in "0123456789abcdef" for c in s) else ""


def pretty_mac(mac: str) -> str:
    m = normalize_mac(mac)
    if not m:
        return mac or ""
    return ":".join(m[i : i + 2] for i in range(0, 12, 2)).upper()


def _num_or(val, default=0.0):
    try:
        if val is None or str(val).strip() == "":
            return default
        return float(str(val).strip())
    except Exception:
        return default


class LinkagePanel(ft.Container):
    """全屏面板，从底部滑入。page.overlay 里挂一份，关闭时移除自己。"""

    def __init__(self, page: ft.Page, state: dict, on_close=None):
        # 高度由宿主给（main.py 的 sheet_host 是 Stack + EXPAND）。
        # 自己用绝对定位的话，内层 Column 的 expand 会塌成 0 高。
        super().__init__(
            bgcolor=PAGE_BG,
            expand=True,
            opacity=0,
            offset=ft.Offset(0, 0.06),
            animate_opacity=ft.Animation(T_BASE, EASE),
            animate_offset=ft.Animation(T_BASE, EASE),
        )
        self.page_ref = page
        self.state = state
        self.on_close = on_close
        self.binding: dict = {}
        self.linkage: dict = {}
        self.status: dict = {}
        self.dirty_binding = False
        self.dirty_linkage = False
        self.busy = False
        self.gen = state.get("ui_gen", 0)
        # 只回写设备真的读回来过的键：不同基线（0.9.27 / 候选版）字段集不一样，
        # 多发的键会被固件判 invalid_params。
        self.binding_keys: set = set()
        self.linkage_keys: set = set()
        self.mqtt: dict = {"a1": {}, "m1": {}}
        self.mqtt_form = {"host": "", "port": "1883", "user": "", "password": ""}

        self.note = ft.Text("", size=11, color=TEXT_SUB)
        self.body = ft.Column(spacing=14, scroll=ft.ScrollMode.AUTO, expand=True)
        self.save_btn = ft.FilledButton(
            content=ft.Text(t("lk_save"), size=13),
            on_click=self._on_save,
            disabled=True,
            style=ft.ButtonStyle(
                bgcolor=GREEN,
                color="#FFFFFF",
                shape=ft.RoundedRectangleBorder(radius=12),
            ),
        )
        self.bar = ft.Container(
            visible=False,
            padding=ft.Padding.symmetric(horizontal=16, vertical=10),
            content=ft.Row([self.save_btn], alignment=ft.MainAxisAlignment.END),
        )

        head = ft.Container(
            padding=ft.Padding.only(left=8, right=8, top=10, bottom=6),
            content=ft.Row(
                vertical_alignment=ft.CrossAxisAlignment.CENTER,
                controls=[
                    ft.IconButton(
                        icon=ft.Icons.ARROW_BACK, icon_color=TEXT_MAIN, on_click=self._close
                    ),
                    ft.Column(
                        spacing=1,
                        expand=True,
                        controls=[
                            ft.Text(t("lk_title"), size=18, weight=ft.FontWeight.W_600, color=TEXT_MAIN),
                            ft.Text(t("lk_sub"), size=11, color=TEXT_SUB),
                        ],
                    ),
                    ft.IconButton(
                        icon=ft.Icons.REFRESH, icon_color=TEXT_SUB, on_click=self._on_refresh
                    ),
                ],
            ),
        )

        # Container 用 controls= 会按 Stack 处理，子项的 expand 拿不到高度；
        # 这里必须是 content=，内层 Column 才能撑满整页。
        self.content = ft.Column(
            spacing=0,
            expand=True,
            controls=[
                head,
                ft.Container(
                    expand=True,
                    padding=ft.Padding.only(left=16, right=16),
                    content=self.body,
                ),
                self.bar,
            ],
        )

        self._render_loading()
        page.run_task(self._load)

    # ------------------------------------------------------------------ 基础
    def _card(self, *controls, alt: bool = False) -> ft.Container:
        return ft.Container(
            bgcolor=CARD_BG_ALT if alt else CARD_BG,
            border_radius=CARD_RADIUS,
            padding=ft.Padding.symmetric(horizontal=16, vertical=14),
            shadow=[SHADOW_SOFT],
            content=ft.Column(spacing=10, controls=list(controls)),
        )

    def _section(self, title: str, *controls) -> ft.Container:
        return self._card(
            ft.Text(title, size=13, color=TEXT_SUB),
            *controls,
        )

    def _row_switch(self, label: str, sub: str, value: bool, on_toggle) -> ft.Container:
        """整行可点的自绘开关：Switch 的命中区在手机上不稳。"""
        on = bool(value)
        track = ft.Container(
            width=52,
            height=30,
            border_radius=999,
            bgcolor=GREEN if on else "#D5DAE3",
            alignment=ft.Alignment.CENTER_RIGHT if on else ft.Alignment.CENTER_LEFT,
            padding=ft.Padding.symmetric(horizontal=3),
            animate=ft.Animation(180, EASE),
            content=ft.Container(width=24, height=24, border_radius=999, bgcolor="#FFFFFF"),
        )

        def tap(e):
            track.alignment = (
                ft.Alignment.CENTER_LEFT
                if track.alignment == ft.Alignment.CENTER_RIGHT
                else ft.Alignment.CENTER_RIGHT
            )
            track.bgcolor = (
                "#D5DAE3" if track.bgcolor == GREEN else GREEN
            )
            on_toggle(track.alignment == ft.Alignment.CENTER_RIGHT)
            self._touch()

        return ft.Container(
            on_click=tap,
            content=ft.Row(
                vertical_alignment=ft.CrossAxisAlignment.CENTER,
                controls=[
                    ft.Column(
                        spacing=3,
                        expand=True,
                        controls=[
                            ft.Text(label, size=14, color=TEXT_MAIN),
                            ft.Text(sub, size=11, color=TEXT_SUB) if sub else ft.Container(height=0),
                        ],
                    ),
                    track,
                ],
            ),
        )

    def _field(self, label: str, key: str, target: dict, *, unit: str = "",
               lo: float | None = None, hi: float | None = None, integer: bool = False,
               hint: str = "") -> ft.Container:
        tf = ft.TextField(
            value=self._fmt(target.get(key), integer),
            label=f"{label} · {unit}" if unit else label,
            hint_text=hint or None,
            dense=True,
            text_size=13,
            border_radius=10,
            keyboard_type=ft.KeyboardType.NUMBER,
            on_change=lambda e: self._on_field(e, target, key, lo, hi, integer),
        )
        return ft.Container(content=tf, expand=True)

    @staticmethod
    def _fmt(val, integer: bool) -> str:
        if val is None:
            return ""
        if isinstance(val, bool):
            return "1" if val else "0"
        if isinstance(val, float):
            return str(int(val)) if integer else (f"{val:g}")
        return str(val)

    def _on_field(self, e, target: dict, key: str, lo, hi, integer: bool):
        raw = (e.control.value or "").strip()
        if raw == "":
            target.pop(key, None)
            return
        v = _num_or(raw, None)
        if v is None:
            return
        if integer:
            v = int(round(v))
        if lo is not None and v < lo:
            v = lo
        if hi is not None and v > hi:
            v = hi
        target[key] = v

    # ------------------------------------------------------------------ 渲染
    def _render_loading(self):
        self.body.controls = [
            self._card(ft.Text(t("lk_loading"), size=13, color=TEXT_SUB)),
        ]

    def _render_error(self, msg: str):
        self.body.controls = [
            self._card(
                ft.Text(msg, size=14, color=TEXT_MAIN),
                ft.Row(
                    [
                        ft.TextButton(
                            content=ft.Text(t("lk_retry"), size=13),
                            on_click=self._on_refresh,
                        )
                    ]
                ),
                ft.Text(t("lk_need_a1"), size=11, color=TEXT_SUB),
            )
        ]

    def _available_metrics(self) -> dict:
        """按 binding.status 的 average 判断哪些指标现在真有数据。"""
        avg = (self.status or {}).get("average") or {}
        fields = avg.get("fields")
        out = {}
        if isinstance(fields, dict):
            out[METRIC_PM] = bool(fields.get("pm25"))
            out[METRIC_HCHO] = bool(fields.get("formaldehyde"))
            out[METRIC_CO2] = bool(fields.get("co2", avg.get("co2_valid")))
        else:
            valid = bool(avg.get("valid"))
            out[METRIC_PM] = valid
            out[METRIC_HCHO] = valid
            out[METRIC_CO2] = bool(avg.get("co2_valid"))
        return out

    def _render(self):
        try:
            self._render_impl()
        except Exception as ex:  # 渲染炸了要说清是哪一处，不能停在"读取中"
            self.body.controls = [
                self._card(
                    ft.Text(t("lk_render_failed"), size=14, color=TEXT_MAIN),
                    ft.Text(f"{type(ex).__name__}: {ex}", size=11, color=TEXT_SUB),
                )
            ]
            self.bar.visible = False
            self._safe_update()

    def _render_impl(self):
        if self.state.get("demo_mode"):
            self.body.controls = [
                self._card(
                    ft.Text(t("lk_demo_title"), size=14, color=TEXT_MAIN),
                    ft.Text(t("lk_demo_body"), size=12, color=TEXT_SUB),
                )
            ]
            self.bar.visible = False
            self._safe_update()
            return

        if not self.binding and not self.linkage:
            self._render_error(t("lk_no_data"))
            self._safe_update()
            return

        peers = list(self.binding.get("peers") or [])
        st_peers = {p.get("mac"): p for p in ((self.status or {}).get("peers") or [])}
        avail = self._available_metrics()
        lk = self.linkage
        cap = int(self.binding.get("max_peers") or 4)

        # ---- 总览 ----
        lk_state = (self.status or {}).get("linkage_status") or ""
        state_map = {
            "active": (t("lk_state_active"), GREEN),
            "disabled": (t("lk_state_disabled"), TEXT_SUB),
            "sensor_failed": (t("lk_state_failed"), AMBER),
        }
        state_text, state_color = state_map.get(lk_state, (t("lk_state_unknown"), TEXT_SUB))
        fresh_n = sum(1 for p in ((self.status or {}).get("peers") or []) if p.get("fresh"))
        auto_speed = (self.status or {}).get("automatic_speed")
        auto_on = bool((self.status or {}).get("automatic_on"))

        fan_mode = str(self.state.get("mode") or "manual")
        overview_items = [
            ft.Row(
                vertical_alignment=ft.CrossAxisAlignment.CENTER,
                controls=[
                    ft.Container(
                        padding=ft.Padding.symmetric(horizontal=10, vertical=4),
                        border_radius=999,
                        bgcolor="#E7F5E9" if state_color == GREEN else "#F1F2F5",
                        content=ft.Text(state_text, size=11, color=state_color),
                    ),
                    ft.Text(
                        t("lk_peers_summary", n=len(peers), f=fresh_n, c=cap),
                        size=11,
                        color=TEXT_SUB,
                        expand=True,
                    ),
                ],
            ),
            ft.Text(
                t("lk_auto_now", s=auto_speed if auto_speed is not None else "—")
                if auto_on
                else t("lk_auto_off_now"),
                size=12,
                color=TEXT_MAIN,
            ),
            ft.Text(
                t(
                    "lk_fan_mode",
                    m=t("lk_fan_mode_auto") if fan_mode == "auto" else t("lk_fan_mode_manual"),
                ),
                size=12,
                color=TEXT_MAIN,
            ),
        ]
        if lk and bool(lk.get("enabled")) and fan_mode != "auto":
            overview_items.append(
                ft.Container(
                    padding=ft.Padding.symmetric(horizontal=12, vertical=10),
                    border_radius=12,
                    bgcolor="#FFF6D9",
                    content=ft.Column(
                        spacing=4,
                        controls=[
                            ft.Text(t("lk_need_auto_title"), size=12, color=AMBER),
                            ft.Text(t("lk_need_auto_body"), size=11, color=TEXT_SUB),
                            ft.Row(
                                [
                                    ft.Container(
                                        padding=ft.Padding.symmetric(
                                            horizontal=12, vertical=8
                                        ),
                                        border_radius=10,
                                        bgcolor="#FFFFFF",
                                        on_click=self._to_auto,
                                        content=ft.Row(
                                            spacing=6,
                                            alignment=ft.MainAxisAlignment.CENTER,
                                            controls=[
                                                ft.Icon(
                                                    ft.Icons.AUTO_MODE,
                                                    size=16,
                                                    color=AMBER,
                                                ),
                                                ft.Text(
                                                    t("lk_switch_auto"),
                                                    size=12,
                                                    color=AMBER,
                                                ),
                                            ],
                                        ),
                                    )
                                ],
                                alignment=ft.MainAxisAlignment.END,
                            ),
                        ],
                    ),
                )
            )
        overview = self._section(t("lk_overview"), *overview_items)

        # ---- 数据源 ----
        items = []
        for i, p in enumerate(peers):
            mac = p.get("mac") or ""
            s = st_peers.get(mac) or {}
            transport = str(s.get("transport") or "offline").upper()
            fresh = bool(s.get("fresh"))
            pending = bool(s.get("pending"))
            if pending:
                badge_text, badge_bg, badge_fg = t("lk_pending"), "#FFF6D9", AMBER
            elif fresh:
                badge_text, badge_bg, badge_fg = t("lk_fresh"), "#E7F5E9", GREEN
            else:
                badge_text, badge_bg, badge_fg = t("lk_stale"), "#FDE3E1", RED
            ip = s.get("ip") or p.get("ip") or t("lk_ip_auto")
            items.append(
                ft.Container(
                    padding=ft.Padding.symmetric(vertical=6),
                    content=ft.Row(
                        vertical_alignment=ft.CrossAxisAlignment.CENTER,
                        controls=[
                            ft.Icon(ft.Icons.SENSORS, size=18, color=TEXT_SUB),
                            ft.Column(
                                spacing=2,
                                expand=True,
                                controls=[
                                    ft.Text(pretty_mac(mac), size=13, color=TEXT_MAIN),
                                    ft.Text(f"{transport} · {ip}", size=11, color=TEXT_SUB),
                                ],
                            ),
                            ft.Container(
                                padding=ft.Padding.symmetric(horizontal=8, vertical=2),
                                border_radius=999,
                                bgcolor=badge_bg,
                                content=ft.Text(badge_text, size=10, color=badge_fg),
                            ),
                            ft.IconButton(
                                icon=ft.Icons.SYNC,
                                icon_size=18,
                                icon_color=TEXT_SUB,
                                tooltip=t("lk_probe"),
                                on_click=lambda e, m=mac: self._probe(m),
                            ),
                            ft.IconButton(
                                icon=ft.Icons.DELETE_OUTLINE,
                                icon_size=18,
                                icon_color=TEXT_SUB,
                                tooltip=t("lk_remove"),
                                on_click=lambda e, m=mac: self._remove_peer(m),
                            ),
                        ],
                    ),
                )
            )
        if not items:
            items = [ft.Text(t("lk_no_peer"), size=12, color=TEXT_SUB)]

        self.mac_in = ft.TextField(
            label=t("lk_add_mac"),
            hint_text="B0:F8:93:28:64:B6",
            dense=True,
            text_size=13,
            border_radius=10,
            capitalization=ft.TextCapitalization.CHARACTERS,
        )
        self.ip_in = ft.TextField(
            label=t("lk_add_ip"),
            hint_text="192.168.1.50",
            dense=True,
            text_size=13,
            border_radius=10,
        )
        self.add_note = ft.Text("", size=11, color=TEXT_SUB)

        # 不用手打 12 位 MAC：扫局域网，把扫到的 M1 直接填成数据源
        self.auto_txt = ft.Text(t("lk_auto_pair"), size=13)
        self.auto_btn = ft.TextButton(
            content=self.auto_txt,
            icon=ft.Icons.TRAVEL_EXPLORE,
            on_click=self._auto_pair,
        )

        sources = self._section(
            t("lk_sources"),
            ft.Text(t("lk_sources_desc"), size=11, color=TEXT_SUB),
            *items,
            ft.Divider(height=1, color=OUTLINE),
            self.mac_in,
            self.ip_in,
            ft.Row(
                [
                    self.auto_btn,
                    ft.Container(expand=True),
                    ft.TextButton(
                        content=ft.Text(t("lk_add_btn"), size=13),
                        on_click=self._add_peer,
                        disabled=len(peers) >= cap,
                    ),
                ],
            ),
            self.add_note,
        )

        # ---- 自动调速 ----
        rules = []
        if not lk:
            rules = [
                self._card(
                    ft.Text(t("lk_rules_missing"), size=13, color=TEXT_MAIN),
                    ft.Text(t("lk_rules_missing_sub"), size=11, color=TEXT_SUB),
                )
            ]
        else:
            metrics = int(lk.get("metrics") or 0)
            mode = int(lk.get("mode") or 0)
            hyst = bool(lk.get("hysteresis_enabled"))

            metric_boxes = []
            for bit, label in (
                (METRIC_PM, t("lk_metric_pm")),
                (METRIC_HCHO, t("lk_metric_hcho")),
                (METRIC_CO2, t("lk_metric_co2")),
            ):
                if not avail.get(bit):
                    continue
                cb = ft.Checkbox(
                    label=label,
                    value=bool(metrics & bit),
                    on_change=lambda e, b=bit: self._toggle_metric(b, e.control.value),
                )
                metric_boxes.append(cb)
            if not metric_boxes:
                metric_boxes = [ft.Text(t("lk_no_metric"), size=11, color=AMBER)]

            mode_seg = ft.SegmentedButton(
                selected=[str(mode)],
                segments=[
                    ft.Segment(value="0", label=ft.Text(t("lk_mode_fixed"), size=12)),
                    ft.Segment(value="1", label=ft.Text(t("lk_mode_range"), size=12)),
                    ft.Segment(value="2", label=ft.Text(t("lk_mode_pid"), size=12)),
                ],
                on_change=self._on_mode,
            )

            range_ctl = ft.Row(
                spacing=8,
                controls=[
                    self._field(t("lk_min_speed"), "min_speed", lk, unit="%", lo=0, hi=100, integer=True),
                    self._field(t("lk_max_speed"), "max_speed", lk, unit="%", lo=1, hi=100, integer=True),
                ],
            )
            fallback = self._field(
                t("lk_fallback"), "fallback_speed", lk, unit="%", lo=0, hi=100, integer=True
            )

            detail = []
            if mode == MODE_FIXED:
                detail.append(
                    self._field(t("lk_fixed_speed"), "fixed_speed", lk, unit="%", lo=1, hi=100, integer=True)
                )
            if mode == MODE_RANGE:
                if metrics & METRIC_PM and avail.get(METRIC_PM):
                    detail.append(
                        ft.Row(
                            spacing=8,
                            controls=[
                                self._field(t("lk_low_pm"), "low_pm", lk, unit="µg/m³", lo=0),
                                self._field(t("lk_high_pm"), "high_pm", lk, unit="µg/m³", lo=0),
                            ],
                        )
                    )
                if metrics & METRIC_HCHO and avail.get(METRIC_HCHO):
                    detail.append(
                        ft.Row(
                            spacing=8,
                            controls=[
                                self._field(t("lk_low_hcho"), "low_hcho", lk, unit="mg/m³", lo=0),
                                self._field(t("lk_high_hcho"), "high_hcho", lk, unit="mg/m³", lo=0),
                            ],
                        )
                    )
                if metrics & METRIC_CO2 and avail.get(METRIC_CO2):
                    detail.append(
                        ft.Row(
                            spacing=8,
                            controls=[
                                self._field(t("lk_low_co2"), "low_co2", lk, unit="ppm", lo=0, hi=65535, integer=True),
                                self._field(t("lk_high_co2"), "high_co2", lk, unit="ppm", lo=1, hi=65535, integer=True),
                            ],
                        )
                    )
            if mode == MODE_PID:
                if not hyst:
                    if metrics & METRIC_PM and avail.get(METRIC_PM):
                        detail.append(
                            self._field(t("lk_target_pm"), "target_pm", lk, unit="µg/m³", lo=0.01)
                        )
                    if metrics & METRIC_HCHO and avail.get(METRIC_HCHO):
                        detail.append(
                            self._field(t("lk_target_hcho"), "target_hcho", lk, unit="mg/m³", lo=0.001)
                        )
                    if metrics & METRIC_CO2 and avail.get(METRIC_CO2):
                        detail.append(
                            self._field(t("lk_target_co2"), "target_co2", lk, unit="ppm", lo=1, hi=65535, integer=True)
                        )
                detail.append(
                    ft.Row(
                        spacing=8,
                        controls=[
                            self._field("Kp", "kp", lk, lo=0),
                            self._field("Ki", "ki", lk, lo=0),
                            self._field("Kd", "kd", lk, lo=0),
                        ],
                    )
                )

            gate = [
                self._row_switch(
                    t("lk_hyst"),
                    t("lk_hyst_sub"),
                    hyst,
                    lambda v: (lk.__setitem__("hysteresis_enabled", bool(v)), self._rerender()),
                )
            ]
            if hyst:
                pairs = []
                if metrics & METRIC_PM and avail.get(METRIC_PM):
                    pairs.append(
                        ft.Row(
                            spacing=8,
                            controls=[
                                self._field(t("lk_target_pm"), "target_pm", lk, unit="µg/m³", lo=0.01),
                                self._field(t("lk_on_pm"), "on_pm", lk, unit="µg/m³", lo=0),
                            ],
                        )
                    )
                if metrics & METRIC_HCHO and avail.get(METRIC_HCHO):
                    pairs.append(
                        ft.Row(
                            spacing=8,
                            controls=[
                                self._field(t("lk_target_hcho"), "target_hcho", lk, unit="mg/m³", lo=0.001),
                                self._field(t("lk_on_hcho"), "on_hcho", lk, unit="mg/m³", lo=0),
                            ],
                        )
                    )
                if metrics & METRIC_CO2 and avail.get(METRIC_CO2):
                    pairs.append(
                        ft.Row(
                            spacing=8,
                            controls=[
                                self._field(t("lk_target_co2"), "target_co2", lk, unit="ppm", lo=1, hi=65535, integer=True),
                                self._field(t("lk_on_co2"), "on_co2", lk, unit="ppm", lo=1, hi=65535, integer=True),
                            ],
                        )
                    )
                gate.extend(pairs)

            stat_dd = ft.Dropdown(
                label=t("lk_statistic"),
                value=str(int(lk.get("statistic") or 0)),
                dense=True,
                text_size=13,
                border_radius=10,
                options=[
                    ft.dropdown.Option(key=str(i), text=t("lk_stat_" + STAT_NAMES[i]))
                    for i in range(len(STAT_NAMES))
                ],
                on_select=lambda e: (
                    lk.__setitem__("statistic", int(e.control.value or 0)),
                    self._touch(),
                ),
            )

            rules = [
                self._section(
                    t("lk_auto"),
                    self._row_switch(
                        t("lk_enable"),
                        t("lk_enable_sub"),
                        bool(lk.get("enabled")),
                        lambda v: (lk.__setitem__("enabled", bool(v)), self._touch()),
                    ),
                    range_ctl,
                    fallback,
                    ft.Text(t("lk_range_hint", a=lk.get("min_speed", 0), b=lk.get("max_speed", 100)),
                            size=11, color=TEXT_SUB),
                ),
                self._section(
                    t("lk_metrics"),
                    ft.Text(t("lk_metrics_desc"), size=11, color=TEXT_SUB),
                    *metric_boxes,
                    ft.Divider(height=1, color=OUTLINE),
                    mode_seg,
                    *detail,
                ),
                self._section(t("lk_hyst_title"), *gate),
                self._section(
                    t("lk_advanced"),
                    stat_dd,
                    ft.Row(
                        spacing=8,
                        controls=[
                            self._field(t("lk_debounce"), "debounce_seconds", lk, unit=t("lk_sec"), lo=0, hi=3600, integer=True),
                            self._field(t("lk_min_switch"), "min_switch_seconds", lk, unit=t("lk_sec"), lo=0, hi=3600, integer=True),
                        ],
                    ),
                    ft.Text(t("lk_adv_desc"), size=11, color=TEXT_SUB),
                ),
                self._card(
                    ft.Text(t("lk_mqtt_title"), size=13, color=TEXT_MAIN),
                    ft.Text(t("lk_mqtt_body"), size=11, color=TEXT_SUB),
                ),
            ]

        self.body.controls = [
            overview,
            sources,
            self._mqtt_card(),
            *rules,
            self.note,
        ]
        self._sync_bar()
        self._safe_update()

    # ------------------------------------------------------------------ 动作
    def _rerender(self):
        self.dirty_linkage = True
        self._render()

    def _touch(self):
        self.dirty_linkage = True
        self._sync_bar()

    def _sync_bar(self):
        dirty = self.dirty_binding or self.dirty_linkage
        self.bar.visible = bool(dirty)
        self.save_btn.disabled = not dirty or self.busy

    def _toggle_metric(self, bit: int, on: bool):
        lk = self.linkage
        m = int(lk.get("metrics") or 0)
        lk["metrics"] = (m | bit) if on else (m & ~bit)
        self.dirty_linkage = True
        self._render()

    def _on_mode(self, e):
        sel = e.control.selected
        val = list(sel)[0] if isinstance(sel, (list, tuple, set)) else str(sel)
        self.linkage["mode"] = int(val)
        self.dirty_linkage = True
        self._render()

    def _add_peer(self, e):
        mac = normalize_mac(self.mac_in.value or "")
        if not mac:
            self.add_note.value = t("lk_bad_mac")
            self.add_note.color = RED
            self._safe_update()
            return
        peers = list(self.binding.get("peers") or [])
        if any((p.get("mac") or "") == mac for p in peers):
            self.add_note.value = t("lk_dup_mac")
            self.add_note.color = RED
            self._safe_update()
            return
        peers.append(
            {
                "mac": mac,
                "ip": (self.ip_in.value or "").strip(),
                "kind": 1,
                "force_mqtt": False,
                "recovery": True,
                "timeout_ms": 1000,
                "recovery_seconds": 60,
            }
        )
        self.binding["peers"] = peers
        self.dirty_binding = True
        self.add_note.value = t("lk_add_pending")
        self.add_note.color = TEXT_SUB
        self._render()

    def _remove_peer(self, mac: str):
        peers = [p for p in (self.binding.get("peers") or []) if (p.get("mac") or "") != mac]
        self.binding["peers"] = peers
        self.dirty_binding = True
        self._render()

    # ---- 自动配对：扫局域网找 M1，直接用它的 MAC 建数据源 ----
    def _a1_mac(self) -> str:
        st = ((self.state.get("dev") or {}).get("a1") or {}).get("st") or {}
        return normalize_mac(str(st.get("device_id") or ""))

    def _a1_host(self) -> str:
        host = ((self.state.get("dev") or {}).get("a1") or {}).get("host") or ""
        return host.split(":")[0].strip()

    def _auto_pair(self, e):
        self.page_ref.run_task(self._auto_pair_task)

    async def _auto_pair_task(self):
        page = self.page_ref
        soft_set(page, self.auto_txt, t("lk_auto_scanning"))
        self.add_note.value = t("lk_auto_scanning")
        self.add_note.color = TEXT_SUB
        self._safe_update()
        try:
            res = await asyncio.to_thread(scan_lan)
        except Exception:
            res = {}
        soft_set(page, self.auto_txt, t("lk_auto_pair"))

        a1_mac = self._a1_mac()
        a1_host = self._a1_host()
        have = {(p.get("mac") or "") for p in (self.binding.get("peers") or [])}
        hits: list[tuple[str, str]] = []
        for d in res.get("devices") or []:
            mac = normalize_mac(str(d.get("device_id") or ""))
            host = str(d.get("host") or "").split(":")[0]
            if not mac or not host or mac == a1_mac or host == a1_host or mac in have:
                continue
            hits.append((mac, host))
        if not hits:
            self.add_note.value = t("lk_auto_none")
            self.add_note.color = AMBER
            self._safe_update()
            return

        mac, ip = hits[0]
        peers = list(self.binding.get("peers") or [])
        peers.append(
            {
                "mac": mac,
                "ip": ip,
                "kind": 1,
                "force_mqtt": False,
                "recovery": True,
                "timeout_ms": 1000,
                "recovery_seconds": 60,
            }
        )
        self.binding["peers"] = peers
        self.dirty_binding = True
        self._render()
        self.add_note.value = t("lk_auto_ok", m=pretty_mac(mac))
        self.add_note.color = GREEN
        self._safe_update()

    def _probe(self, mac: str):
        self.page_ref.run_task(self._probe_task, mac)

    async def _probe_task(self, mac: str):
        link = self.state.get("link")
        if link is None:
            return
        try:
            await asyncio.to_thread(link.binding_probe, mac)
            self.note.value = t("lk_probe_sent", mac=pretty_mac(mac))
            self.note.color = TEXT_SUB
        except Exception:
            self.note.value = t("lk_probe_failed")
            self.note.color = RED
        self._safe_update()

    # ------------------------------------------------------------------ MQTT
    def _mqtt_card(self) -> ft.Container:
        a1m = self.mqtt.get("a1") or {}
        m1m = self.mqtt.get("m1") or {}

        def line(name: str, m: dict) -> ft.Text:
            if not m:
                return ft.Text(t("lk_broker_none", d=name), size=11, color=TEXT_SUB)
            host = m.get("host") or ""
            if not host:
                return ft.Text(t("lk_broker_unset", d=name), size=11, color=AMBER)
            pw = (
                t("lk_broker_pw_set")
                if m.get("password_set")
                else t("lk_broker_pw_none")
            )
            user = m.get("user") or "local"
            return ft.Text(
                f"{name} · {host}:{m.get('port') or 1883} · {user} · {pw}",
                size=11,
                color=TEXT_SUB,
            )

        def field(key: str, label: str, **kw) -> ft.TextField:
            return ft.TextField(
                value=self.mqtt_form.get(key, ""),
                label=label,
                dense=True,
                text_size=13,
                border_radius=10,
                on_change=lambda e, k=key: self.mqtt_form.__setitem__(
                    k, e.control.value or ""
                ),
                **kw,
            )

        host_in = field("host", t("lk_broker_host"), hint_text="192.168.1.10")
        port_in = field(
            "port",
            t("lk_broker_port"),
            keyboard_type=ft.KeyboardType.NUMBER,
        )
        user_in = field("user", t("lk_broker_user"))
        pw_in = field(
            "password",
            t("lk_broker_pass"),
            password=True,
            can_reveal_password=True,
            hint_text=t("lk_broker_pass_keep"),
        )

        def btn(label: str, dev: str) -> ft.TextButton:
            return ft.TextButton(
                content=ft.Text(label, size=12),
                on_click=lambda e, d=dev: self.page_ref.run_task(self._save_mqtt, d),
            )

        return self._section(
            t("lk_broker"),
            ft.Text(t("lk_broker_desc"), size=11, color=TEXT_SUB),
            line("A1", a1m),
            line("M1", m1m),
            ft.Divider(height=1, color=OUTLINE),
            host_in,
            ft.Row(spacing=8, controls=[port_in, user_in]),
            pw_in,
            ft.Row(
                [
                    btn(t("lk_broker_to_a1"), "a1"),
                    btn(t("lk_broker_to_m1"), "m1"),
                    btn(t("lk_broker_to_both"), "both"),
                ],
                alignment=ft.MainAxisAlignment.END,
                wrap=True,
            ),
        )

    async def _save_mqtt(self, dev: str):
        link = self.state.get("link")
        if link is None:
            return
        f = self.mqtt_form
        host = (f.get("host") or "").strip()
        if not host:
            self.note.value = t("lk_broker_need_host")
            self.note.color = RED
            self._safe_update()
            return
        pw = f.get("password") or ""
        pw_arg = pw if pw else None  # 留空表示保留设备上的原密码
        try:
            port = int(f.get("port") or 1883)
        except Exception:
            port = 1883
        targets = ("a1", "m1") if dev == "both" else (dev,)
        done, failed = [], []
        for d in targets:
            try:
                await asyncio.to_thread(
                    link.mqtt_write,
                    d,
                    host,
                    port,
                    f.get("user") or "",
                    pw_arg,
                    None,
                )
                done.append(d.upper())
            except Exception as ex:
                failed.append(f"{d.upper()}：{self._err_text(ex)}")
        if done:
            self.note.value = t("lk_broker_saved", d="、".join(done))
            self.note.color = GREEN
        if failed:
            self.note.value = "；".join(failed)
            self.note.color = RED
        self._safe_update()
        self.page_ref.run_task(self._reload_keep_note)

    async def _reload_keep_note(self):
        note, color = self.note.value, self.note.color
        try:
            data = await self._fetch_all()
            self._apply(*data)
        except Exception:
            pass
        self._render()
        self.note.value = note
        self.note.color = color
        self._safe_update()

    def _to_auto(self, e):
        """规则开关只决定固件是否算转速；风机还得在自动模式才被接管。"""
        link = self.state.get("link")
        if link is not None:
            link.send_a1("fan.mode.set", {"mode": "auto"})
        self.note.value = t("lk_switch_auto_sent")
        self.note.color = TEXT_SUB
        self._safe_update()

    # ------------------------------------------------------------------ 网络
    async def _fetch_all(self):
        """一次取齐：数据源配置、调速规则、实时状态、两台设备的 MQTT 段。"""
        link = self.state.get("link")
        if link is None:
            raise RuntimeError("no link")
        binding, linkage, status = await asyncio.gather(
            asyncio.to_thread(link.binding_read),
            asyncio.to_thread(link.linkage_read),
            asyncio.to_thread(link.binding_status_read),
        )
        mqtt: dict = {}
        for dev in ("a1", "m1"):
            try:
                mqtt[dev] = await asyncio.to_thread(link.mqtt_read, dev)
            except Exception:
                mqtt[dev] = {}
        return binding, linkage, status, mqtt

    def _apply(self, binding, linkage, status, mqtt):
        self.binding = binding if isinstance(binding, dict) else {}
        self.linkage = linkage if isinstance(linkage, dict) else {}
        self.status = status if isinstance(status, dict) else {}
        self.mqtt = mqtt or {"a1": {}, "m1": {}}
        a1m = self.mqtt.get("a1") or {}
        self.mqtt_form = {
            "host": a1m.get("host") or "",
            "port": str(a1m.get("port") or 1883),
            "user": a1m.get("user") or "",
            "password": "",
        }
        self.binding_keys = set(self.binding.keys())
        self.linkage_keys = set(self.linkage.keys())
        self.dirty_binding = False
        self.dirty_linkage = False

    async def _load(self):
        if self.state.get("demo_mode") or self.state.get("link") is None:
            self._render_error(t("lk_no_data"))
            self._safe_update()
            return
        try:
            data = await self._fetch_all()
        except Exception:
            self._render_error(t("lk_read_failed"))
            self._safe_update()
            return
        self._apply(*data)
        self._render()

    def _on_refresh(self, e):
        self._render_loading()
        self._safe_update()
        self.page_ref.run_task(self._load)

    async def _save_task(self):
        link = self.state.get("link")
        if link is None:
            return
        self.busy = True
        self._sync_bar()
        self._safe_update()
        err = ""
        if self.dirty_binding and self.binding:
            try:
                await asyncio.to_thread(
                    link.binding_write, self._prune(self.binding, self.binding_keys)
                )
                self.dirty_binding = False
            except Exception as ex:
                err = self._err_text(ex)
        if not err and self.dirty_linkage and self.linkage:
            try:
                await asyncio.to_thread(
                    link.linkage_write, self._prune(self.linkage, self.linkage_keys)
                )
                self.dirty_linkage = False
            except Exception as ex:
                err = self._err_text(ex)
        self.busy = False
        if err:
            self.note.value = err
            self.note.color = RED
            self._sync_bar()
            self._safe_update()
            return
        self.note.value = t("lk_saved")
        self.note.color = GREEN
        self.page_ref.run_task(self._reload_silent)

    async def _reload_silent(self):
        try:
            data = await self._fetch_all()
            self._apply(*data)
        except Exception:
            pass
        self._render()
        self.note.value = t("lk_saved")
        self.note.color = GREEN
        self._safe_update()

    @staticmethod
    def _prune(payload: dict, keys: set) -> dict:
        """只保留设备读回来过的键，避免把本基线没有的字段塞给固件。"""
        if not keys:
            return dict(payload)
        return {k: v for k, v in payload.items() if k in keys}

    def _on_save(self, e):
        self.page_ref.run_task(self._save_task)

    @staticmethod
    def _err_text(ex) -> str:
        code = str(getattr(ex, "kind", "") or "")
        if code == "conflict":
            return t("lk_conflict")
        if code in ("busy",):
            return t("lk_busy")
        if code in ("invalid_params",):
            return t("lk_invalid")
        if code in ("offline", "net"):
            return t("lk_offline")
        return t("lk_save_failed")

    # ------------------------------------------------------------------ 开关
    def _close(self, e=None):
        self.opacity = 0
        self.offset = ft.Offset(0, 0.06)
        self._safe_update()

        async def finish():
            await asyncio.sleep(T_BASE / 1000)
            if callable(self.on_close):
                try:
                    self.on_close()
                except Exception:
                    pass

        self.page_ref.run_task(finish)

    def play_intro(self):
        async def run():
            await asyncio.sleep(0.02)
            self.opacity = 1
            self.offset = ft.Offset(0, 0)
            self._safe_update()

        self.page_ref.run_task(run)

    def _safe_update(self):
        try:
            self.page_ref.update()
        except Exception:
            pass
