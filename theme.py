"""配色、圆角、阴影、动画时长——所有视觉常量集中在这里，方便整体换肤。"""

import asyncio

import flet as ft

# ---- 亮色：Material 3 色调分层（页面暗一档，卡片亮一档）----
PAGE_BG = "#F2F3F7"
CARD_BG = "#FFFFFF"
CARD_BG_ALT = "#E9EBF1"
TEXT_MAIN = "#15171C"
TEXT_SUB = "#6B7280"
OUTLINE = "#E3E5EC"

# ---- 圆角 / 阴影 ----
CARD_RADIUS = 20
PILL_RADIUS = 999
SHADOW_SOFT = ft.BoxShadow(blur_radius=12, color="#14000000", offset=ft.Offset(0, 3))
SHADOW_TINY = ft.BoxShadow(blur_radius=6, color="#0F000000", offset=ft.Offset(0, 1))

# ---- 动画时长（毫秒）----
T_FAST = 160
T_BASE = 260
T_SLOW = 420
T_STAGGER = 80          # 三卡错峰入场间隔

EASE = ft.AnimationCurve.EASE_IN_OUT_CUBIC

# ---- AQI 等级色（文字色, 底色）----
LEVELS = [
    (50, "优", "#2E7D32", "#E7F5E9"),
    (100, "良", "#8D6E00", "#FFF6D9"),
    (150, "轻度", "#C25E00", "#FFEEDD"),
    (200, "中度", "#B3261E", "#FDE3E1"),
    (300, "重度", "#6A1B9A", "#F1E4F7"),
    (500, "严重", "#5D2A1B", "#F3E3DC"),
]


def level_color(aqi: int):
    """返回 (等级名, 字色, 底色)"""
    for limit, name, fg, bg in LEVELS:
        if aqi <= limit:
            return name, fg, bg
    return LEVELS[-1][1], LEVELS[-1][2], LEVELS[-1][3]


def stagger_in(page: ft.Page, controls, interval: float = 0.055):
    """让一组控件错峰淡入上浮（首次进入某页时用）。

    finally 里无条件把每个控件归位并清掉动画属性：中途切页、界面重建把循环打断，
    也不会留下 opacity=0 的僵尸控件——这是这类"先设 0 再动画"最容易踩的坑。
    """
    live = []
    for c in controls:
        try:
            c.opacity = 0
            c.offset = ft.Offset(0, 0.045)
            c.animate_opacity = ft.Animation(T_BASE, EASE)
            c.animate_offset = ft.Animation(T_BASE, EASE)
        except Exception:
            continue
        live.append(c)
    if not live:
        return
    try:
        page.update()
    except Exception:
        pass

    async def run():
        try:
            for c in live:
                await asyncio.sleep(interval)
                try:
                    c.opacity = 1
                    c.offset = ft.Offset(0, 0)
                except Exception:
                    pass
                try:
                    page.update()
                except Exception:
                    return
        finally:
            for c in live:
                try:
                    c.opacity = 1
                    c.offset = ft.Offset(0, 0)
                    c.animate_opacity = None
                    c.animate_offset = None
                except Exception:
                    pass
            try:
                page.update()
            except Exception:
                pass

    page.run_task(run)

