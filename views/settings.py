"""设置页：联动、动效、语言、设备信息（接真机后写配置）。"""

from __future__ import annotations

import asyncio

import flet as ft

from i18n import lang, set_lang, t
from theme import CARD_BG, CARD_RADIUS, SHADOW_SOFT, TEXT_MAIN, TEXT_SUB, soft_set
from views.linkage import LinkagePanel

GREEN = "#1F8A5B"
RED = "#B3261E"


class SettingsView(ft.Column):
    def __init__(self, page: ft.Page, state: dict):
        super().__init__(spacing=14, scroll=ft.ScrollMode.AUTO, expand=True)
        self.page_ref = page
        self.state = state
        self.gen = state.get("ui_gen", 0)

        # ---- 联动与配对（真实入口：点进去读写设备的 binding / linkage）----
        a1d = (state.get("dev") or {}).get("a1") or {}
        bs = a1d.get("bind_status") or {}
        lk_state = bs.get("linkage_status") or ""
        entry_key = {
            "active": "lk_entry_active",
            "disabled": "lk_entry_disabled",
            "sensor_failed": "lk_entry_failed",
        }.get(lk_state, "lk_entry_hint")
        settings_card = ft.Container(
            bgcolor=CARD_BG,
            border_radius=CARD_RADIUS,
            padding=ft.Padding.symmetric(horizontal=18, vertical=14),
            shadow=[SHADOW_SOFT],
            on_click=self._open_linkage,
            content=ft.Row(
                alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                vertical_alignment=ft.CrossAxisAlignment.CENTER,
                controls=[
                    ft.Column(
                        spacing=2,
                        expand=True,
                        controls=[
                            ft.Text(t("lk_title"), size=14, color=TEXT_MAIN),
                            ft.Text(t(entry_key), size=11, color=TEXT_SUB),
                        ],
                    ),
                    ft.Icon(ft.Icons.CHEVRON_RIGHT, size=20, color=TEXT_SUB),
                ],
            ),
        )

        # ---- 动效 ----
        self.num_style_label = ft.Text(
            t(
                {
                    "tween": "motion_hint_smooth",
                    "odometer": "motion_hint_odometer",
                    "none": "motion_hint_off",
                }.get(state.get("num_style", "tween"), "motion_hint_smooth")
            ),
            size=11,
            color=TEXT_SUB,
        )
        num_seg = ft.SegmentedButton(
            selected=[state.get("num_style", "tween")],
            segments=[
                ft.Segment(value="tween", label=ft.Text(t("motion_smooth"))),
                ft.Segment(value="odometer", label=ft.Text(t("motion_odometer"))),
                ft.Segment(value="none", label=ft.Text(t("motion_off"))),
            ],
            on_change=self._on_num_style,
        )
        style_card = ft.Container(
            bgcolor=CARD_BG,
            border_radius=CARD_RADIUS,
            padding=16,
            shadow=[SHADOW_SOFT],
            content=ft.Column(
                spacing=10,
                controls=[
                    ft.Text(t("motion"), size=13, color=TEXT_SUB),
                    self.num_style_label,
                    num_seg,
                ],
            ),
        )

        # ---- 语言 ----
        lang_seg = ft.SegmentedButton(
            selected=[lang()],
            segments=[
                ft.Segment(value="zh", label=ft.Text("中文")),
                ft.Segment(value="en", label=ft.Text("English")),
            ],
            on_change=self._on_lang,
        )
        lang_card = ft.Container(
            bgcolor=CARD_BG,
            border_radius=CARD_RADIUS,
            padding=16,
            shadow=[SHADOW_SOFT],
            content=ft.Column(
                spacing=10,
                controls=[
                    ft.Text(t("language"), size=13, color=TEXT_SUB),
                    ft.Text(t("language_desc"), size=11, color=TEXT_SUB),
                    lang_seg,
                ],
            ),
        )

        # ---- 设备（真实状态 + 可改地址）----
        dev = state.get("dev") or {}
        a1 = dev.get("a1") or {}
        m1d = dev.get("m1") or {}
        self.a1_status = ft.Text("", size=13, color=TEXT_MAIN)
        self.m1_status = ft.Text("", size=13, color=TEXT_MAIN)
        self.a1_field = ft.TextField(
            label=t("a1_addr"),
            hint_text=t("a1_addr_hint"),
            value=a1.get("host") or "",
            dense=True,
            text_size=13,
            border_radius=10,
        )
        self.m1_field = ft.TextField(
            label=t("m1_addr"),
            hint_text=t("m1_addr_hint"),
            value=m1d.get("host") or "",
            dense=True,
            text_size=13,
            border_radius=10,
        )
        self.save_note = ft.Text("", size=11, color=TEXT_SUB)
        self.scan_note = ft.Text("", size=11, color=TEXT_SUB)
        self.scan_box = ft.Column(spacing=6, visible=False, controls=[])
        self.scanning = False
        self.scan_btn = ft.TextButton(
            content=ft.Text(t("device_find"), size=13),
            on_click=self._on_scan,
        )
        self.save_btn = ft.FilledButton(
            content=ft.Text(t("save_connect"), size=13),
            on_click=self._save_hosts,
            style=ft.ButtonStyle(
                bgcolor=GREEN,
                color="#FFFFFF",
                shape=ft.RoundedRectangleBorder(radius=10),
            ),
        )

        device_card = ft.Container(
            bgcolor=CARD_BG,
            border_radius=CARD_RADIUS,
            padding=16,
            shadow=[SHADOW_SOFT],
            content=ft.Column(
                spacing=10,
                controls=[
                    ft.Text(t("device"), size=13, color=TEXT_SUB),
                    self.a1_status,
                    self.a1_field,
                    self.m1_status,
                    self.m1_field,
                    ft.Row(
                        [self.scan_btn, self.save_btn],
                        alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                    ),
                    self.scan_box,
                    self.scan_note,
                    self.save_note,
                    ft.Text(t("m1_lock_note"), size=11, color=TEXT_SUB),
                    ft.Text(t("dhcp_hint"), size=11, color=TEXT_SUB),
                ],
            ),
        )
        self._refresh_dev_text()
        page.run_task(self._watch_dev)

        # ---- 网络（扫描 + 配网，直调固件 config.set，不嵌网页）----
        self.wifi_card = None
        if not self.state.get("demo_mode"):
            from views.wifi import WifiCard

            self.wifi_card = WifiCard(page, state, on_done=self._on_wifi_done)

        # ---- 演示模式（整卡可点，右侧是自绘开关，避免 Switch 命中不稳）----
        demo_on = bool(state.get("demo_mode", False))
        demo_track = ft.Container(
            width=52,
            height=30,
            border_radius=999,
            bgcolor=GREEN if demo_on else "#D5DAE3",
            alignment=ft.Alignment.CENTER_RIGHT if demo_on else ft.Alignment.CENTER_LEFT,
            padding=ft.Padding.symmetric(horizontal=3),
            animate=ft.Animation(180, ft.AnimationCurve.EASE_OUT),
            content=ft.Container(
                width=24, height=24, border_radius=999, bgcolor="#FFFFFF"
            ),
        )
        demo_card = ft.Container(
            bgcolor=CARD_BG,
            border_radius=CARD_RADIUS,
            padding=ft.Padding.symmetric(horizontal=18, vertical=16),
            shadow=[SHADOW_SOFT],
            on_click=self._on_demo,
            content=ft.Row(
                alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                vertical_alignment=ft.CrossAxisAlignment.CENTER,
                controls=[
                    ft.Column(
                        spacing=3,
                        expand=True,
                        controls=[
                            ft.Text(t("demo_mode"), size=14, color=TEXT_MAIN),
                            ft.Text(t("demo_mode_desc"), size=11, color=TEXT_SUB),
                        ],
                    ),
                    demo_track,
                ],
            ),
        )

        self.controls = [
            ft.Text(t("settings_title"), size=20, weight=ft.FontWeight.W_600, color=TEXT_MAIN),
            settings_card,
            style_card,
            lang_card,
            *([self.wifi_card] if getattr(self, "wifi_card", None) is not None else []),
            device_card,
            demo_card,
        ]

    @staticmethod
    def _switch_value(e) -> bool:
        """Switch 的 on_change 里 e.control.value 有时还是旧值，e.data 才是新状态。"""
        val = getattr(e, "data", None)
        if val is None:
            val = getattr(e.control, "value", False)
        if isinstance(val, str):
            return val.strip().lower() == "true"
        return bool(val)

    def _on_wifi_done(self, ssid: str, ip: str):
        """配网成功：把新 IP 填进地址框，但不自动保存。

        此刻手机多半还挂在 A1 的热点上，新 IP 属于路由器网段，直接切过去会连不上，
        所以只填值 + 提示用户把手机连回家里的 WiFi 再点保存。
        """
        if ip:
            self.a1_field.value = ip
        soft_set(self.page_ref, self.save_note, t("wifi_ip_switch"))
        self.save_note.color = TEXT_SUB
        try:
            self.page_ref.update()
        except Exception:
            pass

    def _open_linkage(self, e=None):
        """联动是盖整页的子页：塞进设置页会把整页撑散，也不利于读-改-写。"""
        opener = self.state.get("open_sheet")
        if not callable(opener):
            return
        panel = LinkagePanel(
            self.page_ref, self.state, on_close=self.state.get("close_sheet")
        )
        opener(panel)
        panel.play_intro()

    # ---------- 设备地址 ----------
    def _refresh_dev_text(self):
        if self.state.get("demo_mode"):
            # 演示模式下没有真实连接，显示这台假设备的身份，并标明"演示"
            tag = t("demo_tag")
            self.a1_status.value = " · ".join(
                [
                    "A1",
                    t("connected"),
                    self.state.get("a1_name") or "A1-Demo",
                    self.state.get("a1_version") or "",
                    self.state.get("a1_ip") or "",
                    tag,
                ]
            )
            self.a1_status.color = GREEN
            self.m1_status.value = " · ".join(
                ["M1", t("connected"), "M1-Demo", "0.9.27-community", "10.0.0.1", tag]
            )
            self.m1_status.color = GREEN
            return
        dev = self.state.get("dev") or {}
        a1 = dev.get("a1") or {}
        m1 = dev.get("m1") or {}
        if a1.get("ok"):
            st = a1.get("st") or {}
            bits = [
                "A1",
                t("connected"),
                st.get("name") or "",
                st.get("version") or "",
                st.get("ip") or a1.get("host") or "",
                f"MAC {st.get('device_id')}" if st.get("device_id") else "",
            ]
            self.a1_status.value = " · ".join([b for b in bits if b])
            self.a1_status.color = GREEN
        else:
            err = a1.get("err") or ""
            self.a1_status.value = f"A1 · {t('disconnected')}" + (
                f" · {err}" if err else ""
            )
            self.a1_status.color = RED
        if m1.get("ok"):
            st = m1.get("st") or {}
            bits = [
                "M1",
                t("connected"),
                st.get("name") or "",
                st.get("version") or "",
                st.get("ip") or m1.get("host") or "",
                f"MAC {st.get('device_id')}" if st.get("device_id") else "",
            ]
            self.m1_status.value = " · ".join([b for b in bits if b])
            self.m1_status.color = GREEN
        else:
            err = m1.get("err") or ""
            self.m1_status.value = f"M1 · {t('disconnected')}" + (
                f" · {err}" if err else ""
            )
            self.m1_status.color = RED

    def _save_hosts(self, e):
        save = self.state.get("save_hosts")
        if not callable(save):
            soft_set(self.page_ref, self.save_note, t("save_failed"))
            self.save_note.color = RED
            self.page_ref.update()
            return
        save(self.a1_field.value or "", "", self.m1_field.value or "", "")
        soft_set(self.page_ref, self.save_note, t("saved_probing"))
        self.save_note.color = TEXT_SUB
        self.page_ref.update()

    # ---------- 自动发现（米家式：扫本网段，不用手填 IP）----------
    def _upd(self):
        try:
            self.page_ref.update()
        except Exception:
            pass

    def _on_scan(self, e=None):
        if self.scanning:
            return
        self.scanning = True
        self.scan_btn.disabled = True
        self.scan_box.visible = False
        self.scan_box.controls = []
        soft_set(self.page_ref, self.scan_note, t("device_scanning"))
        self.scan_note.color = TEXT_SUB
        self._upd()
        self.page_ref.run_task(self._scan_task)

    async def _scan_task(self):
        link = self.state.get("link")
        res = {"prefix": "", "devices": []}
        if link is not None:
            try:
                res = await asyncio.to_thread(link.scan)
            except Exception:
                res = {"prefix": "", "devices": []}
        self.scanning = False
        self.scan_btn.disabled = False
        prefix = res.get("prefix") or ""
        devices = res.get("devices") or []
        if not prefix:
            soft_set(self.page_ref, self.scan_note, t("device_no_lan"))
            self.scan_note.color = RED
            self._upd()
            return
        if not devices:
            soft_set(self.page_ref, self.scan_note, t("device_find_none", p=prefix))
            self.scan_note.color = RED
            self._upd()
            return
        a1_only = [
            d
            for d in devices
            if "a1" in (d.get("model") or "") and "m1" not in (d.get("model") or "")
        ]
        m1_only = [d for d in devices if "m1" in (d.get("model") or "")]
        if len(devices) == 1 and (len(a1_only) == 1 or len(m1_only) == 1):
            d = devices[0]
            if a1_only:
                self.a1_field.value = d["host"]
            else:
                self.m1_field.value = d["host"]
            soft_set(self.page_ref, self.scan_note, t("device_found_auto", h=d["host"]))
            self.scan_note.color = GREEN
            self._save_hosts(None)
            self._upd()
            return
        rows = []
        for d in devices:
            bits = [d["host"]]
            if d.get("name"):
                bits.append(d["name"])
            if d.get("model"):
                bits.append(d["model"])
            rows.append(
                ft.Container(
                    on_click=lambda e, dd=d: self._pick(dd),
                    padding=ft.Padding.symmetric(horizontal=10, vertical=9),
                    border_radius=10,
                    bgcolor="#F2F4F8",
                    content=ft.Text(
                        " · ".join(bits) + t("device_pick_hint"),
                        size=12,
                        color=TEXT_MAIN,
                    ),
                )
            )
        self.scan_box.controls = rows
        self.scan_box.visible = True
        soft_set(self.page_ref, self.scan_note, t("device_found_multi", n=len(devices)))
        self.scan_note.color = TEXT_SUB
        self._upd()

    def _pick(self, d: dict):
        model = d.get("model") or ""
        if "m1" in model:
            self.m1_field.value = d["host"]
        else:
            self.a1_field.value = d["host"]
        soft_set(self.page_ref, self.scan_note, t("device_found_auto", h=d["host"]))
        self.scan_note.color = GREEN
        self._save_hosts(None)
        self._upd()

    async def _watch_dev(self):
        while self.state.get("ui_gen", 0) == self.gen:
            await asyncio.sleep(1.0)
            try:
                self._refresh_dev_text()
                self.page_ref.update()
            except Exception:
                pass

    def _on_demo(self, e):
        """演示模式是整机行为：一开一关都按新数据源重建整个界面。"""
        self.state["demo_mode"] = not bool(self.state.get("demo_mode", False))
        seed = self.state.get("demo_seed")
        if self.state["demo_mode"] and callable(seed):
            seed()          # 灌一台完整的假设备，别让界面停在"全 0"
        rebuild = self.state.get("rebuild")
        if rebuild:
            rebuild()
        else:
            self.page_ref.update()

    def _on_lang(self, e):
        sel = e.control.selected
        code = sel[0] if isinstance(sel, (list, tuple, set)) else str(sel)
        if isinstance(sel, set):
            code = list(sel)[0]
        if code == lang():
            return
        set_lang(code)
        self.state["lang"] = code
        # 整个界面按新语言重建（main 里注入的回调）
        rebuild = self.state.get("rebuild")
        if rebuild:
            rebuild()

    def _on_num_style(self, e):
        sel = e.control.selected
        style = sel[0] if isinstance(sel, (list, tuple, set)) else str(sel)
        if isinstance(sel, set):
            style = list(sel)[0]
        self.state["num_style"] = style
        self.num_style_label.value = t(
            {
                "tween": "motion_hint_smooth",
                "odometer": "motion_hint_odometer",
                "none": "motion_hint_off",
            }.get(style, "motion_hint_smooth")
        )
        self.page_ref.update()
