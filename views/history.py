"""历史页：App 自己给设备读数采样（Link 每 2 秒记一条，留最近 1 小时）。

固件不存历史曲线，所以这里不编数据：没有真实采样点就显示空态，
采样不够也先空着，等够 3 个点再画。
"""

from __future__ import annotations

import asyncio

import flet as ft

from i18n import t
from theme import CARD_BG, CARD_RADIUS, SHADOW_SOFT, TEXT_MAIN, TEXT_SUB

MUTED = "#9AA3B0"
BARS = 40


def _demo_series(n: int = 40) -> list[float]:
    """演示模式的假曲线：只有开了演示开关才走这里，界面上有黄条标明。"""
    import random

    random.seed(7)
    v, out = 30.0, []
    for _ in range(n):
        v = max(5.0, min(260.0, v + random.uniform(-18, 22)))
        out.append(v)
    return out


def _bucket(points: list[float], bars: int = BARS) -> list[float]:
    """把真实采样点等分进 bars 个桶，每桶取平均。"""
    if len(points) < 3:
        return []
    take = points[-(bars * 3) :] if len(points) >= bars * 3 else points
    n = len(take)
    if n <= bars:
        return list(take)
    out = []
    step = n / bars
    for i in range(bars):
        a = int(i * step)
        b = max(a + 1, int((i + 1) * step))
        chunk = take[a:b]
        out.append(sum(chunk) / len(chunk))
    return out


def _bar_color(v: float) -> str:
    if v < 35:
        return "#2E7D32"
    if v < 75:
        return "#8D6E00"
    if v < 115:
        return "#C25E00"
    return "#B3261E"


class HistoryView(ft.Column):
    def __init__(self, page: ft.Page, state: dict):
        super().__init__(spacing=14, scroll=ft.ScrollMode.AUTO, expand=True)
        self.page_ref = page
        self.state = state
        self.gen = state.get("ui_gen", 0)

        self.bars_holder = ft.Container(height=150)
        self.empty_icon = ft.Icon(ft.Icons.SHOW_CHART, size=30, color=MUTED)
        self.empty_title = ft.Text(
            t("hist_empty_title"), size=14, weight=ft.FontWeight.W_600, color=TEXT_MAIN
        )
        self.empty_desc = ft.Text(t("hist_empty_desc"), size=12, color=TEXT_SUB,
                                  text_align=ft.TextAlign.CENTER)
        self.empty = ft.Container(
            height=150,
            alignment=ft.Alignment.CENTER,
            content=ft.Column(
                spacing=8,
                horizontal_alignment=ft.CrossAxisAlignment.CENTER,
                controls=[self.empty_icon, self.empty_title, self.empty_desc],
            ),
        )

        self.peak_text = ft.Text("—", size=11, color=TEXT_SUB)
        chart = ft.Container(
            bgcolor=CARD_BG,
            border_radius=CARD_RADIUS,
            padding=16,
            height=240,
            shadow=[SHADOW_SOFT],
            content=ft.Column(
                spacing=10,
                controls=[
                    ft.Row(
                        alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                        controls=[
                            ft.Text(t("hist_chart"), size=13, color=TEXT_SUB),
                            self.peak_text,
                        ],
                    ),
                    self.bars_holder,
                    self.empty,
                ],
            ),
        )

        self.note_text = ft.Text(t("hist_note"), size=12, color=TEXT_SUB)
        note = ft.Container(
            bgcolor=CARD_BG,
            border_radius=CARD_RADIUS,
            padding=16,
            shadow=[SHADOW_SOFT],
            content=self.note_text,
        )

        self.controls = [
            ft.Text(
                t("hist_title"), size=20, weight=ft.FontWeight.W_600, color=TEXT_MAIN
            ),
            self._demo_banner(),
            chart,
            note,
        ]
        self._refresh()
        page.run_task(self._watch)

    def _demo_banner(self) -> ft.Control:
        if not self.state.get("demo_mode", False):
            return ft.Container(height=0)
        return ft.Container(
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

    # ---------- 刷新 ----------
    def _refresh(self):
        demo = bool(self.state.get("demo_mode", False))
        pts = [float(p) for p in (self.state.get("history") or [])]
        if demo:
            values = _demo_series()
            self.empty_desc.value = t("hist_empty_desc")
        else:
            values = _bucket(pts)
            self.empty_desc.value = (
                t("hist_empty_desc")
                if not self.state.get("m1_ready")
                else t("hist_sampling")
            )

        has_data = len(values) >= 3
        self.bars_holder.visible = has_data
        self.empty.visible = not has_data
        if demo and has_data:
            self.note_text.value = t("hist_note_demo")
        else:
            note = t("hist_note") if has_data else t("hist_note_off")
            if has_data and self.state.get("history_resumed"):
                note = f"{note} {t('hist_resumed')}"
            self.note_text.value = note
        if has_data:
            self.bars_holder.content = self._bars(values)
            self.peak_text.value = t("hist_peak", n=f"{max(values):.0f}")
        else:
            self.peak_text.value = "μg/m³"

    async def _watch(self):
        while self.state.get("ui_gen", 0) == self.gen:
            await asyncio.sleep(1.5)
            try:
                self._refresh()
                self.page_ref.update()
            except Exception:
                pass

    # ---------- 柱状图 ----------
    def _bars(self, values: list[float]) -> ft.Control:
        peak = max(values) or 1
        bars = []
        for v in values:
            ratio = min(1.0, v / peak)
            bars.append(
                ft.Container(
                    expand=True,
                    border_radius=ft.BorderRadius.only(top_left=3, top_right=3),
                    bgcolor=_bar_color(v),
                    height=max(4, 150 * ratio),
                    alignment=ft.Alignment.BOTTOM_CENTER,
                )
            )
        return ft.Row(
            spacing=3,
            vertical_alignment=ft.CrossAxisAlignment.END,
            controls=bars,
        )
