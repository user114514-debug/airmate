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


async def swap_value(page: ft.Page, ctrl, new_value: str, dy: float = 0.28, dur_out: float = 0.07, dur_in: float = 0.17):
    """Material 3 的内容替换：旧文字淡出并上移，新文字从下方淡入。

    出场 70ms / 入场 170ms，曲线 EASE_IN → EASE_OUT，跟页面 fade through
    同一套节奏。状态行、按钮文案、"查找设备 → 正在查找设备"这类切换都走它，
    不要直接改 .value —— 那是硬切，看起来干硬。
    出场刻意压得短：再长一点中间会空出一段没有文字的缝，反而更生硬。
    """
    if ctrl is None:
        return
    if getattr(ctrl, "value", None) == new_value:
        return
    try:
        ctrl.animate_opacity = ft.Animation(int(dur_out * 1000), ft.AnimationCurve.EASE_IN)
        ctrl.animate_offset = ft.Animation(int(dur_out * 1000), ft.AnimationCurve.EASE_IN)
        ctrl.opacity = 0
        ctrl.offset = ft.Offset(0, -dy)
        page.update()
    except Exception:
        return
    await asyncio.sleep(dur_out)

    try:
        ctrl.value = new_value
        ctrl.offset = ft.Offset(0, dy)
        ctrl.animate_opacity = ft.Animation(int(dur_in * 1000), ft.AnimationCurve.EASE_OUT)
        ctrl.animate_offset = ft.Animation(int(dur_in * 1000), ft.AnimationCurve.EASE_OUT)
        ctrl.opacity = 1
        ctrl.offset = ft.Offset(0, 0)
        page.update()
    except Exception:
        pass
    await asyncio.sleep(dur_in)


def soft_set(page: ft.Page, ctrl, new_value: str, dy: float = 0.35):
    """swap_value 的同步壳：文案一样就什么都不做，不一样就丢给 page 跑动画。"""
    if ctrl is None:
        return
    if getattr(ctrl, "value", None) == new_value:
        return
    page.run_task(swap_value, page, ctrl, new_value, dy)

