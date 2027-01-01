"""首次使用引导：欢迎 → 选语言 → 连 A1 → 连 M1 → 开始使用。

转场用 Material 3 的 fade through：旧内容 90ms 淡出并轻微上移，
新内容 210ms 从下方淡入，跟主界面切页同一套节奏。

语言是强制的，A1 和 M1 都可以跳过。现在没有实物，连接是演示流程
（UI 上明写了），接真机后把 _scan/_connect 换成真实请求即可。
"""

from __future__ import annotations

import asyncio

import flet as ft

from i18n import lang, set_lang, t
from theme import TEXT_MAIN, TEXT_SUB

GREEN = "#1F8A5B"
BG = "#F2F3F7"
CARD = "#FFFFFF"
FILL = "#EEF0F5"
MUTED = "#9AA3B0"
AMBER = "#F5C542"
RED = "#B3261E"

STEPS = 4  # 语言 / A1 / M1 / 完成

# 两台设备开热点时的名字前缀（官方固件固定这样）
AP_NAME_KEYS = {"a1": "ob_ap_a1", "m1": "ob_ap_m1"}
WIFI_INTENT = "intent:#Intent;action=android.settings.WIFI_SETTINGS;end"


class OnboardingView(ft.Container):
    def __init__(self, page: ft.Page, state: dict, on_finish):
        super().__init__(
            expand=True,
            bgcolor=BG,
            padding=ft.Padding.only(left=24, right=24, top=30, bottom=24),
        )
        self.page_ref = page
        self.state = state
        self.on_finish = on_finish
        self.step = int(state.get("onb_step", 0) or 0)
        self.lang_choice = state.get("lang") or lang()
        self.phase = {
            "a1": state.get("onb_a1", "idle"),
            "m1": state.get("onb_m1", "idle"),
        }
        # 重建后已连上的就别再跳回扫描中
        for k in ("a1", "m1"):
            if self.phase[k] in ("scanning", "connecting"):
                self.phase[k] = "found"

        brand = ft.Row(
            spacing=10,
            vertical_alignment=ft.CrossAxisAlignment.CENTER,
            controls=[
                ft.Container(
                    width=32,
                    height=32,
                    border_radius=11,
                    bgcolor=GREEN,
                    alignment=ft.Alignment.CENTER,
                    content=ft.Icon(ft.Icons.AIR, size=17, color="#FFFFFF"),
                ),
                ft.Text("airmate", size=15, weight=ft.FontWeight.W_600, color=TEXT_MAIN),
            ],
        )

        self.dots = ft.Row(spacing=6, controls=[])
        self.body = ft.Container(expand=True, content=None)
        self.footer = ft.Column(spacing=10, controls=[])

        # 配网覆盖层：每台设备都能在引导里直接接进家用 WiFi，卡片按设备缓存
        self._wifi_cards: dict = {}
        self._wifi_which = "a1"
        self._overlay = ft.Container(
            expand=True,
            bgcolor=BG,
            visible=False,
            padding=ft.Padding.only(left=4, right=4, top=8, bottom=8),
        )

        self.content = ft.Stack(
            expand=True,
            controls=[
                ft.Column(
                    spacing=16,
                    expand=True,
                    controls=[brand, self.dots, self.body, self.footer],
                ),
                self._overlay,
            ],
        )
        self._render()

    # ---------- 渲染 ----------
    def _render(self):
        try:
            self.body.content = ft.Column(
                spacing=16,
                expand=True,
                controls=self._step_controls(),
            )
            self.footer.controls = self._footer_controls()
            self.dots.controls = self._dot_controls()
        except Exception as ex:  # noqa: BLE001
            self._log(f"render step={self.step}: {type(ex).__name__}: {ex}")

    def _step_controls(self) -> list[ft.Control]:
        s = self.step
        if s == 0:
            self._w_logo = ft.Container(
                width=96,
                height=96,
                border_radius=32,
                bgcolor=GREEN,
                alignment=ft.Alignment.CENTER,
                opacity=0,
                scale=0.72,
                animate_opacity=ft.Animation(320, ft.AnimationCurve.EASE_OUT),
                animate_scale=ft.Animation(700, ft.AnimationCurve.ELASTIC_OUT),
                shadow=[
                    ft.BoxShadow(
                        blur_radius=26,
                        color="#331F8A5B",
                        offset=ft.Offset(0, 10),
                    )
                ],
                content=ft.Icon(ft.Icons.AIR, size=44, color="#FFFFFF"),
            )
            self._w_title = ft.Text(
                t("ob_welcome_title"),
                size=23,
                weight=ft.FontWeight.W_700,
                color=TEXT_MAIN,
                text_align=ft.TextAlign.CENTER,
                opacity=0,
                offset=ft.Offset(0, 0.12),
                animate_opacity=ft.Animation(300, ft.AnimationCurve.EASE_OUT),
                animate_offset=ft.Animation(300, ft.AnimationCurve.EASE_OUT),
            )
            self._w_desc = ft.Text(
                t("ob_welcome_desc"),
                size=13,
                color=TEXT_SUB,
                text_align=ft.TextAlign.CENTER,
                opacity=0,
                offset=ft.Offset(0, 0.12),
                animate_opacity=ft.Animation(320, ft.AnimationCurve.EASE_OUT),
                animate_offset=ft.Animation(320, ft.AnimationCurve.EASE_OUT),
            )
            self.page_ref.run_task(self._welcome_intro)
            return [
                ft.Container(expand=True),
                ft.Column(
                    spacing=16,
                    horizontal_alignment=ft.CrossAxisAlignment.CENTER,
                    controls=[self._w_logo, self._w_title, self._w_desc],
                ),
                ft.Container(expand=True),
            ]

        if s == 1:
            return [
                ft.Container(height=6),
                ft.Text(
                    t("ob_lang_title"),
                    size=22,
                    weight=ft.FontWeight.W_700,
                    color=TEXT_MAIN,
                ),
                ft.Text(t("ob_lang_desc"), size=12, color=TEXT_SUB),
                ft.Row(
                    spacing=12,
                    controls=[
                        self._lang_tile("zh", "中文", "简体中文"),
                        self._lang_tile("en", "English", "English"),
                    ],
                ),
                ft.Container(expand=True),
            ]

        if s in (2, 3):
            which = "a1" if s == 2 else "m1"
            if which == "a1":
                title = t("ob_a1_title")
                desc = t("ob_a1_desc")
                name = t("ob_a1_name")
                ip = (
                    (self.state.get("dev") or {}).get("a1", {}).get("host")
                    or "192.168.0.1"
                )
                icon = ft.Icons.AIR
            else:
                title = t("ob_m1_title")
                desc = t("ob_m1_desc")
                name = t("ob_m1_name")
                ip = (
                    (self.state.get("dev") or {}).get("m1", {}).get("host")
                    or "10.0.0.1"
                )
                icon = ft.Icons.SENSORS

            phase = self.phase[which]
            if phase == "idle":
                err = self.state.get(f"onb_{which}_err") or ""
                if err:
                    status, dot_color = err, RED
                else:
                    status, dot_color = "—", "#D5DAE3"
            elif phase == "scanning":
                status, dot_color = t("ob_scanning"), AMBER
            elif phase == "found":
                status, dot_color = t("ob_found", name=name, ip=ip), GREEN
            elif phase == "connecting":
                status, dot_color = t("ob_connecting"), AMBER
            elif phase == "failed":
                err = self.state.get(f"onb_{which}_err") or t("ob_failed")
                status, dot_color = f"{t('ob_failed')} · {err}", RED
            else:
                status, dot_color = t("ob_connected"), GREEN

            tail: list[ft.Control] = []
            tail = [
                ft.Row(
                    [
                        ft.TextButton(
                            t("wifi_configure_for", name=name),
                            on_click=lambda e, w=which: self._open_wifi(w),
                        )
                    ]
                )
            ]

            return [
                ft.Container(height=6),
                ft.Text(title, size=22, weight=ft.FontWeight.W_700, color=TEXT_MAIN),
                ft.Text(desc, size=12, color=TEXT_SUB),
                ft.Container(
                    padding=18,
                    border_radius=18,
                    bgcolor=CARD,
                    shadow=[
                        ft.BoxShadow(
                            blur_radius=12,
                            color="#14000000",
                            offset=ft.Offset(0, 3),
                        )
                    ],
                    content=ft.Row(
                        spacing=14,
                        vertical_alignment=ft.CrossAxisAlignment.CENTER,
                        controls=[
                            ft.Container(
                                width=46,
                                height=46,
                                border_radius=14,
                                bgcolor="#DCF0E4" if phase != "idle" else FILL,
                                alignment=ft.Alignment.CENTER,
                                content=ft.Icon(
                                    icon,
                                    size=22,
                                    color=GREEN if phase != "idle" else MUTED,
                                ),
                            ),
                            ft.Column(
                                spacing=3,
                                expand=True,
                                controls=[
                                    ft.Text(
                                        name,
                                        size=15,
                                        weight=ft.FontWeight.W_600,
                                        color=TEXT_MAIN,
                                    ),
                                    ft.Text(status, size=12, color=TEXT_SUB),
                                ],
                            ),
                            ft.Container(
                                width=8,
                                height=8,
                                border_radius=999,
                                bgcolor=dot_color,
                            ),
                        ],
                    ),
                ),
                ft.Text(t("ob_demo_note"), size=11, color=MUTED),
                self._ap_block(which),
                *tail,
                ft.Container(expand=True),
            ]

        # 完成
        return [
            ft.Container(expand=True),
            ft.Column(
                spacing=16,
                horizontal_alignment=ft.CrossAxisAlignment.CENTER,
                controls=[
                    ft.Container(
                        width=88,
                        height=88,
                        border_radius=44,
                        bgcolor="#DCF0E4",
                        alignment=ft.Alignment.CENTER,
                        content=ft.Icon(ft.Icons.CHECK, size=42, color=GREEN),
                    ),
                    ft.Text(
                        t("ob_done_title"),
                        size=23,
                        weight=ft.FontWeight.W_700,
                        color=TEXT_MAIN,
                    ),
                    ft.Text(
                        t("ob_done_desc"),
                        size=13,
                        color=TEXT_SUB,
                        text_align=ft.TextAlign.CENTER,
                    ),
                ],
            ),
            ft.Container(expand=True),
        ]

    def _ap_block(self, which: str) -> ft.Control:
        """连接步骤的 Wi-Fi 提示条。

        Android 上给一个直达系统 Wi-Fi 页的按钮，省得用户自己翻设置去找热点；
        桌面端没有无线网卡，只提示这件事得在手机上做。
        """
        ap = t(AP_NAME_KEYS.get(which, "ob_ap_a1"))
        android = (
            getattr(self.page_ref, "platform", None) == ft.PagePlatform.ANDROID
        )
        inner: list[ft.Control] = [
            ft.Row(
                spacing=8,
                vertical_alignment=ft.CrossAxisAlignment.CENTER,
                controls=[
                    ft.Icon(ft.Icons.WIFI, size=15, color=MUTED),
                    ft.Text(
                        t("wifi_open_hint", name=ap)
                        if android
                        else t("wifi_desktop_hint", name=ap),
                        size=11,
                        color=TEXT_SUB,
                        expand=True,
                    ),
                ],
            )
        ]
        if android:
            inner.append(
                ft.TextButton(
                    t("wifi_open_settings"), on_click=self._open_wifi_settings
                )
            )
        return ft.Container(
            padding=ft.Padding.symmetric(horizontal=14, vertical=10),
            border_radius=14,
            bgcolor=FILL,
            content=ft.Column(spacing=2, controls=inner),
        )

    def _open_wifi_settings(self, e=None):
        """跳到系统 Wi-Fi 页面，让用户去连设备热点。

        Android 的 url_launcher 能解析 intent: 形式，所以用 ACTION_WIFI_SETTINGS
        直接落到 Wi-Fi 列表；桌面端不显示这个按钮，万一失效提示条里也写了手动路径。
        """
        try:
            self.page_ref.launch_url(WIFI_INTENT)
        except Exception:
            pass

    def _lang_tile(self, code: str, label: str, sub: str) -> ft.Control:
        on = self.lang_choice == code
        return ft.Container(
            expand=True,
            padding=18,
            border_radius=18,
            bgcolor="#DCF0E4" if on else CARD,
            shadow=[
                ft.BoxShadow(blur_radius=12, color="#14000000", offset=ft.Offset(0, 3))
            ],
            animate=ft.Animation(180, ft.AnimationCurve.EASE_OUT),
            on_click=lambda e: self._pick_lang(code),
            content=ft.Column(
                spacing=6,
                horizontal_alignment=ft.CrossAxisAlignment.CENTER,
                controls=[
                    ft.Icon(
                        ft.Icons.CHECK if on else ft.Icons.CIRCLE,
                        size=18,
                        color=GREEN if on else MUTED,
                    ),
                    ft.Text(label, size=18, weight=ft.FontWeight.W_600, color=TEXT_MAIN),
                    ft.Text(sub, size=11, color=TEXT_SUB),
                ],
            ),
        )

    def _dot_controls(self) -> list[ft.Control]:
        if self.step <= 0:
            return [ft.Container(height=1)]
        idx = max(1, min(self.step, STEPS))
        out = []
        for i in range(1, STEPS + 1):
            on = i == idx
            done = i < idx
            out.append(
                ft.Container(
                    width=18 if on else 7,
                    height=7,
                    border_radius=999,
                    bgcolor=GREEN if (on or done) else "#D5DAE3",
                    animate=ft.Animation(220, ft.AnimationCurve.EASE_OUT),
                )
            )
        out.append(ft.Container(expand=True))
        out.append(
            ft.Text(t("ob_step", n=idx), size=11, color=MUTED)
        )
        return out

    def _primary(self, label: str, on_click, enabled: bool = True) -> ft.Control:
        btn = ft.FilledButton(
            content=ft.Text(
                label, size=15, weight=ft.FontWeight.W_600, color="#FFFFFF"
            ),
            on_click=on_click if enabled else None,
            disabled=not enabled,
            height=50,
            expand=True,
            style=ft.ButtonStyle(
                bgcolor=GREEN,
                shape=ft.RoundedRectangleBorder(radius=999),
                padding=ft.Padding.symmetric(horizontal=24, vertical=12),
            ),
        )
        # 外面套一层 Row：Column 里子控件的 expand 是纵向，套 Row 才能横向撑满
        return ft.Row([btn], spacing=0)

    def _go(self, step: int):
        """点按钮统一走这里：事件回调是同步的，得把协程交给 page 去跑。"""
        self.page_ref.run_task(self._goto, step)

    def _footer_controls(self) -> list[ft.Control]:
        s = self.step
        if s == 0:
            return [self._primary(t("ob_get_started"), lambda e: self._go(1))]
        if s == 1:
            return [
                self._primary(
                    t("ob_next"),
                    lambda e: self._go(2),
                    enabled=self.lang_choice is not None,
                ),
                ft.Row(
                    alignment=ft.MainAxisAlignment.CENTER,
                    controls=[
                        ft.TextButton(t("ob_back"), on_click=lambda e: self._go(0))
                    ],
                ),
            ]
        if s in (2, 3):
            which = "a1" if s == 2 else "m1"
            phase = self.phase[which]
            if phase == "connected":
                label, action = t("ob_next"), lambda e: self._go(s + 1)
            elif phase == "found":
                label = t("ob_connect")
                action = lambda e: self.page_ref.run_task(self._connect, which)
            elif phase == "connecting":
                label, action = t("ob_connecting"), None
            elif phase == "scanning":
                label, action = t("ob_scanning"), None
            elif phase == "failed":
                label = t("ob_retry")
                action = lambda e: self.page_ref.run_task(self._connect, which)
            else:
                label = t("ob_find_device")
                action = lambda e: self.page_ref.run_task(self._scan, which)
            return [
                self._primary(label, action, enabled=action is not None),
                ft.Row(
                    alignment=ft.MainAxisAlignment.CENTER,
                    spacing=4,
                    controls=[
                        ft.TextButton(
                            t("ob_skip"), on_click=lambda e: self._go(s + 1)
                        ),
                        ft.TextButton(
                            t("ob_back"), on_click=lambda e: self._go(s - 1)
                        ),
                    ],
                ),
            ]
        return [self._primary(t("ob_enter"), lambda e: self._finish())]

    # ---------- 流程 ----------
    async def _goto(self, step: int):
        self.state["onb_step"] = step
        self.body.animate_opacity = ft.Animation(90, ft.AnimationCurve.EASE_IN)
        self.body.animate_offset = ft.Animation(90, ft.AnimationCurve.EASE_IN)
        self.footer.animate_opacity = ft.Animation(90, ft.AnimationCurve.EASE_IN)
        self.body.opacity = 0
        self.body.offset = ft.Offset(0, -0.02)
        self.footer.opacity = 0
        self.page_ref.update()
        await asyncio.sleep(0.09)

        self.step = step
        self._render()
        self.body.offset = ft.Offset(0, 0.02)
        self.body.animate_opacity = ft.Animation(210, ft.AnimationCurve.EASE_OUT)
        self.body.animate_offset = ft.Animation(210, ft.AnimationCurve.EASE_OUT)
        self.footer.animate_opacity = ft.Animation(210, ft.AnimationCurve.EASE_OUT)
        self.body.opacity = 1
        self.body.offset = ft.Offset(0, 0)
        self.footer.opacity = 1
        self.page_ref.update()
        await asyncio.sleep(0.22)

    async def _welcome_intro(self):
        """欢迎页入场：logo 弹性放大，标题与说明依次上浮。

        控件刚在 _step_controls 里重建，要晚一帧才挂得上，所以先等一小段再动；
        中途翻页（step 变了）就整段作废，别对着旧控件写值。
        """
        logo = getattr(self, "_w_logo", None)
        title = getattr(self, "_w_title", None)
        desc = getattr(self, "_w_desc", None)
        if logo is None or title is None or desc is None:
            return
        await asyncio.sleep(0.05)
        if self.step != 0:
            return
        self.page_ref.update()
        logo.opacity = 1
        logo.scale = 1
        self.page_ref.update()

        await asyncio.sleep(0.18)
        if self.step != 0:
            return
        title.opacity = 1
        title.offset = ft.Offset(0, 0)
        self.page_ref.update()

        await asyncio.sleep(0.10)
        if self.step != 0:
            return
        desc.opacity = 1
        desc.offset = ft.Offset(0, 0)
        self.page_ref.update()

    def _pick_lang(self, code: str):
        if self.lang_choice == code:
            return
        self.lang_choice = code
        self.state["lang"] = code
        set_lang(code)
        self._render()
        self.page_ref.update()

    # ---------- 配网（A1 连上后才知道 MAC，正是配网时机）----------
    def _open_wifi(self, which: str = "a1"):
        self._wifi_which = "m1" if which == "m1" else "a1"
        card = self._wifi_cards.get(self._wifi_which)
        if card is None:
            from views.wifi import WifiCard

            card = WifiCard(
                self.page_ref,
                self.state,
                on_done=self._on_wifi_done,
                compact=True,
                which=self._wifi_which,
            )
            self._wifi_cards[self._wifi_which] = card
        title = t("ob_a1_name") if self._wifi_which == "a1" else t("ob_m1_name")
        self._overlay.content = ft.Column(
            spacing=10,
            expand=True,
            scroll=ft.ScrollMode.AUTO,
            controls=[
                ft.Row(
                    spacing=4,
                    vertical_alignment=ft.CrossAxisAlignment.CENTER,
                    controls=[
                        ft.IconButton(ft.Icons.CLOSE, on_click=self._close_wifi),
                        ft.Text(
                            f"{t('wifi_configure')} · {title}",
                            size=16,
                            weight=ft.FontWeight.W_600,
                            color=TEXT_MAIN,
                        ),
                    ],
                ),
                card,
            ],
        )
        self._overlay.visible = True
        self.page_ref.update()

    def _close_wifi(self, e=None):
        self._overlay.visible = False
        self.page_ref.update()

    def _on_wifi_done(self, ssid: str, ip: str):
        # 引导阶段不切地址：手机还挂在设备热点上，新 IP 在路由器网段，切了会连不上
        which = self._wifi_which
        self.state[f"{which}_provisioned"] = True
        self.state[f"{which}_ssid"] = ssid
        self._ap_hint = ip or ""
        self.state["onb_wifi_ip_" + which] = ip or ""
        try:
            self._render()
            self.page_ref.update()
        except Exception:
            pass

    async def _scan(self, which: str):
        """真扫本网段找设备，扫到就直接填地址、写配置、探通。

        引导阶段手机可能还挂在设备热点上：那时扫到的只会是设备自己的热点地址
        （A1 是 192.168.0.1），不是路由器分配的地址。这种情况如实提示用户切回
        家里 WiFi，不把热点地址当成最终地址存下来。
        """
        self.phase[which] = "scanning"
        self.state[f"onb_{which}"] = "scanning"
        self.state[f"onb_{which}_err"] = ""
        self._render()
        self.page_ref.update()

        link = self.state.get("link")
        res: dict = {}
        if link is not None:
            try:
                res = await asyncio.to_thread(link.scan)
            except Exception as ex:  # noqa: BLE001
                self._log(f"scan {which}: {type(ex).__name__}: {ex}")
                res = {}
        devices = res.get("devices") or []
        hits = [d for d in devices if which in (d.get("model") or "")]
        if not hits and len(devices) == 1:
            # 有些固件的 model 字段是空的，只有一台时按用户选的那台算
            hits = devices

        if not hits:
            self.phase[which] = "idle"
            self.state[f"onb_{which}"] = "idle"
            self.state[f"onb_{which}_err"] = (
                t("ob_scan_no_lan")
                if not res.get("prefix")
                else t("ob_scan_none", p=res.get("prefix") or "")
            )
            self._render()
            self.page_ref.update()
            return

        dev = hits[0]
        host = dev.get("host") or ""
        sock_ip = f"192.168.0.1" if which == "a1" else "10.0.0.1"
        if host.split(":")[0] == sock_ip:
            # 还是设备自己的热点地址，说明手机连着热点，没切回家里的路由器
            self.phase[which] = "idle"
            self.state[f"onb_{which}"] = "idle"
            self.state[f"onb_{which}_err"] = t("ob_scan_hotspot")
            self._render()
            self.page_ref.update()
            return

        # 地址写进配置并重建客户端，然后再探一次，通了才算 connected
        patch = self.state.get("patch_host")
        if callable(patch):
            try:
                patch(which, host)
            except Exception as ex:  # noqa: BLE001
                self._log(f"patch_host {which}: {type(ex).__name__}: {ex}")
        await self._connect(which)

    async def _connect(self, which: str):
        self.phase[which] = "connecting"
        self.state[f"onb_{which}"] = "connecting"
        self._render()
        self.page_ref.update()
        # 真的去探一次设备（GET /api/v1/status），没通就如实报错，不假装连上
        probe = self.state.get("probe")
        err = t("ob_failed")
        if callable(probe):
            try:
                # 这里刻意同步调用：探测最长几秒，to_thread 在部分环境下不返回，
                # 宁可让界面短暂停顿，也要保证状态机一定能收尾。
                err = probe(which)
            except Exception as ex:  # noqa: BLE001
                err = t("ob_failed")
                self._log(f"probe {which}: {type(ex).__name__}: {ex}")
        if err:
            self.phase[which] = "failed"
            self.state[f"onb_{which}"] = "failed"
            self.state[f"onb_{which}_err"] = err
            self._render()
            self.page_ref.update()
            return
        self.phase[which] = "connected"
        self.state[f"onb_{which}"] = "connected"
        self.state[f"onb_{which}_err"] = ""
        self._render()
        self.page_ref.update()

    @staticmethod
    def _log(msg: str):
        """只写到项目里的临时文件，方便排查引导流程的异常。"""
        try:
            from pathlib import Path

            p = Path(__file__).resolve().parent.parent / "_onb.log"
            with p.open("a", encoding="utf-8") as f:
                f.write(msg + "\n")
        except Exception:
            pass

    def _finish(self):
        self.on_finish(
            {
                "a1": self.phase["a1"] == "connected",
                "m1": self.phase["m1"] == "connected",
            }
        )
