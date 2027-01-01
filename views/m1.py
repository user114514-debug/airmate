"""M1 检测仪页：只显示 M1 自己的真实读数，没连上就整页空态，不拿假数字糊弄。

字段取自 M1 固件 status（device_status.c encode_m1）：
    pm25, formaldehyde(mg/m³), temperature, humidity,
    scd40.co2_ppm（没有就用 co2_display.mcu_co2_ppm）, barometer.pressure_hpa
"""

from __future__ import annotations

import asyncio
import time

import flet as ft

from i18n import t
from theme import CARD_BG, CARD_RADIUS, SHADOW_SOFT, TEXT_MAIN, TEXT_SUB
from views.home import tween_number

GREEN = "#1F8A5B"
RED = "#B3261E"
MUTED = "#9AA3B0"
FILL = "#F0F2F6"

# (i18n 键, state["m1"] 里的键, 单位, 圆点色, 数值格式)
ROWS = [
    ("f_pm25", "pm25", "μg/m³", "#2E7D32", "{:.0f}"),
    ("f_hcho", "hcho", "mg/m³", "#8D6E00", "{:.3f}"),
    ("f_co2", "co2", "ppm", "#1F5FA8", "{:.0f}"),
    ("f_temp", "temp", "℃", "#B3261E", "{:.1f}"),
    ("f_humidity", "humidity", "%", "#00796B", "{:.0f}"),
    ("f_pressure", "pressure", "hPa", "#6A1B9A", "{:.1f}"),
]


class M1View(ft.Column):
    def __init__(self, page: ft.Page, state: dict):
        super().__init__(spacing=14, scroll=ft.ScrollMode.AUTO, expand=True)
        self.page_ref = page
        self.state = state
        self.gen = state.get("ui_gen", 0)
        self.ready = bool(state.get("m1_online", False))

        self.sub = ft.Text(t("m1_sub"), size=12, color=TEXT_SUB)
        head = ft.Column(
            spacing=2,
            controls=[
                ft.Text(
                    t("m1_title"), size=20, weight=ft.FontWeight.W_600, color=TEXT_MAIN
                ),
                self.sub,
            ],
        )

        self.dot = ft.Container(width=7, height=7, border_radius=999, bgcolor=GREEN)
        self.status_text = ft.Text(t("connected"), size=12, color=TEXT_SUB)
        self.updated_text = ft.Text(t("just_now"), size=12, color=TEXT_SUB)
        status_card = ft.Container(
            bgcolor=CARD_BG,
            border_radius=CARD_RADIUS,
            padding=14,
            shadow=[SHADOW_SOFT],
            content=ft.Row(
                alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                controls=[
                    ft.Row(spacing=8, controls=[self.dot, self.status_text]),
                    self.updated_text,
                ],
            ),
        )

        # 每张卡的值都是一个 Text，实时改写
        self.tiles: dict[str, tuple[ft.Text, str]] = {}
        # 上一帧读数：插值起点只能存在界面侧，读 STATE 会拿到已写好的终值
        self._vals_last: dict[str, float] = {}
        self.grid = ft.Row(
            wrap=True,
            spacing=12,
            run_spacing=12,
            controls=[self._tile(*r) for r in ROWS],
        )

        self.offline = ft.Container(
            bgcolor=CARD_BG,
            border_radius=CARD_RADIUS,
            padding=24,
            shadow=[SHADOW_SOFT],
            content=ft.Column(
                spacing=8,
                horizontal_alignment=ft.CrossAxisAlignment.CENTER,
                controls=[
                    ft.Container(
                        width=64,
                        height=64,
                        border_radius=32,
                        bgcolor=FILL,
                        alignment=ft.Alignment.CENTER,
                        content=ft.Icon(ft.Icons.LINK_OFF, size=28, color=MUTED),
                    ),
                    ft.Container(height=2),
                    ft.Text(
                        t("m1_empty_title"),
                        size=17,
                        weight=ft.FontWeight.W_600,
                        color=TEXT_MAIN,
                    ),
                    ft.Text(
                        t("m1_empty_desc"),
                        size=12,
                        color=TEXT_SUB,
                        text_align=ft.TextAlign.CENTER,
                    ),
                    ft.Container(height=6),
                    ft.Container(
                        bgcolor=GREEN,
                        border_radius=999,
                        padding=ft.Padding.symmetric(horizontal=22, vertical=11),
                        on_click=self._goto_settings,
                        content=ft.Text(
                            t("goto_settings"),
                            size=13,
                            color="#FFFFFF",
                            weight=ft.FontWeight.W_600,
                        ),
                    ),
                ],
            ),
        )

        demo_banner = (
            ft.Container(
                bgcolor="#FFF6E0",
                border_radius=10,
                padding=ft.Padding.symmetric(horizontal=10, vertical=6),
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

        self.controls = [head, demo_banner, status_card, self.offline, self.grid]
        self._apply(self.ready)
        page.run_task(self._watch)

    # ---------- 空态 / 数据态 ----------
    def _apply(self, ready: bool):
        self.grid.visible = ready
        self.offline.visible = not ready
        if ready:
            self.dot.bgcolor = GREEN
            self.status_text.value = t("connected")
            self.sub.value = t("m1_sub")
            self._sync_values()
            self._set_updated()
        else:
            self.dot.bgcolor = RED
            self.status_text.value = t("disconnected")
            self.updated_text.value = t("no_data")
            self.sub.value = t("m1_sub_off")

    def _sync_values(self):
        data = self.state.get("m1") or {}
        fresh = bool(data.get("sensor_valid"))
        for i18n_key, data_key, _unit, _color, fmt in ROWS:
            ctrl = self.tiles.get(i18n_key)
            if not ctrl:
                continue
            val = data.get(data_key)
            if val is None or not fresh:
                ctrl[0].value = "—"
                self._vals_last.pop(data_key, None)
            else:
                try:
                    num = float(val)
                    ctrl[0].value = fmt.format(num)
                    self._vals_last[data_key] = num
                except Exception:
                    ctrl[0].value = "—"
                    self._vals_last.pop(data_key, None)
        self.status_text.value = t("connected") if fresh else t("m1_sensor_wait")

    async def _animate_values(self):
        """读数变化用插值滚动，别一帧硬跳。

        六项一起跑，时长 0.55s，短于 1.2s 的刷新周期，不会叠在一起打。
        """
        data = self.state.get("m1") or {}
        if not data.get("sensor_valid"):
            self._vals_last.clear()
            return
        tasks = []
        for i18n_key, data_key, _unit, _color, fmt in ROWS:
            ctrl = self.tiles.get(i18n_key)
            val = data.get(data_key)
            if not ctrl or val is None:
                continue
            try:
                target = float(val)
            except Exception:
                continue
            start = self._vals_last.get(data_key)
            self._vals_last[data_key] = target
            if start is None or abs(target - start) < 1e-9:
                ctrl[0].value = fmt.format(target)
                continue
            tasks.append(
                tween_number(
                    self.page_ref,
                    ctrl[0],
                    start,
                    target,
                    fmt.format,
                    duration=0.55,
                )
            )
        if tasks:
            await asyncio.gather(*tasks)
        self.status_text.value = t("connected")

    def _set_updated(self):
        ts = float((self.state.get("m1") or {}).get("ts") or 0)
        if not ts:
            self.updated_text.value = t("no_data")
            return
        secs = int(time.time() - ts)
        self.updated_text.value = t("just_now") if secs < 3 else t("secs_ago", n=secs)

    async def _watch(self):
        n = 0
        while self.state.get("ui_gen", 0) == self.gen:
            await asyncio.sleep(0.4)
            n += 1
            ready = bool(self.state.get("m1_online", False))
            if ready != self.ready:
                self.ready = ready
                self._apply(ready)
                try:
                    self.page_ref.update()
                except Exception:
                    pass
            elif ready and n % 3 == 0:
                # 每 1.2 秒刷新真实读数与"X 秒前"
                await self._animate_values()
                self._set_updated()
                try:
                    self.page_ref.update()
                except Exception:
                    pass

    def _goto_settings(self, e):
        go = self.state.get("goto")
        if go:
            go(3)

    # ---------- 读数卡 ----------
    def _tile(self, key: str, data_key: str, unit: str, color: str, fmt: str) -> ft.Control:
        value = ft.Text("—", size=28, weight=ft.FontWeight.W_600, color=TEXT_MAIN)
        self.tiles[key] = (value, fmt)
        return ft.Container(
            width=160,
            bgcolor=CARD_BG,
            border_radius=CARD_RADIUS,
            padding=16,
            shadow=[SHADOW_SOFT],
            content=ft.Column(
                spacing=6,
                controls=[
                    ft.Row(
                        spacing=6,
                        controls=[
                            ft.Container(
                                width=6, height=6, border_radius=999, bgcolor=color
                            ),
                            ft.Text(t(key), size=12, color=TEXT_SUB),
                        ],
                    ),
                    value,
                    ft.Text(unit, size=11, color=TEXT_SUB),
                ],
            ),
        )
