"""开屏：每次启动时的品牌动画。

不是加载遮罩——只在启动那一刻放一遍（约 1.4 秒），然后整屏淡出交给主界面或引导。
"""

import asyncio

import flet as ft

from i18n import t
from theme import PAGE_BG, TEXT_MAIN, TEXT_SUB

GREEN = "#1F8A5B"
MUTED = "#C6CCD6"


class SplashView(ft.Container):
    """播放顺序：logo 弹性放大淡入 → 名称上浮 → 副标题上浮 → 呼吸点起跑 → 整屏淡出。"""

    def __init__(self, page: ft.Page, on_done):
        super().__init__(expand=True, bgcolor=PAGE_BG)
        self.page_ref = page
        self.on_done = on_done

        self.logo = ft.Container(
            width=92,
            height=92,
            border_radius=30,
            bgcolor=GREEN,
            alignment=ft.Alignment.CENTER,
            opacity=0,
            scale=0.55,
            offset=ft.Offset(0, 0.03),
            animate_opacity=ft.Animation(430, ft.AnimationCurve.EASE_OUT),
            animate_scale=ft.Animation(780, ft.AnimationCurve.ELASTIC_OUT),
            animate_offset=ft.Animation(780, ft.AnimationCurve.ELASTIC_OUT),
            shadow=[
                ft.BoxShadow(
                    blur_radius=30, color="#331F8A5B", offset=ft.Offset(0, 12)
                )
            ],
            content=ft.Icon(ft.Icons.AIR, size=46, color="#FFFFFF"),
        )
        self.title = ft.Text(
            "airmate",
            size=25,
            weight=ft.FontWeight.W_700,
            color=TEXT_MAIN,
            opacity=0,
            offset=ft.Offset(0, 0.14),
            animate_opacity=ft.Animation(300, ft.AnimationCurve.EASE_OUT),
            animate_offset=ft.Animation(300, ft.AnimationCurve.EASE_OUT),
            text_align=ft.TextAlign.CENTER,
        )
        self.sub = ft.Text(
            t("splash_sub"),
            size=12,
            color=TEXT_SUB,
            opacity=0,
            offset=ft.Offset(0, 0.14),
            animate_opacity=ft.Animation(320, ft.AnimationCurve.EASE_OUT),
            animate_offset=ft.Animation(320, ft.AnimationCurve.EASE_OUT),
            text_align=ft.TextAlign.CENTER,
        )
        self.dots = [
            ft.Container(
                width=6,
                height=6,
                border_radius=999,
                bgcolor=GREEN if i == 0 else MUTED,
                opacity=0,
                animate_opacity=ft.Animation(150, ft.AnimationCurve.EASE_IN_OUT),
                animate_scale=ft.Animation(150, ft.AnimationCurve.EASE_IN_OUT),
            )
            for i in range(3)
        ]

        self.content = ft.Column(
            expand=True,
            horizontal_alignment=ft.CrossAxisAlignment.CENTER,
            alignment=ft.MainAxisAlignment.CENTER,
            spacing=0,
            controls=[
                self.logo,
                ft.Container(height=22),
                self.title,
                ft.Container(height=6),
                self.sub,
                ft.Container(height=34),
                ft.Row(
                    spacing=7,
                    alignment=ft.MainAxisAlignment.CENTER,
                    controls=self.dots,
                ),
            ],
        )

    async def play(self):
        self.page_ref.update()
        await asyncio.sleep(0.06)
        self.logo.opacity = 1
        self.logo.scale = 1
        self.logo.offset = ft.Offset(0, 0)
        self.page_ref.update()

        await asyncio.sleep(0.16)
        self.title.opacity = 1
        self.title.offset = ft.Offset(0, 0)
        self.page_ref.update()

        await asyncio.sleep(0.10)
        self.sub.opacity = 1
        self.sub.offset = ft.Offset(0, 0)
        self.page_ref.update()

        await asyncio.sleep(0.10)
        for d in self.dots:
            d.opacity = 1
        self.page_ref.update()

        # 三个点依次呼吸两轮，填住停留时间
        for _ in range(2):
            for d in self.dots:
                d.opacity = 1
                d.scale = 1.25
                self.page_ref.update()
                await asyncio.sleep(0.07)
                d.opacity = 0.45
                d.scale = 1.0
                self.page_ref.update()
                await asyncio.sleep(0.03)
        for d in self.dots:
            d.opacity = 1
            d.scale = 1.0
        self.page_ref.update()

        await asyncio.sleep(0.42)

        # 整屏淡出，交棒
        self.animate_opacity = ft.Animation(240, ft.AnimationCurve.EASE_IN)
        self.opacity = 0
        self.page_ref.update()
        await asyncio.sleep(0.27)

        if callable(self.on_done):
            self.on_done()
