"""配色、圆角、阴影、动画时长——所有视觉常量集中在这里，方便整体换肤。"""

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
