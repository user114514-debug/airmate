"""配网卡片：扫描附近网络 + 直接把 SSID/密码写进 A1。

固件契约（已按源码核实）：
  POST /api/v1/command
    {"action": "wifi.scan", "params": {}}                    发起扫描
    {"action": "wifi.scan.get", "params": {}}                → {scanning, networks:[{ssid,rssi}]}
    {"action": "config.set",
     "params": {"section": "wifi", "values": {"ssid": ..., "password": ...}}}
      ssid 必填非空；password 为空表示开放网络，非空需 8–63 位；换 SSID 会清空旧密码
写入后设备进入试连，期间其它写命令返回 busy。
"""

from __future__ import annotations

import asyncio

import flet as ft

from device import DeviceError
from i18n import t
from theme import CARD_BG, CARD_RADIUS, SHADOW_SOFT, TEXT_MAIN, TEXT_SUB, soft_set

GREEN = "#1F8A5B"
RED = "#B3261E"
LINE = "#E3E8EF"


class WifiCard(ft.Container):
    def __init__(
        self,
        page: ft.Page,
        state: dict,
        on_done=None,
        compact: bool = False,
        which: str = "a1",
    ):
        super().__init__(
            bgcolor=CARD_BG,
            border_radius=CARD_RADIUS,
            padding=16,
            shadow=[SHADOW_SOFT],
        )
        self.page_ref = page
        self.state = state
        self.on_done = on_done
        self.compact = compact
        self.which = "m1" if which == "m1" else "a1"
        self.busy = False

        self.cur_text = ft.Text("—", size=12, color=TEXT_SUB)
        self.scan_btn = ft.OutlinedButton(
            content=ft.Text(t("wifi_scan"), size=12),
            on_click=self._on_scan,
            style=ft.ButtonStyle(shape=ft.RoundedRectangleBorder(radius=10)),
        )
        self.net_col = ft.Column(
            spacing=2,
            scroll=ft.ScrollMode.AUTO,
            height=140 if compact else 168,
            visible=False,
        )
        self.ssid_field = ft.TextField(
            label=t("wifi_ssid"),
            dense=True,
            text_size=13,
            border_radius=10,
        )
        self.pw_field = ft.TextField(
            label=t("wifi_pw"),
            hint_text=t("wifi_pw_hint"),
            password=True,
            can_reveal_password=True,
            dense=True,
            text_size=13,
            border_radius=10,
        )
        self.connect_btn = ft.FilledButton(
            content=ft.Text(t("wifi_connect"), size=13),
            on_click=self._on_connect,
            style=ft.ButtonStyle(
                bgcolor=GREEN,
                color="#FFFFFF",
                shape=ft.RoundedRectangleBorder(radius=10),
            ),
        )
        self.note = ft.Text("", size=11, color=TEXT_SUB)
        # M1 固件没声明 wifi.scan，列表扫描只对 A1 有意义，M1 直接手填 SSID
        self.scan_btn.visible = self.which == "a1"

        controls = [
            ft.Text(t("wifi_net"), size=13, color=TEXT_SUB),
            ft.Text(t("wifi_current"), size=11, color=TEXT_SUB),
            self.cur_text,
            ft.Row([self.scan_btn]),
            self.net_col,
            self.ssid_field,
            self.pw_field,
            ft.Row([self.connect_btn]),
            self.note,
            ft.Text(t("wifi_tip"), size=11, color=TEXT_SUB),
        ]
        self.content = ft.Column(spacing=8, controls=controls)
        page.run_task(self._refresh)

    # ---------- 读当前网络 ----------
    async def _refresh(self):
        link = self.state.get("link")
        if link is None:
            soft_set(self.page_ref, self.cur_text, t("wifi_none_net"))
            self._update()
            return
        try:
            info = await asyncio.to_thread(link.wifi_state, self.which)
        except DeviceError as ex:
            soft_set(self.page_ref, self.cur_text, str(ex))
            self.cur_text.color = TEXT_SUB
            self._update()
            return
        except Exception:
            soft_set(self.page_ref, self.cur_text, t("wifi_none_net"))
            self._update()
            return
        ssid = info.get("ssid") or ""
        ip = info.get("ip") or ""
        if ssid:
            bits = [ssid]
            if ip:
                bits.append(ip)
            if info.get("ap_active"):
                bits.append(t("wifi_ap_tag"))
            soft_set(self.page_ref, self.cur_text, " · ".join(bits))
            self.cur_text.color = GREEN
            if not self.ssid_field.value:
                self.ssid_field.value = ssid
        else:
            soft_set(self.page_ref, self.cur_text, t("wifi_none_net"))
            self.cur_text.color = TEXT_SUB
        self._update()

    # ---------- 扫描 ----------
    async def _on_scan(self, e=None):
        if self.busy:
            return
        self.busy = True
        self.scan_btn.disabled = True
        soft_set(self.page_ref, self.note, t("wifi_scanning"))
        self.note.color = TEXT_SUB
        self._update()
        nets: list = []
        err = ""
        link = self.state.get("link")
        if link is None:
            err = t("wifi_none_net")
        else:
            try:
                nets = await asyncio.to_thread(link.wifi_scan, 8.0, self.which)
            except DeviceError as ex:
                err = str(ex)
            except Exception:
                err = t("wifi_fail")
        self.busy = False
        self.scan_btn.disabled = False
        if err:
            soft_set(self.page_ref, self.note, err)
            self.note.color = RED
            self.net_col.visible = False
        elif not nets:
            soft_set(self.page_ref, self.note, t("wifi_no_result"))
            self.note.color = TEXT_SUB
            self.net_col.visible = False
        else:
            soft_set(self.page_ref, self.note, "")
            self.net_col.controls = [self._row(n) for n in nets[:20]]
            self.net_col.visible = True
        self._update()

    def _row(self, net: dict) -> ft.Control:
        ssid = net.get("ssid") or ""
        rssi = net.get("rssi")
        try:
            rssi_txt = f"{int(rssi)} dBm"
        except (TypeError, ValueError):
            rssi_txt = ""
        return ft.Container(
            border_radius=8,
            padding=ft.Padding.symmetric(horizontal=10, vertical=8),
            ink=True,
            on_click=lambda e, s=ssid: self._pick(s),
            content=ft.Row(
                alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                controls=[
                    ft.Text(ssid, size=13, color=TEXT_MAIN, expand=True),
                    ft.Text(rssi_txt, size=11, color=TEXT_SUB),
                ],
            ),
        )

    def _pick(self, ssid: str):
        self.ssid_field.value = ssid
        soft_set(self.page_ref, self.note, "")
        self._update()

    # ---------- 写 WiFi ----------
    async def _on_connect(self, e=None):
        if self.busy:
            return
        ssid = (self.ssid_field.value or "").strip()
        pw = self.pw_field.value or ""
        if not ssid:
            soft_set(self.page_ref, self.note, t("wifi_need_ssid"))
            self.note.color = RED
            self._update()
            return
        if pw and not (8 <= len(pw) <= 63):
            soft_set(self.page_ref, self.note, t("wifi_pw_bad"))
            self.note.color = RED
            self._update()
            return
        link = self.state.get("link")
        if link is None:
            soft_set(self.page_ref, self.note, t("wifi_none_net"))
            self.note.color = RED
            self._update()
            return
        self.busy = True
        self.connect_btn.disabled = True
        soft_set(self.page_ref, self.note, t("wifi_connecting"))
        self.note.color = TEXT_SUB
        self._update()
        try:
            res = await asyncio.to_thread(link.wifi_connect, ssid, pw, self.which)
        except DeviceError as ex:
            self.busy = False
            self.connect_btn.disabled = False
            soft_set(self.page_ref, self.note, str(ex))
            self.note.color = RED
            self._update()
            return
        except Exception:
            self.busy = False
            self.connect_btn.disabled = False
            soft_set(self.page_ref, self.note, t("wifi_fail"))
            self.note.color = RED
            self._update()
            return
        self.busy = False
        self.connect_btn.disabled = False
        if res.get("ok"):
            ip = res.get("ip") or ""
            soft_set(self.page_ref, self.note, t("wifi_ok", ssid=ssid, ip=ip) if ip else t("wifi_ok_no_ip", ssid=ssid))
            self.note.color = GREEN
            self.pw_field.value = ""
            soft_set(self.page_ref, self.cur_text, " · ".join([b for b in [ssid, ip] if b]))
            self.cur_text.color = GREEN
            if self.on_done is not None:
                try:
                    self.on_done(ssid, ip)
                except Exception:
                    pass
        else:
            soft_set(self.page_ref, self.note, t("wifi_fail"))
            self.note.color = RED
        self._update()

    def _update(self):
        try:
            self.update()
        except Exception:
            pass
