import json
import re
import os
from pathlib import Path
from PySide6.QtCore import QRectF, QSignalBlocker, QSize, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import (
    QColor,
    QDesktopServices,
    QFont,
    QFontMetrics,
    QGuiApplication,
    QKeySequence,
    QPainter,
    QShortcut,
)
from PySide6.QtWidgets import (
    QAbstractItemView,
    QButtonGroup,
    QAbstractButton,
    QCheckBox,
    QSizePolicy,
    QComboBox,
    QDialog,
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMenu,
    QPlainTextEdit,
    QPushButton,
    QSpinBox,
    QStackedWidget,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from .animated_widgets import (
    ActionPillButton,
    JustifiedFlowLayout,
    AnimatedRadarCore,
    AnimatedToggleSwitch,
    KineticConnectButton,
    LiveSparklineWidget,
    NeuCard,
    RouteTopologyStrip,
    SegmentedControl,
    SpoilerChronometer,
    VectorIconButton,
    draw_neu_inset,
    draw_neu_raised,
)
from .flag_icons import FlagBadgeWidget, GeoFlagResolver, make_flag_qicon
from .theme import (
    DARK_PALETTE,
    I18N,
    ThemePalette,
    apply_windows_titlebar_theme,
    enforce_english_ltr,
    get_bool,
    get_int,
    lock_widget_dimensions,
    make_mono_font,
    make_transparent_scroll_area,
    make_ui_font,
    strip_emojis,
)
from .vector_icons import VectorIconPainter, make_vector_qicon

SUB_UPDATE_INTERVAL_HOURS: tuple[int, ...] = (0, 1, 3, 6, 12, 24)

DEFAULT_FINGERPRINTS: list[tuple[str, str]] = [
    ("custom_poly", "Custom Polymorphic"),
    ("random", "random"),
    ("chrome", "chrome"),
    ("firefox", "firefox"),
    ("safari", "safari"),
    ("ios", "ios"),
    ("edge", "edge"),
    ("qq", "qq"),
    ("android", "android"),
    ("360", "360"),
]


def set_switch_blocked(sw: AnimatedToggleSwitch, checked: bool) -> None:
    state = bool(checked)
    with QSignalBlocker(sw):
        anim = getattr(sw, "_anim", None)
        if anim is not None:
            anim.stop()
        sw.setChecked(state)
        sw._offset = 1.0 if state else 0.0
    sw.update()


def normalize_vector_entries(vectors: list | None) -> list[tuple[str, str]]:
    entries: list[tuple[str, str]] = []
    seen: set[str] = set()
    for item in vectors or []:
        if isinstance(item, dict):
            vid = str(item.get("vector_id") or item.get("id") or item.get("code") or "").strip()
            cname = strip_emojis(str(item.get("code_name") or item.get("name") or item.get("title") or "").strip())
        elif isinstance(item, (tuple, list)) and len(item) >= 2:
            vid = str(item[0]).strip()
            cname = strip_emojis(str(item[1]).strip())
        else:
            vid = str(getattr(item, "vector_id", getattr(item, "id", item)) or "").strip()
            cname = strip_emojis(str(getattr(item, "code_name", getattr(item, "name", "")) or "").strip())

        if not vid or vid in seen:
            continue
        seen.add(vid)
        label = f"{vid} — {cname}" if (cname and cname != vid) else vid
        entries.append((vid, label))
    return entries


def normalize_fingerprint_entries(fingerprints: list | None) -> list[tuple[str, str]]:
    if not fingerprints:
        return list(DEFAULT_FINGERPRINTS)

    entries: list[tuple[str, str]] = []
    seen: set[str] = set()
    for item in fingerprints:
        if isinstance(item, dict):
            val = str(
                item.get("value")
                or item.get("id")
                or item.get("key")
                or item.get("fingerprint")
                or ""
            ).strip()
            lbl = strip_emojis(
                str(
                    item.get("label")
                    or item.get("name")
                    or item.get("title")
                    or val
                ).strip()
            )
        elif isinstance(item, (tuple, list)) and len(item) >= 2:
            val = str(item[0]).strip()
            lbl = strip_emojis(str(item[1]).strip())
        else:
            val = str(item or "").strip()
            lbl = val

        if not val or val in seen:
            continue
        seen.add(val)
        if val == "custom_poly" and (not lbl or lbl == "custom_poly"):
            lbl = "Custom Polymorphic"
        entries.append((val, lbl or val))

    return entries if entries else list(DEFAULT_FINGERPRINTS)


def extract_profile_uid(prof: dict, fallback_idx: int = 0) -> str:
    for key in ("uid", "profile_uid", "id"):
        val = prof.get(key)
        if val is not None and str(val).strip():
            return str(val).strip()
    return str(fallback_idx)


def extract_profile_group(prof: dict) -> str:
    for key in ("group", "group_tag", "subscription", "sub_tag", "sub_title"):
        val = prof.get(key)
        if val is not None and str(val).strip():
            return strip_emojis(str(val).strip())
    return "Manual"


def format_rate_kbps(kbps: float) -> str:
    if kbps <= 0.0:
        return "0 B/s"
    if kbps >= 1024.0:
        return f"{kbps / 1024.0:.2f} MB/s"
    if kbps < 1.0:
        return f"{kbps * 1024.0:.0f} B/s"
    return f"{kbps:.1f} KB/s"


def is_gemini_verified(item: dict) -> bool:
    if not isinstance(item, dict):
        return False
    if get_bool(item, "gemini_ok", False) or get_bool(item, "gemini_ready", False):
        return True
    st = str(item.get("gemini_status") or "").strip().upper()
    return st in ("OK", "READY", "VERIFIED", "TRUE", "PASSED", "GEMINI")


class VectorGlyph(QWidget):
    def __init__(self, icon_name: str, size: int = 26, custom_hex: str | None = None, parent=None):
        super().__init__(parent)
        self._icon_name = icon_name
        self._custom_hex = custom_hex
        self._palette: ThemePalette = DARK_PALETTE
        lock_widget_dimensions(self, size, size)

    def set_palette_theme(self, palette: ThemePalette, custom_hex: str | None = None) -> None:
        self._palette = palette
        if custom_hex:
            self._custom_hex = custom_hex
        self.update()

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        well = QRectF(1.0, 1.0, self.width() - 2.0, self.height() - 2.0)
        col = QColor(self._custom_hex) if self._custom_hex else QColor(self._palette.accent_primary)
        draw_neu_inset(painter, well, well.height() / 2.0, self._palette, depth=2.2)
        pad = self.width() * 0.24
        VectorIconPainter.draw_icon(
            painter,
            self._icon_name,
            QRectF(pad, pad, self.width() - 2.0 * pad, self.height() - 2.0 * pad),
            col,
            stroke=1.65,
        )


class NeuGroupTabButton(QPushButton):
    def __init__(self, text: str, palette: ThemePalette, parent=None):
        super().__init__(text, parent)
        self._palette = palette
        self._hovered = False
        self.setCheckable(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setMinimumHeight(32)
        self._sync_width()

    def _sync_width(self) -> None:
        self.setFont(make_ui_font(9, QFont.Weight.Bold))
        fm = QFontMetrics(self.font())
        self.setMinimumWidth(fm.horizontalAdvance(self.text()) + 28)

    def set_palette_theme(self, palette: ThemePalette) -> None:
        self._palette = palette
        self._sync_width()
        self.update()

    def enterEvent(self, event) -> None:
        self._hovered = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:
        self._hovered = False
        self.update()
        super().leaveEvent(event)

    def paintEvent(self, event) -> None:
        from alan_dpi.ui.animated_widgets import get_global_ui_visual_style, _paint_glass_segment_tab_btn
        if get_global_ui_visual_style() == 'glassmorphism':
            _paint_glass_segment_tab_btn(self)
            return
        self._paint_event_neu_orig(event)

    def _paint_event_neu_orig(self, _event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        rect = QRectF(2.5, 2.0, self.width() - 5.0, self.height() - 4.0)
        accent = QColor(self._palette.accent_primary)

        if self.isChecked():
            draw_neu_raised(painter, rect, 9.5, self._palette, depth=2.8, accent_tint=accent)
            line_w = min(22.0, rect.width() * 0.42)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(accent)
            painter.drawRoundedRect(
                QRectF(rect.center().x() - line_w / 2.0, rect.bottom() - 3.0, line_w, 2.0),
                1.0,
                1.0,
            )
            fg = accent if self._palette.is_dark else QColor("#9A6700")
            painter.setFont(make_ui_font(9, QFont.Weight.ExtraBold))
        else:
            if self._hovered:
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(QColor(accent.red(), accent.green(), accent.blue(), 20))
                painter.drawRoundedRect(rect, 9.5, 9.5)
            fg = QColor(self._palette.text_primary) if self._hovered else QColor(self._palette.text_muted)
            painter.setFont(make_ui_font(9, QFont.Weight.DemiBold))

        painter.setPen(fg)
        painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, self.text())


class BaseThemedDialog(QDialog):
    def __init__(self, title: str, palette: ThemePalette, parent=None):
        super().__init__(parent)
        self._palette = palette
        self.setObjectName("ThemedDialog")
        self.setWindowTitle(title)
        self.setWindowFlags(
            Qt.WindowType.Dialog
            | Qt.WindowType.WindowTitleHint
            | Qt.WindowType.WindowCloseButtonHint
        )
        self.setLayoutDirection(I18N.layout_direction())
        if parent is not None:
            self.setStyleSheet(parent.styleSheet())

    def showEvent(self, event) -> None:
        super().showEvent(event)
        apply_windows_titlebar_theme(self, self._palette.is_dark)


class HuntSubscriptionDialog(BaseThemedDialog):
    def __init__(
        self,
        subscriptions: list,
        groups: list[str],
        palette: ThemePalette,
        parent=None,
    ):
        super().__init__(I18N.t("hunt_sub_dlg_title"), palette, parent)
        self._palette = palette
        self.setMinimumSize(520, 310)
        self.resize(560, 330)

        root = QVBoxLayout(self)
        root.setContentsMargins(20, 16, 20, 18)
        root.setSpacing(12)

        hdr_lbl = QLabel(I18N.t("hunt_sub_dlg_title"))
        hdr_lbl.setFont(make_ui_font(13, QFont.Weight.ExtraBold))
        root.addWidget(hdr_lbl)

        desc_lbl = QLabel(I18N.t("hunt_sub_dlg_desc"))
        desc_lbl.setObjectName("MutedLabel")
        desc_lbl.setWordWrap(True)
        root.addWidget(desc_lbl)

        card = NeuCard(mode="raised", radius=16.0, depth=4.6, pad=5.5)
        card.set_palette_theme(palette)
        form = QVBoxLayout(card)
        form.setContentsMargins(18, 14, 18, 16)
        form.setSpacing(10)

        existing_lbl = QLabel(I18N.t("hunt_sub_choose_existing"))
        existing_lbl.setObjectName("SecondaryLabel")
        self.existing_combo = QComboBox()
        self.existing_combo.addItem(I18N.t("hunt_sub_new_url_opt"), "")

        seen_titles: set[str] = set()
        for sub in subscriptions or []:
            if isinstance(sub, dict):
                t = strip_emojis(str(sub.get("title") or sub.get("name") or "")).strip()
                u = str(sub.get("url") or "").strip()
                if t and t not in seen_titles:
                    seen_titles.add(t)
                    self.existing_combo.addItem(f"{t} ({u[:36]}...)" if len(u) > 36 else f"{t} ({u})", t)
        for g in groups or []:
            g_clean = strip_emojis(str(g or "")).strip()
            if g_clean and g_clean not in ("Manual", "__ALL__") and g_clean not in seen_titles:
                seen_titles.add(g_clean)
                self.existing_combo.addItem(g_clean, g_clean)

        if self.existing_combo.count() > 1:
            self.existing_combo.setCurrentIndex(1)
        self.existing_combo.currentIndexChanged.connect(self._sync_inputs)

        url_lbl = QLabel(I18N.t("hunt_sub_url_lbl"))
        url_lbl.setObjectName("SecondaryLabel")
        self.url_edit = QLineEdit()
        self.url_edit.setPlaceholderText(I18N.t("subs_url_ph"))
        enforce_english_ltr(self.url_edit, mono_size=10)
        clip_txt = QGuiApplication.clipboard().text().strip()
        if clip_txt.startswith("http://") or clip_txt.startswith("https://"):
            self.url_edit.setText(clip_txt)
            self.existing_combo.setCurrentIndex(0)

        title_lbl = QLabel(I18N.t("hunt_sub_title_lbl"))
        title_lbl.setObjectName("SecondaryLabel")
        self.title_edit = QLineEdit()
        self.title_edit.setPlaceholderText(I18N.t("subs_title_ph"))

        form.addWidget(existing_lbl)
        form.addWidget(self.existing_combo)
        form.addWidget(url_lbl)
        form.addWidget(self.url_edit)
        form.addWidget(title_lbl)
        form.addWidget(self.title_edit)
        root.addWidget(card, 1)

        btn_row = QHBoxLayout()
        btn_row.addStretch()
        cancel_btn = QPushButton(I18N.t("cancel"))
        cancel_btn.setObjectName("GhostBtn")
        cancel_btn.clicked.connect(self.reject)

        self.start_btn = ActionPillButton("bolt", I18N.t("hunt_sub_start_btn"), variant="gold")
        self.start_btn.set_palette_theme(palette)
        self.start_btn.clicked.connect(self._on_confirm)

        btn_row.addWidget(cancel_btn)
        btn_row.addWidget(self.start_btn)
        root.addLayout(btn_row)

        self._sync_inputs()

    def _sync_inputs(self, *_args) -> None:
        is_new_url = not bool(self.existing_combo.currentData())
        self.url_edit.setEnabled(is_new_url)
        self.title_edit.setEnabled(is_new_url)

    def _on_confirm(self) -> None:
        sub_target, _ = self.collected_target()
        if sub_target:
            self.accept()

    def collected_target(self) -> tuple[str, str]:
        url_txt = self.url_edit.text().strip()
        title_txt = self.title_edit.text().strip()
        existing_tag = str(self.existing_combo.currentData() or "").strip()
        if url_txt and (not existing_tag or self.url_edit.isEnabled()):
            return url_txt, title_txt
        if existing_tag:
            return existing_tag, existing_tag
        return url_txt, title_txt


class SubscriptionManagerDialog(BaseThemedDialog):
    add_requested = Signal(str, str)
    refresh_requested = Signal()
    delete_requested = Signal(int)
    auto_update_hours_changed = Signal(int)
    hunt_subscription_requested = Signal(str, str)

    def __init__(
        self,
        subscriptions: list,
        auto_update_hours: int,
        palette: ThemePalette,
        parent=None,
    ):
        super().__init__(I18N.t("subs_dlg_title"), palette, parent)
        self._palette = palette
        self._item_cards: list[NeuCard] = []
        self.setMinimumSize(620, 440)
        self.resize(680, 480)

        root = QVBoxLayout(self)
        root.setContentsMargins(20, 16, 20, 18)
        root.setSpacing(12)

        hdr_row = QHBoxLayout()
        hdr_lbl = QLabel(I18N.t("subs_dlg_title"))
        hdr_lbl.setFont(make_ui_font(13, QFont.Weight.ExtraBold))
        self.refresh_btn = ActionPillButton("refresh", I18N.t("subs_refresh_btn"), variant="ghost")
        self.refresh_btn.set_palette_theme(palette)
        self.refresh_btn.clicked.connect(self.refresh_requested.emit)
        hdr_row.addWidget(hdr_lbl)
        hdr_row.addStretch()
        hdr_row.addWidget(self.refresh_btn)
        root.addLayout(hdr_row)

        self.add_card = NeuCard(mode="raised", radius=16.0, depth=4.5, pad=5.5)
        self.add_card.set_palette_theme(palette)
        add_row = QHBoxLayout(self.add_card)
        add_row.setContentsMargins(16, 13, 16, 13)
        add_row.setSpacing(8)

        self.title_edit = QLineEdit()
        self.title_edit.setPlaceholderText(I18N.t("subs_title_ph"))
        self.title_edit.setMaximumWidth(175)

        self.url_edit = QLineEdit()
        self.url_edit.setPlaceholderText(I18N.t("subs_url_ph"))
        enforce_english_ltr(self.url_edit, mono_size=10)

        self.add_btn = QPushButton(I18N.t("subs_add_btn"))
        self.add_btn.setObjectName("AccentBtn")
        self.add_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.add_btn.clicked.connect(self._on_add)

        self.hunt_input_btn = ActionPillButton("bolt", I18N.t("hunt_sub_btn"), variant="gold")
        self.hunt_input_btn.set_palette_theme(palette)
        self.hunt_input_btn.clicked.connect(self._on_hunt_from_input)

        add_row.addWidget(self.title_edit)
        add_row.addWidget(self.url_edit, 1)
        add_row.addWidget(self.add_btn)
        add_row.addWidget(self.hunt_input_btn)
        root.addWidget(self.add_card)

        sched_row = QHBoxLayout()
        sched_lbl = QLabel(I18N.t("sub_autoupdate_lbl"))
        sched_lbl.setObjectName("SecondaryLabel")
        self.sched_combo = QComboBox()
        for hrs in SUB_UPDATE_INTERVAL_HOURS:
            lbl = I18N.t("sub_off") if hrs == 0 else I18N.t("sub_every_h", h=hrs)
            self.sched_combo.addItem(lbl, hrs)
        idx_h = self.sched_combo.findData(int(auto_update_hours or 0))
        if idx_h >= 0:
            self.sched_combo.setCurrentIndex(idx_h)
        self.sched_combo.currentIndexChanged.connect(self._on_sched_changed)
        sched_row.addWidget(sched_lbl)
        sched_row.addWidget(self.sched_combo)
        sched_row.addStretch()
        root.addLayout(sched_row)

        self.list_host = QWidget()
        self.list_layout = QVBoxLayout(self.list_host)
        self.list_layout.setContentsMargins(0, 2, 4, 2)
        self.list_layout.setSpacing(8)
        root.addWidget(make_transparent_scroll_area(self.list_host), 1)

        close_row = QHBoxLayout()
        close_row.addStretch()
        close_btn = QPushButton(I18N.t("close"))
        close_btn.setObjectName("GhostBtn")
        close_btn.clicked.connect(self.accept)
        close_row.addWidget(close_btn)
        root.addLayout(close_row)

        self.populate_subscriptions(subscriptions)

    def _on_add(self) -> None:
        url = self.url_edit.text().strip()
        title = self.title_edit.text().strip() or "Subscription"
        if url:
            self.add_requested.emit(url, title)
            self.url_edit.clear()
            self.title_edit.clear()

    def _on_hunt_from_input(self) -> None:
        url = self.url_edit.text().strip()
        title = self.title_edit.text().strip() or "Subscription"
        if url:
            self.hunt_subscription_requested.emit(url, title)
            self.accept()
            return
        clip_txt = QGuiApplication.clipboard().text().strip()
        if clip_txt.startswith("http://") or clip_txt.startswith("https://"):
            self.hunt_subscription_requested.emit(clip_txt, title)
            self.accept()

    def _trigger_row_hunt(self, sub_target: str, sub_title: str) -> None:
        if sub_target:
            self.hunt_subscription_requested.emit(sub_target, sub_title)
            self.accept()

    def _on_sched_changed(self, idx: int) -> None:
        hrs = self.sched_combo.itemData(idx)
        if hrs is not None:
            self.auto_update_hours_changed.emit(int(hrs))

    def populate_subscriptions(self, subs: list) -> None:
        self.list_host.setUpdatesEnabled(False)
        try:
            self._item_cards.clear()
            while self.list_layout.count():
                item = self.list_layout.takeAt(0)
                if item.widget():
                    item.widget().deleteLater()

            for idx, sub in enumerate(subs or []):
                card = NeuCard(mode="raised", radius=14.0, depth=3.8, pad=4.5)
                card.set_palette_theme(self._palette)
                self._item_cards.append(card)
                row = QHBoxLayout(card)
                row.setContentsMargins(16, 11, 16, 11)
                row.setSpacing(10)

                if isinstance(sub, dict):
                    title = strip_emojis(str(sub.get("title") or sub.get("name") or f"Sub #{idx + 1}"))
                    url = str(sub.get("url") or "")
                else:
                    title = f"Sub #{idx + 1}"
                    url = str(sub)

                t_lbl = QLabel(title)
                t_lbl.setFont(make_ui_font(10, QFont.Weight.Bold))
                u_lbl = QLabel(url)
                u_lbl.setObjectName("MutedLabel")
                enforce_english_ltr(u_lbl, mono_size=9)

                hunt_row_btn = ActionPillButton("bolt", I18N.t("hunt_sub_short_btn"), variant="emerald")
                hunt_row_btn.set_palette_theme(self._palette)
                target_arg = title if title else url
                hunt_row_btn.clicked.connect(
                    lambda _c=False, tg=target_arg, tt=title: self._trigger_row_hunt(tg, tt)
                )

                del_btn = VectorIconButton("trash", size=30, danger_hover=True)
                del_btn.set_palette_theme(self._palette)
                del_btn.clicked.connect(lambda _c=False, i=idx: self.delete_requested.emit(i))

                row.addWidget(t_lbl)
                row.addWidget(u_lbl, 1)
                row.addWidget(hunt_row_btn)
                row.addWidget(del_btn)
                self.list_layout.addWidget(card)

            self.list_layout.addStretch()
        finally:
            self.list_host.setUpdatesEnabled(True)


class ConfigEditorDialog(BaseThemedDialog):
    def __init__(
        self,
        is_new: bool,
        initial_data: dict | None,
        vectors: list | None,
        groups: list[str] | None,
        palette: ThemePalette,
        parent=None,
        fingerprints: list | None = None,
    ):
        title = I18N.t("editor_new_title") if is_new else I18N.t("editor_edit_title")
        super().__init__(title, palette, parent)
        self._initial = dict(initial_data) if isinstance(initial_data, dict) else {}
        self.setMinimumSize(700, 560)
        self.resize(780, 650)

        root = QVBoxLayout(self)
        root.setContentsMargins(20, 16, 20, 16)
        root.setSpacing(12)

        top_row = QHBoxLayout()
        hdr_lbl = QLabel(title)
        hdr_lbl.setFont(make_ui_font(13, QFont.Weight.ExtraBold))
        self.flag_preview = FlagBadgeWidget(GeoFlagResolver.resolve_code(self._initial), 32, 21)
        self.flag_preview.set_palette_theme(palette)
        top_row.addWidget(hdr_lbl)
        top_row.addStretch()
        top_row.addWidget(self.flag_preview)
        root.addLayout(top_row)

        host_w = QWidget()
        form_vbox = QVBoxLayout(host_w)
        form_vbox.setContentsMargins(0, 2, 6, 4)
        form_vbox.setSpacing(12)

        self.fields_card = NeuCard(mode="raised", radius=18.0, depth=5.0, pad=6.0)
        self.fields_card.set_palette_theme(palette)
        grid = QGridLayout(self.fields_card)
        grid.setContentsMargins(20, 18, 20, 20)
        grid.setHorizontalSpacing(14)
        grid.setVerticalSpacing(8)

        self.name_edit = QLineEdit(strip_emojis(str(self._initial.get("name") or "")))
        self.name_edit.textChanged.connect(self._refresh_flag)

        self.group_combo = QComboBox()
        self.group_combo.setEditable(True)
        group_opts = ["Manual"] + [g for g in (groups or []) if g and g != "Manual"]
        for g in dict.fromkeys(group_opts):
            self.group_combo.addItem(g)
        self.group_combo.setCurrentText(extract_profile_group(self._initial))

        self.proto_combo = QComboBox()
        for p_key, p_lbl in (
            ("vless", "VLESS"),
            ("vmess", "VMess"),
            ("trojan", "Trojan"),
            ("ss", "Shadowsocks"),
            ("socks", "SOCKS5"),
            ("tuic", "TUIC"),
            ("hysteria2", "Hysteria2"),
        ):
            self.proto_combo.addItem(p_lbl, p_key)
        enforce_english_ltr(self.proto_combo, mono_size=10, bold=True)

        addr_init = str(self._initial.get("host") or self._initial.get("original_host") or self._initial.get("address") or "")
        self.addr_edit = QLineEdit(addr_init)
        enforce_english_ltr(self.addr_edit, mono_size=10)
        self.addr_edit.textChanged.connect(self._refresh_flag)

        self.port_spin = QSpinBox()
        self.port_spin.setRange(1, 65535)
        port_init = get_int(self._initial, "port", 443)
        self.port_spin.setValue(port_init if 1 <= port_init <= 65535 else 443)
        enforce_english_ltr(self.port_spin, mono_size=10)

        cred_init = str(self._initial.get("uuid_or_password") or self._initial.get("uuid") or self._initial.get("password") or "")
        self.cred_edit = QLineEdit(cred_init)
        enforce_english_ltr(self.cred_edit, mono_size=10)

        self.vec_combo = QComboBox()
        enforce_english_ltr(self.vec_combo, mono_size=10, bold=True)
        self.vec_combo.addItem("AUTO", "AUTO")
        for vid, vlabel in normalize_vector_entries(vectors):
            self.vec_combo.addItem(vlabel, vid)

        self.net_combo = QComboBox()
        for n_opt in ("ws", "tcp", "grpc", "httpupgrade", "xhttp", "quic"):
            self.net_combo.addItem(n_opt, n_opt)
        enforce_english_ltr(self.net_combo, mono_size=10)

        self.sec_combo = QComboBox()
        for s_opt in ("tls", "reality", "none"):
            self.sec_combo.addItem(s_opt, s_opt)
        enforce_english_ltr(self.sec_combo, mono_size=10)

        self.sni_edit = QLineEdit(str(self._initial.get("sni") or self._initial.get("server_name") or ""))
        enforce_english_ltr(self.sni_edit, mono_size=10)
        self.sni_edit.textChanged.connect(self._refresh_flag)

        self.host_hdr_edit = QLineEdit(str(self._initial.get("host_header") or ""))
        enforce_english_ltr(self.host_hdr_edit, mono_size=10)

        self.path_edit = QLineEdit(str(self._initial.get("path") or self._initial.get("service_name") or "/"))
        enforce_english_ltr(self.path_edit, mono_size=10)

        self.alpn_combo = QComboBox()
        self.alpn_combo.setEditable(True)
        for a_opt in ("", "h2,http/1.1", "http/1.1", "h2", "h3"):
            self.alpn_combo.addItem(a_opt)
        enforce_english_ltr(self.alpn_combo, mono_size=10)

        self.fp_combo = QComboBox()
        enforce_english_ltr(self.fp_combo, mono_size=10)
        for fp_val, fp_lbl in normalize_fingerprint_entries(fingerprints):
            self.fp_combo.addItem(fp_lbl, fp_val)

        self.pbk_edit = QLineEdit(str(self._initial.get("public_key") or self._initial.get("pbk") or ""))
        enforce_english_ltr(self.pbk_edit, mono_size=10)

        self.sid_edit = QLineEdit(str(self._initial.get("short_id") or self._initial.get("sid") or ""))
        enforce_english_ltr(self.sid_edit, mono_size=10)

        spec = [
            ("Profile Name:", self.name_edit, 0, 0),
            ("Subscription / Group:", self.group_combo, 0, 1),
            ("Protocol:", self.proto_combo, 1, 0),
            ("Bound Method:", self.vec_combo, 1, 1),
            ("Server Host / IP:", self.addr_edit, 2, 0),
            ("Port:", self.port_spin, 2, 1),
            ("UUID / Password:", self.cred_edit, 3, 0),
            ("Transport Network:", self.net_combo, 3, 1),
            ("Security Layer:", self.sec_combo, 4, 0),
            ("TLS SNI:", self.sni_edit, 4, 1),
            ("Host Header:", self.host_hdr_edit, 5, 0),
            ("Path / ServiceName:", self.path_edit, 5, 1),
            ("ALPN:", self.alpn_combo, 6, 0),
            ("uTLS Fingerprint:", self.fp_combo, 6, 1),
            ("Reality PublicKey (pbk):", self.pbk_edit, 7, 0),
            ("Reality ShortId (sid):", self.sid_edit, 7, 1),
        ]
        for lbl_txt, widget, r, c in spec:
            lbl = QLabel(lbl_txt)
            lbl.setObjectName("SecondaryLabel")
            grid.addWidget(lbl, r * 2, c)
            grid.addWidget(widget, r * 2 + 1, c)

        form_vbox.addWidget(self.fields_card)

        self.raw_card = NeuCard(mode="raised", radius=16.0, depth=4.5, pad=5.5)
        self.raw_card.set_palette_theme(palette)
        raw_vbox = QVBoxLayout(self.raw_card)
        raw_vbox.setContentsMargins(18, 14, 18, 16)
        raw_vbox.setSpacing(8)

        raw_hdr = QHBoxLayout()
        raw_lbl = QLabel(I18N.t("editor_use_raw"))
        raw_lbl.setObjectName("SecondaryLabel")
        self.sw_raw = AnimatedToggleSwitch(checked=get_bool(self._initial, "use_raw_uri", False))
        self.sw_raw.set_palette_theme(palette)
        self.sw_raw.toggled.connect(self._sync_raw_mode)
        raw_hdr.addWidget(raw_lbl)
        raw_hdr.addStretch()
        raw_hdr.addWidget(self.sw_raw)
        raw_vbox.addLayout(raw_hdr)

        self.raw_edit = QPlainTextEdit(str(self._initial.get("raw_uri") or self._initial.get("uri") or ""))
        self.raw_edit.setObjectName("CodeEditor")
        self.raw_edit.setMaximumHeight(92)
        enforce_english_ltr(self.raw_edit, mono_size=10)
        raw_vbox.addWidget(self.raw_edit)

        form_vbox.addWidget(self.raw_card)
        form_vbox.addStretch()
        root.addWidget(make_transparent_scroll_area(host_w), 1)

        btn_row = QHBoxLayout()
        btn_row.addStretch()
        cancel_btn = QPushButton(I18N.t("cancel"))
        cancel_btn.setObjectName("GhostBtn")
        cancel_btn.clicked.connect(self.reject)
        save_btn = QPushButton(I18N.t("save"))
        save_btn.setObjectName("AccentBtn")
        save_btn.clicked.connect(self.accept)
        btn_row.addWidget(cancel_btn)
        btn_row.addWidget(save_btn)
        root.addLayout(btn_row)

        self._apply_initial_combos()
        self._sync_raw_mode(self.sw_raw.isChecked())

    def _apply_initial_combos(self) -> None:
        proto = str(self._initial.get("protocol") or "vless").lower()
        if proto == "shadowsocks":
            proto = "ss"
        elif proto in ("socks5", "socks4"):
            proto = "socks"
        idx = self.proto_combo.findData(proto)
        if idx >= 0:
            self.proto_combo.setCurrentIndex(idx)

        for combo, key, default in (
            (self.net_combo, "network", "ws"),
            (self.sec_combo, "security", "tls"),
        ):
            val = str(self._initial.get(key) or default).lower()
            i = combo.findData(val)
            if i >= 0:
                combo.setCurrentIndex(i)

        pref_v = str(self._initial.get("preferred_vector_id") or self._initial.get("cached_vector_id") or "AUTO").strip()
        if pref_v and self.vec_combo.findData(pref_v) < 0:
            self.vec_combo.addItem(pref_v, pref_v)
        iv = self.vec_combo.findData(pref_v)
        if iv >= 0:
            self.vec_combo.setCurrentIndex(iv)

        self.alpn_combo.setCurrentText(str(self._initial.get("alpn") or ""))

        init_fp = str(self._initial.get("fingerprint") or "custom_poly").strip()
        if init_fp and self.fp_combo.findData(init_fp) < 0:
            self.fp_combo.addItem(init_fp, init_fp)
        ifp = self.fp_combo.findData(init_fp)
        if ifp >= 0:
            self.fp_combo.setCurrentIndex(ifp)

    def _refresh_flag(self) -> None:
        code = GeoFlagResolver.resolve_code(self.name_edit.text(), self.sni_edit.text(), self.addr_edit.text())
        self.flag_preview.set_country_code(code)

    def _sync_raw_mode(self, use_raw: bool) -> None:
        self.fields_card.setEnabled(not use_raw)
        self.raw_edit.setReadOnly(not use_raw)

    def collect_data(self) -> dict:
        out = dict(self._initial)
        host_txt = self.addr_edit.text().strip()
        raw_txt = self.raw_edit.toPlainText().strip()
        pref_v = str(self.vec_combo.currentData() or "AUTO")
        fp_val = str(self.fp_combo.currentData() or "custom_poly")
        out.update(
            {
                "name": self.name_edit.text().strip() or "Alan Node",
                "group": self.group_combo.currentText().strip() or "Manual",
                "protocol": str(self.proto_combo.currentData() or "vless"),
                "host": host_txt,
                "address": host_txt,
                "port": int(self.port_spin.value()),
                "uuid_or_password": self.cred_edit.text().strip(),
                "network": str(self.net_combo.currentData() or "ws"),
                "security": str(self.sec_combo.currentData() or "tls"),
                "sni": self.sni_edit.text().strip(),
                "host_header": self.host_hdr_edit.text().strip(),
                "path": self.path_edit.text().strip(),
                "alpn": self.alpn_combo.currentText().strip(),
                "fingerprint": fp_val,
                "public_key": self.pbk_edit.text().strip(),
                "pbk": self.pbk_edit.text().strip(),
                "short_id": self.sid_edit.text().strip(),
                "sid": self.sid_edit.text().strip(),
                "preferred_vector_id": pref_v,
                "raw_uri": raw_txt,
                "uri": raw_txt,
                "use_raw_uri": bool(self.sw_raw.isChecked()),
            }
        )
        return out


class CompactTelemetryCard(NeuCard):
    def __init__(
        self,
        i18n_key: str,
        icon_name: str,
        line_hex: str,
        with_sparkline: bool = True,
        stepped: bool = False,
        with_flag: bool = False,
        parent=None,
    ):
        super().__init__(mode="raised", radius=18.0, depth=5.0, pad=6.0, parent=parent)
        self.setMinimumHeight(118)
        self._i18n_key = i18n_key
        self._line_hex = line_hex

        vbox = QVBoxLayout(self)
        vbox.setContentsMargins(16, 13, 16, 13)
        vbox.setSpacing(5)

        top = QHBoxLayout()
        top.setSpacing(8)
        self.glyph = VectorGlyph(icon_name, size=26, custom_hex=line_hex)
        self.title_lbl = QLabel(I18N.t(i18n_key))
        self.title_lbl.setObjectName("MutedLabel")
        self.title_lbl.setFont(make_ui_font(9, QFont.Weight.Bold))
        top.addWidget(self.glyph)
        top.addWidget(self.title_lbl)
        top.addStretch()

        self.flag_badge: FlagBadgeWidget | None = None
        if with_flag:
            self.flag_badge = FlagBadgeWidget("", 28, 19)
            top.addWidget(self.flag_badge)

        self.value_lbl = QLabel("---")
        enforce_english_ltr(self.value_lbl, mono_size=13, bold=True)

        vbox.addLayout(top)
        vbox.addWidget(self.value_lbl)

        self.sparkline: LiveSparklineWidget | None = None
        self.sub_lbl: QLabel | None = None
        if with_sparkline:
            self.sparkline = LiveSparklineWidget(stepped=stepped)
            vbox.addWidget(self.sparkline)
        else:
            self.sub_lbl = QLabel("---")
            self.sub_lbl.setObjectName("SecondaryLabel")
            vbox.addStretch()
            vbox.addWidget(self.sub_lbl)

    def retranslate_ui(self) -> None:
        self.title_lbl.setText(I18N.t(self._i18n_key))
        self.title_lbl.setFont(make_ui_font(9, QFont.Weight.Bold))

    def set_palette_theme(self, palette: ThemePalette) -> None:
        super().set_palette_theme(palette)
        self.glyph.set_palette_theme(palette, self._line_hex)
        if self.flag_badge is not None:
            self.flag_badge.set_palette_theme(palette)
        if self.sparkline is not None:
            self.sparkline.set_palette_theme(palette, self._line_hex)


class HomePage(QWidget):
    open_home_hub_requested = Signal()
    home_e2e_ping_requested = Signal()
    home_e2e_ping_finished = Signal(int)
    home_hub_location_selected = Signal(str)
    home_repo_refresh_requested = Signal()
    home_protocol_filter_changed = Signal(str)
    repo_speedtest_requested = Signal()
    repo_speedtest_stop_requested = Signal()
    repo_speed_row_ready = Signal(dict)
    repo_speed_finished = Signal(list)
    repo_speed_connect_requested = Signal(str, str)
    connect_triggered = Signal(str)
    disconnect_triggered = Signal()
    output_selection_changed = Signal(str)
    auto_location_changed = Signal(str)
    refresh_auto_pool_requested = Signal()
    ping_verified_requested = Signal()
    clear_verified_requested = Signal()
    system_proxy_toggled = Signal(bool)
    tun_mode_toggled = Signal(bool)
    autopilot_toggled = Signal(bool)

    SMART_AUTO_KEY = "__SMART_AUTO__"
    SMART_POOL_KEY = SMART_AUTO_KEY

    def __init__(self, parent=None):
        super().__init__(parent)
        self._palette: ThemePalette = DARK_PALETTE
        self._ui_phase = "IDLE"
        self._is_connected = False
        self._is_connecting = False
        self._autopilot_enabled = True
        self._selected_profile_uid = ""
        self._auto_locations: list[dict] = []
        self._selected_auto_location = "ALL"
        self._verified_outputs: list[dict] = []
        self._vault_profiles: list[dict] = []
        self._last_snap: dict = {}

        root = QVBoxLayout(self)
        root.setContentsMargins(18, 10, 18, 12)
        root.setSpacing(10)

        self.hero_card = QFrame()
        self.hero_card.setObjectName("HeroCard")
        self.hero_card.setStyleSheet("QFrame#HeroCard { background: transparent; border: none; }")
        hero_vbox = QVBoxLayout(self.hero_card)
        hero_vbox.setContentsMargins(30, 22, 30, 20)
        hero_vbox.setSpacing(14)

        center_row = QHBoxLayout()
        center_row.setSpacing(26)

        self.radar_core = AnimatedRadarCore()
        self.radar_core.clicked.connect(self._on_main_button_clicked)

        info_col = QVBoxLayout()
        info_col.setSpacing(10)
        info_col.addStretch()

        title_line = QHBoxLayout()
        title_line.setSpacing(10)
        self.headline_lbl = QLabel(I18N.t("status_idle"))
        self.headline_lbl.setFont(make_ui_font(21, QFont.Weight.ExtraBold))

        self.gemini_pill = QLabel(I18N.t("gemini_ready"))
        self.gemini_pill.setObjectName("EmeraldPill")
        self.gemini_pill.hide()

        self.vec_pill = QLabel("AUTO")
        self.vec_pill.setObjectName("BadgePill")
        enforce_english_ltr(self.vec_pill, mono_size=10, bold=True)

        title_line.addWidget(self.headline_lbl)
        title_line.addWidget(self.vec_pill)
        title_line.addWidget(self.gemini_pill)
        title_line.addStretch()

        self.detail_lbl = QLabel(I18N.t("sub_idle"))
        self.detail_lbl.setObjectName("SecondaryLabel")
        self.detail_lbl.setWordWrap(True)

        ctrl_line = QHBoxLayout()
        ctrl_line.setSpacing(14)
        self.connect_btn = KineticConnectButton()
        self.connect_btn.clicked.connect(self._on_main_button_clicked)
        self.chronometer = SpoilerChronometer()
        ctrl_line.addWidget(self.connect_btn)
        ctrl_line.addWidget(self.chronometer)
        ctrl_line.addStretch()

        info_col.addLayout(title_line)
        info_col.addWidget(self.detail_lbl)
        info_col.addSpacing(2)
        info_col.addLayout(ctrl_line)
        info_col.addStretch()

        center_row.addWidget(self.radar_core, 0, Qt.AlignmentFlag.AlignVCenter)
        center_row.addLayout(info_col, 1)

        self.route_strip = RouteTopologyStrip()

        hero_vbox.addLayout(center_row, 1)
        hero_vbox.addWidget(self.route_strip)
        root.addWidget(self.hero_card, 1)

        cards_row = QHBoxLayout()
        cards_row.setSpacing(10)
        self.ip_card = CompactTelemetryCard("card_egress_ip", "globe", "#FFD000", with_sparkline=False, with_flag=True)
        self.ping_card = CompactTelemetryCard("card_real_ping", "wave", "#10B981", with_sparkline=True, stepped=True)
        self.dl_card = CompactTelemetryCard("card_dl_speed", "download", "#FFD000", with_sparkline=True)
        self.ul_card = CompactTelemetryCard("card_ul_speed", "upload", "#38BDF8", with_sparkline=True)
        self.ip_card.value_lbl.setText("---")
        self.ping_card.value_lbl.setText("---")
        self.dl_card.value_lbl.setText("0 B/s")
        self.ul_card.value_lbl.setText("0 B/s")

        for c in (self.ip_card, self.ping_card, self.dl_card, self.ul_card):
            cards_row.addWidget(c, 1)
        root.addLayout(cards_row)

        self.dock_card = NeuCard(mode="dock", radius=18.0, depth=5.2, pad=6.0)
        dock_vbox = QVBoxLayout(self.dock_card)
        dock_vbox.setContentsMargins(20, 13, 20, 13)
        dock_vbox.setSpacing(9)

        out_row = QHBoxLayout()
        out_row.setSpacing(8)
        self.out_lbl = QLabel(I18N.t("output_selector_lbl"))
        self.out_lbl.setObjectName("SecondaryLabel")

        self.output_combo = QComboBox()
        self.output_combo.setIconSize(QSize(24, 16))
        self.output_combo.setMinimumWidth(210)
        self.output_combo.currentIndexChanged.connect(self._on_output_combo_changed)

        self.auto_loc_lbl = QLabel(I18N.t("auto_loc_lbl"))
        self.auto_loc_lbl.setObjectName("SecondaryLabel")

        self.auto_loc_combo = QComboBox()
        self.auto_loc_combo.setIconSize(QSize(24, 16))
        self.auto_loc_combo.setMinimumWidth(180)
        self.auto_loc_combo.currentIndexChanged.connect(self._on_auto_loc_combo_changed)

        self.refresh_pool_btn = VectorIconButton("refresh", size=34)
        self.refresh_pool_btn.setToolTip(I18N.t("refresh_pool_tip"))
        self.refresh_pool_btn.clicked.connect(self.refresh_auto_pool_requested.emit)

        self.ping_out_btn = ActionPillButton("bolt", I18N.t("ping_outputs_btn"), variant="ghost")
        self.ping_out_btn.clicked.connect(self.ping_verified_requested.emit)

        self.clear_out_btn = VectorIconButton("trash", size=34, danger_hover=True)
        self.clear_out_btn.setToolTip(I18N.t("clear_outputs_tip"))
        self.clear_out_btn.clicked.connect(self.clear_verified_requested.emit)

        out_row.addWidget(self.out_lbl)
        out_row.addWidget(self.output_combo, 3)
        out_row.addSpacing(6)
        out_row.addWidget(self.auto_loc_lbl)
        out_row.addWidget(self.auto_loc_combo, 2)
        out_row.addWidget(self.refresh_pool_btn)
        out_row.addSpacing(4)
        out_row.addWidget(self.ping_out_btn)
        out_row.addWidget(self.clear_out_btn)

        sw_row = QHBoxLayout()
        sw_row.setSpacing(12)

        self.sw_sys_proxy = AnimatedToggleSwitch(checked=True)
        self.sw_sys_proxy.toggled.connect(self.system_proxy_toggled.emit)
        self.lbl_sys_proxy = QLabel(I18N.t("sw_sys_proxy"))
        self.lbl_sys_proxy.setObjectName("SecondaryLabel")

        self.sw_tun = AnimatedToggleSwitch(checked=False)
        self.sw_tun.toggled.connect(self.tun_mode_toggled.emit)
        self.lbl_tun = QLabel(I18N.t("sw_tun_mode"))
        self.lbl_tun.setObjectName("SecondaryLabel")
        self.tun_pill = QLabel("OFF")
        self.tun_pill.setObjectName("MutedPill")
        enforce_english_ltr(self.tun_pill, mono_size=9, bold=True)

        self.sw_autopilot = AnimatedToggleSwitch(checked=True)
        self.sw_autopilot.toggled.connect(self._on_autopilot_user_toggled)
        self.lbl_autopilot = QLabel(I18N.t("sw_autopilot"))
        self.lbl_autopilot.setObjectName("SecondaryLabel")

        sw_row.addWidget(self.sw_sys_proxy)
        sw_row.addWidget(self.lbl_sys_proxy)
        sw_row.addSpacing(12)
        sw_row.addWidget(self.sw_tun)
        sw_row.addWidget(self.lbl_tun)
        sw_row.addWidget(self.tun_pill)
        sw_row.addSpacing(12)
        sw_row.addWidget(self.sw_autopilot)
        sw_row.addWidget(self.lbl_autopilot)
        sw_row.addStretch()

        dock_vbox.addLayout(out_row)
        dock_vbox.addLayout(sw_row)
        root.addWidget(self.dock_card)

        self._rebuild_output_combo()
        self._rebuild_auto_location_combo()
        self._sync_auto_location_enabled_state()
        self._refresh_visual_route()
        _attach_v170_home_hub(self)
        # Remove bottom RouteTopologyStrip cleanly (v1.8.0)
        for _rts in self.findChildren(RouteTopologyStrip):
            _rts.setVisible(False)
            _rts.setMaximumHeight(0)
        self._hide_route_topology_strip_v181 = True

    def selected_output_key(self) -> str:
        data = self.output_combo.currentData()
        return str(data) if data is not None else self.SMART_AUTO_KEY

    def selected_auto_location_code(self) -> str:
        data = self.auto_loc_combo.currentData()
        return str(data).strip().upper() if data is not None else (self._selected_auto_location or "ALL")

    def on_auto_locations_updated(self, locations: list, selected_code: str = "") -> None:
        self._auto_locations = [dict(x) for x in (locations or []) if isinstance(x, dict)]
        if selected_code and str(selected_code).strip():
            self._selected_auto_location = str(selected_code).strip().upper()
        elif not self._selected_auto_location:
            self._selected_auto_location = "ALL"
        self._rebuild_auto_location_combo()
        self._sync_auto_location_enabled_state()

    def _rebuild_auto_location_combo(self) -> None:
        target_code = str(self._selected_auto_location or "ALL").strip().upper()
        is_en = I18N.lang == "en"

        with QSignalBlocker(self.auto_loc_combo):
            self.auto_loc_combo.clear()
            matched_idx = 0

            if not self._auto_locations:
                self.auto_loc_combo.addItem(
                    make_flag_qicon("ALL", 24, 16),
                    I18N.t("auto_loc_all_default"),
                    "ALL",
                )
                self.auto_loc_combo.setCurrentIndex(0)
                return

            for idx, item in enumerate(self._auto_locations):
                code = str(item.get("code") or "ALL").strip().upper()
                if code == "UK":
                    code = "GB"

                raw_label = str(
                    item.get("label_en" if is_en else "label_fa")
                    or item.get("label_fa" if is_en else "label_en")
                    or ""
                ).strip()
                if not raw_label:
                    cname = str(
                        item.get("name_en" if is_en else "name_fa")
                        or GeoFlagResolver.get_spec(code).localized_name()
                    ).strip()
                    cnt = get_int(item, "count", 0)
                    if code == "ALL":
                        raw_label = f"{cname} — {cnt}" if cnt > 0 else cname
                    else:
                        raw_label = f"{cname} ({code}) — {cnt}" if cnt > 0 else f"{cname} ({code})"

                icon_code = "" if code == "ALL" else code
                self.auto_loc_combo.addItem(
                    make_flag_qicon(icon_code, 24, 16),
                    strip_emojis(raw_label),
                    code,
                )
                if code == target_code:
                    matched_idx = idx

            self.auto_loc_combo.setCurrentIndex(matched_idx)
            actual_data = self.auto_loc_combo.itemData(matched_idx)
            if actual_data is not None:
                self._selected_auto_location = str(actual_data).strip().upper()

    def _on_auto_loc_combo_changed(self, idx: int) -> None:
        if idx < 0:
            return
        code = self.selected_auto_location_code()
        if code:
            self._selected_auto_location = code
            self.auto_location_changed.emit(code)

    def _sync_auto_location_enabled_state(self) -> None:
        is_auto = bool(self._autopilot_enabled) or (
            self.selected_output_key() in (self.SMART_AUTO_KEY, "__smart_pool__")
        )
        self.auto_loc_lbl.setEnabled(is_auto)
        self.auto_loc_combo.setEnabled(is_auto)
        self.refresh_pool_btn.setEnabled(is_auto)

    def _on_main_button_clicked(self) -> None:
        if self._is_connecting or self._is_connected:
            self.disconnect_triggered.emit()
        else:
            self.connect_triggered.emit(self.selected_output_key())

    def _on_autopilot_user_toggled(self, checked: bool) -> None:
        self._autopilot_enabled = bool(checked)
        if self._autopilot_enabled:
            with QSignalBlocker(self.output_combo):
                self.output_combo.setCurrentIndex(0)
            self._sync_auto_location_enabled_state()
            self.autopilot_toggled.emit(True)
        else:
            self.autopilot_toggled.emit(False)
            target_idx = -1
            if self._selected_profile_uid:
                target_idx = self.output_combo.findData(self._selected_profile_uid)
            if target_idx < 1 and self.output_combo.count() > 1:
                target_idx = 1
            if target_idx >= 1:
                with QSignalBlocker(self.output_combo):
                    self.output_combo.setCurrentIndex(target_idx)
                chosen_uid = str(self.output_combo.itemData(target_idx) or "")
                if chosen_uid:
                    self._selected_profile_uid = chosen_uid
                    self.output_selection_changed.emit(chosen_uid)
            self._sync_auto_location_enabled_state()
        self._refresh_visual_route()

    def _on_output_combo_changed(self, idx: int) -> None:
        if idx < 0:
            return
        key = self.selected_output_key()
        if key in (self.SMART_AUTO_KEY, "__smart_pool__"):
            self._autopilot_enabled = True
            set_switch_blocked(self.sw_autopilot, True)
            with QSignalBlocker(self.output_combo):
                self.output_combo.setCurrentIndex(0)
            self._sync_auto_location_enabled_state()
            self.autopilot_toggled.emit(True)
        else:
            self._autopilot_enabled = False
            self._selected_profile_uid = key
            set_switch_blocked(self.sw_autopilot, False)
            self._sync_auto_location_enabled_state()
            self.autopilot_toggled.emit(False)
            self.output_selection_changed.emit(key)
        self._refresh_visual_route()

    def set_vault_profiles_context(self, profiles: list[dict], selected_index: int = -1) -> None:
        self._vault_profiles = list(profiles or [])
        if 0 <= selected_index < len(self._vault_profiles):
            self._selected_profile_uid = extract_profile_uid(self._vault_profiles[selected_index], selected_index)
        else:
            for i, p in enumerate(self._vault_profiles):
                if get_bool(p, "is_selected", False):
                    self._selected_profile_uid = extract_profile_uid(p, i)
                    break
        self._rebuild_output_combo()
        self._sync_auto_location_enabled_state()

    def set_verified_outputs(self, outputs: list[dict], select_uid: str = "") -> None:
        self._verified_outputs = list(outputs or [])
        if select_uid:
            self._selected_profile_uid = select_uid
        self._rebuild_output_combo()
        self._sync_auto_location_enabled_state()
        self._refresh_visual_route()

    def _collect_selectable_configs(self) -> list[dict]:
        combined: list[dict] = []
        seen_uids: set[str] = set()

        for idx, item in enumerate(self._verified_outputs):
            uid = extract_profile_uid(item, idx)
            if uid and uid not in seen_uids:
                seen_uids.add(uid)
                combined.append(item)

        for idx, prof in enumerate(self._vault_profiles):
            uid = extract_profile_uid(prof, idx)
            st = str(prof.get("status") or "").upper()
            is_sel = (uid == self._selected_profile_uid) or get_bool(prof, "is_selected", False)
            if uid and (uid not in seen_uids) and (st == "VERIFIED" or is_sel):
                seen_uids.add(uid)
                combined.append(prof)

        return combined

    def _rebuild_output_combo(self) -> None:
        candidates = self._collect_selectable_configs()
        with QSignalBlocker(self.output_combo):
            self.output_combo.clear()
            self.output_combo.addItem(
                make_vector_qicon("bolt", "#FFD000", 18),
                I18N.t("smart_auto_pool"),
                self.SMART_AUTO_KEY,
            )

            matched_idx = -1
            for idx, item in enumerate(candidates):
                uid = extract_profile_uid(item, idx)
                name = GeoFlagResolver.clean_display_name(
                    str(item.get("name") or item.get("title") or f"Output #{idx + 1}")
                )
                proto = str(item.get("protocol") or "VLESS").upper()
                vec = str(item.get("vector_id") or item.get("cached_vector_id") or item.get("preferred_vector_id") or "AUTO")
                ping = get_int(item, "ping_ms", 0)
                ping_str = f"{ping}ms" if ping > 0 else "OK"
                cc = GeoFlagResolver.resolve_code(item)
                label = I18N.t("verified_item_fmt", name=name, proto=proto, vec=vec, ping=ping_str)
                if is_gemini_verified(item):
                    label = f"{label} [Gemini]"
                self.output_combo.addItem(make_flag_qicon(cc, 24, 16), label, uid)
                if uid == self._selected_profile_uid:
                    matched_idx = idx + 1

            if self._autopilot_enabled:
                self.output_combo.setCurrentIndex(0)
            elif matched_idx >= 1:
                self.output_combo.setCurrentIndex(matched_idx)
            elif self.output_combo.count() > 1:
                self.output_combo.setCurrentIndex(1)
            else:
                self.output_combo.setCurrentIndex(0)

    def sync_autopilot_state(self, autopilot_enabled: bool, selected_uid: str = "") -> None:
        self._autopilot_enabled = bool(autopilot_enabled)
        if selected_uid:
            self._selected_profile_uid = selected_uid
        set_switch_blocked(self.sw_autopilot, self._autopilot_enabled)
        self._rebuild_output_combo()
        self._sync_auto_location_enabled_state()

    def sync_switches(self, settings: dict) -> None:
        if "system_proxy" in settings:
            set_switch_blocked(self.sw_sys_proxy, get_bool(settings, "system_proxy", True))

        if ("auto_mode_enabled" in settings) or ("autopilot_enabled" in settings) or ("autopilot" in settings):
            if "auto_mode_enabled" in settings:
                ap_on = get_bool(settings, "auto_mode_enabled", True)
            elif "autopilot_enabled" in settings:
                ap_on = get_bool(settings, "autopilot_enabled", True)
            else:
                ap_on = get_bool(settings, "autopilot", True)
            sel_uid = str(settings.get("active_profile_uid") or self._selected_profile_uid)
            self.sync_autopilot_state(ap_on, sel_uid)

        if "selected_auto_location" in settings or "auto_location" in settings:
            loc_code = str(settings.get("selected_auto_location") or settings.get("auto_location") or "").strip().upper()
            if loc_code:
                self._selected_auto_location = loc_code
                self._rebuild_auto_location_combo()

        if ("tun_enabled" in settings) or ("tun_badge" in settings):
            tun_en = bool(settings.get("tun_enabled"))
            tun_b = str(settings.get("tun_badge") or "")
            self.apply_tun_status(tun_en, tun_en and self._is_connected, "", tun_b)

    def apply_tun_status(
        self,
        enabled: bool,
        active: bool = False,
        detail: str = "",
        tun_badge: str = "",
    ) -> None:
        tun_en = bool(enabled)
        set_switch_blocked(self.sw_tun, tun_en)

        badge_upper = str(tun_badge or "").strip().upper()
        is_on = (badge_upper == "ON") or tun_en or bool(active)
        self.tun_pill.setText("ON" if is_on else "OFF")
        obj = "EmeraldPill" if is_on else "MutedPill"
        if self.tun_pill.objectName() != obj:
            self.tun_pill.setObjectName(obj)
            self.tun_pill.style().unpolish(self.tun_pill)
            self.tun_pill.style().polish(self.tun_pill)
        if detail:
            self.tun_pill.setToolTip(strip_emojis(detail))

    def _resolve_current_output_dict(self) -> dict:
        sel = self.selected_output_key()
        if sel != self.SMART_AUTO_KEY:
            for item in self._collect_selectable_configs():
                if extract_profile_uid(item, -1) == sel:
                    return item
        if self._verified_outputs:
            return self._verified_outputs[0]
        if self._vault_profiles:
            return self._vault_profiles[0]
        return {}

    def _set_gemini_pill_state(self, ready: bool, show_unverified: bool) -> None:
        if ready:
            self.gemini_pill.setText(I18N.t("gemini_ready"))
            if self.gemini_pill.objectName() != "EmeraldPill":
                self.gemini_pill.setObjectName("EmeraldPill")
                self.gemini_pill.style().unpolish(self.gemini_pill)
                self.gemini_pill.style().polish(self.gemini_pill)
            self.gemini_pill.show()
        elif show_unverified:
            self.gemini_pill.setText(I18N.t("gemini_unverified"))
            if self.gemini_pill.objectName() != "MutedPill":
                self.gemini_pill.setObjectName("MutedPill")
                self.gemini_pill.style().unpolish(self.gemini_pill)
                self.gemini_pill.style().polish(self.gemini_pill)
            self.gemini_pill.show()
        else:
            self.gemini_pill.hide()

    def _refresh_visual_route(self) -> None:
        snap = self._last_snap
        ping = get_int(snap, "ping_ms", 0) if self._is_connected else 0

        if self._is_connected:
            eg_code = str(snap.get("egress_country_code") or "").strip().upper()
            if eg_code == "UK":
                eg_code = "GB"

            raw_ip = str(snap.get("egress_ip") or "").strip()
            disp_ip = raw_ip if (raw_ip and raw_ip not in ("—", "---")) else "---"

            dest_label = strip_emojis(str(snap.get("destination_label") or "").strip())
            if not dest_label or dest_label in ("—", "---"):
                eg_name = strip_emojis(str(snap.get("egress_country") or "").strip())
                if eg_name and eg_code:
                    dest_label = f"{eg_name} ({eg_code})"
                elif eg_name:
                    dest_label = eg_name
                elif eg_code:
                    spec_c = GeoFlagResolver.get_spec(eg_code)
                    dest_label = f"{spec_c.localized_name()} ({eg_code})"
                else:
                    dest_label = "---"

            has_explicit_gem = "gemini_ready" in snap
            gem_ok = get_bool(snap, "gemini_ready", False) if has_explicit_gem else is_gemini_verified(snap)
        else:
            eg_code = ""
            disp_ip = "---"
            dest_label = "---"
            has_explicit_gem = False
            gem_ok = False

        self.radar_core.set_country_code(eg_code)
        self.route_strip.set_route_state(
            dest_code=eg_code,
            ip_text=disp_ip,
            ping_ms=ping,
            phase=self._ui_phase,
            gemini_ready=gem_ok,
            dest_label=dest_label,
        )
        self._set_gemini_pill_state(
            ready=gem_ok,
            show_unverified=(self._is_connected and has_explicit_gem and not gem_ok),
        )

        self.ip_card.value_lbl.setText(disp_ip)
        if self.ip_card.flag_badge is not None:
            self.ip_card.flag_badge.set_country_code(eg_code)
        if self.ip_card.sub_lbl is not None:
            if self._is_connected and eg_code:
                self.ip_card.sub_lbl.setText(dest_label)
            else:
                self.ip_card.sub_lbl.setText("---")

    def apply_telemetry(self, snap: dict) -> None:
        _conn_now = bool(snap.get('is_connected', False) if isinstance(snap, dict) else getattr(snap, 'is_connected', False))
        if not _conn_now and hasattr(self, 'reset_home_e2e_ping_ui'):
            self.reset_home_e2e_ping_ui()
        self._last_snap = dict(snap)
        raw_phase = str(snap.get("ui_phase") or "").upper()
        raw_state = str(snap.get("state") or "disconnected").lower()

        def_conn = (raw_phase == "CONNECTING") or (raw_state in ("connecting", "probing", "scanning", "starting"))
        def_ok = (raw_phase == "CONNECTED") or (raw_state in ("connected", "online", "active"))

        self._is_connecting = get_bool(snap, "is_connecting", def_conn)
        self._is_connected = get_bool(snap, "is_connected", def_ok)

        if self._is_connecting:
            self._ui_phase = "CONNECTING"
        elif self._is_connected:
            self._ui_phase = "CONNECTED"
        elif raw_phase == "ERROR" or raw_state in ("error", "failed"):
            self._ui_phase = "ERROR"
        else:
            self._ui_phase = "IDLE"

        tun_en = bool(snap.get("tun_enabled"))
        tun_b = str(snap.get("tun_badge") or "")
        self.apply_tun_status(tun_en, tun_en and self._is_connected, "", tun_b)

        snap_uid = str(snap.get("active_profile_uid") or "").strip()
        if "auto_mode_enabled" in snap:
            self.sync_autopilot_state(bool(snap.get("auto_mode_enabled")), snap_uid)
        elif "autopilot_enabled" in snap:
            self.sync_autopilot_state(bool(snap.get("autopilot_enabled")), snap_uid)
        elif self._autopilot_enabled:
            with QSignalBlocker(self.output_combo):
                self.output_combo.setCurrentIndex(0)
            self._sync_auto_location_enabled_state()
        elif snap_uid and snap_uid != self._selected_profile_uid:
            self.sync_autopilot_state(False, snap_uid)

        if "selected_auto_location" in snap:
            loc_c = str(snap.get("selected_auto_location") or "").strip().upper()
            if loc_c and loc_c != self._selected_auto_location:
                self._selected_auto_location = loc_c
                self._rebuild_auto_location_combo()

        self.radar_core.set_ui_phase(self._ui_phase)
        self.connect_btn.set_phase_and_label(self._ui_phase, str(snap.get("button_text") or ""))
        self.chronometer.set_uptime_state(str(snap.get("uptime_label") or "00:00:00"), self._is_connected)

        default_head = (
            I18N.t("status_connecting")
            if self._is_connecting
            else (I18N.t("status_connected") if self._is_connected else I18N.t("status_idle"))
        )
        raw_head = strip_emojis(str(snap.get("status_headline") or ""))
        self.headline_lbl.setText(raw_head if (raw_head and I18N.lang == "fa") else default_head)

        raw_det = strip_emojis(str(snap.get("status_detail") or ""))
        self.detail_lbl.setText(raw_det if raw_det else I18N.t("sub_idle"))

        vec_id = strip_emojis(str(snap.get("active_vector_id") or "AUTO"))
        self.vec_pill.setText(vec_id)

        rx_kbps = float(snap.get("rx_rate_kbps") or 0.0) if self._is_connected else 0.0
        tx_kbps = float(snap.get("tx_rate_kbps") or 0.0) if self._is_connected else 0.0
        ping_ms = get_int(snap, "ping_ms", 0) if self._is_connected else 0

        rx_lbl = str(snap.get("rx_rate_label") or "").strip()
        tx_lbl = str(snap.get("tx_rate_label") or "").strip()

        if (not self._is_connected) or (rx_kbps <= 0.0):
            self.dl_card.value_lbl.setText("0 B/s")
            if self.dl_card.sparkline:
                self.dl_card.sparkline.reset_flat()
        else:
            self.dl_card.value_lbl.setText(rx_lbl if rx_lbl else format_rate_kbps(rx_kbps))
            if self.dl_card.sparkline:
                self.dl_card.sparkline.push_sample(rx_kbps)

        if (not self._is_connected) or (tx_kbps <= 0.0):
            self.ul_card.value_lbl.setText("0 B/s")
            if self.ul_card.sparkline:
                self.ul_card.sparkline.reset_flat()
        else:
            self.ul_card.value_lbl.setText(tx_lbl if tx_lbl else format_rate_kbps(tx_kbps))
            if self.ul_card.sparkline:
                self.ul_card.sparkline.push_sample(tx_kbps)

        if (not self._is_connected) or (ping_ms <= 0):
            self.ping_card.value_lbl.setText("---")
            if self.ping_card.sparkline:
                self.ping_card.sparkline.reset_flat()
        else:
            self.ping_card.value_lbl.setText(f"{ping_ms} ms")
            if self.ping_card.sparkline:
                self.ping_card.sparkline.push_sample(float(ping_ms))

        self._refresh_visual_route()
        _dns_ov = getattr(self, '_active_dns_status_override', '')
        if _dns_ov:
            for _lbl in self.findChildren(QLabel):
                if 'خروجی' in (_lbl.text() or '') and len(_lbl.text()) > 12:
                    _lbl.setText(f'تونل DNS فعال: {_dns_ov}')
                    break

    def retranslate_ui(self) -> None:
        self.connect_btn.retranslate_ui()
        self.out_lbl.setText(I18N.t("output_selector_lbl"))
        self.auto_loc_lbl.setText(I18N.t("auto_loc_lbl"))
        self.refresh_pool_btn.setToolTip(I18N.t("refresh_pool_tip"))
        self.ping_out_btn.set_label_text(I18N.t("ping_outputs_btn"))
        self.clear_out_btn.setToolTip(I18N.t("clear_outputs_tip"))
        self.lbl_sys_proxy.setText(I18N.t("sw_sys_proxy"))
        self.lbl_tun.setText(I18N.t("sw_tun_mode"))
        self.lbl_autopilot.setText(I18N.t("sw_autopilot"))
        for c in (self.ip_card, self.ping_card, self.dl_card, self.ul_card):
            c.retranslate_ui()
        self._rebuild_output_combo()
        self._rebuild_auto_location_combo()
        self._sync_auto_location_enabled_state()
        if self._last_snap:
            self.apply_telemetry(self._last_snap)
        else:
            self.headline_lbl.setText(I18N.t("status_idle"))
            self.detail_lbl.setText(I18N.t("sub_idle"))
            self._refresh_visual_route()

    def set_palette_theme(self, palette: ThemePalette) -> None:
        self._palette = palette
        self.radar_core.set_palette_theme(palette)
        self.connect_btn.set_palette_theme(palette)
        self.chronometer.set_palette_theme(palette)
        self.route_strip.set_palette_theme(palette)
        self.dock_card.set_palette_theme(palette)
        self.refresh_pool_btn.set_palette_theme(palette)
        self.ping_out_btn.set_palette_theme(palette)
        self.clear_out_btn.set_palette_theme(palette)
        for sw in (self.sw_sys_proxy, self.sw_tun, self.sw_autopilot):
            sw.set_palette_theme(palette)
        for c in (self.ip_card, self.ping_card, self.dl_card, self.ul_card):
            c.set_palette_theme(palette)

    def _on_home_e2e_ping_ui(self, ms: int) -> None:
        if hasattr(self, "btn_home_e2e_ping"):
            self.btn_home_e2e_ping.setEnabled(True)
        val_lbl = getattr(self, "_e2e_ping_value_lbl", None)
        if val_lbl is None:
            return
        if int(ms) > 0:
            val_lbl.setText(f"{int(ms)} ms")
        else:
            val_lbl.setText("Timeout")

    def reset_home_e2e_ping_ui(self) -> None:
        val_lbl = getattr(self, "_e2e_ping_value_lbl", None)
        if val_lbl is not None:
            val_lbl.setText("---")

    def prune_home_outbound_combo(self, live_configs: list) -> None:
        """Removes deleted/ghost configs & duplicates from HomePage's Final Outbound dropdown and cleans BiDi labels."""
        from PySide6.QtWidgets import QComboBox
        live_uids = set()
        live_names = set()
        live_hosts = set()
        for cfg in (live_configs or []):
            if not isinstance(cfg, dict): continue
            u = str(cfg.get('uid') or '').strip()
            nm = str(cfg.get('name') or '').strip().lower()
            h = str(cfg.get('host') or '').strip().lower()
            if u: live_uids.add(u)
            if nm: live_names.add(nm)
            if h: live_hosts.add(h)
        for cb in self.findChildren(QComboBox):
            # Skip location selector combos
            if cb.count() == 0: continue
            sample_txts = ' '.join(cb.itemText(i) for i in range(min(cb.count(), 4)))
            if 'لوکیشن' in sample_txts or 'Location' in sample_txts:
                continue
            cb.blockSignals(True)
            try:
                seen_keys = set()
                for i in range(cb.count() - 1, -1, -1):
                    txt = (cb.itemText(i) or '').strip()
                    data = cb.itemData(i)
                    d_str = str(data or '').strip()
                    low_t = txt.lower()
                    # Always preserve Smart Auto-Pool sentinel option
                    if 'auto-pool' in low_t or 'خودکار' in txt or d_str in ('', 'AUTO', '__AUTO__', 'auto_pool'):
                        continue
                    # Check if this config still exists in live configs (by uid, name, or host)
                    uid_match = (d_str in live_uids) if (d_str and live_uids) else False
                    name_match = any(nm and nm in low_t for nm in live_names) if live_names else False
                    host_match = any(h and len(h) >= 4 and h in low_t for h in live_hosts) if live_hosts else False
                    if live_configs is not None and not (uid_match or name_match or host_match):
                        cb.removeItem(i)
                        continue
                    # Deduplicate identical entries
                    dedup_k = d_str if d_str else re.sub(r'\s+', ' ', low_t)
                    if dedup_k in seen_keys:
                        cb.removeItem(i)
                        continue
                    seen_keys.add(dedup_k)
            finally:
                cb.blockSignals(False)














class ConfigsPage(QWidget):
    send_config_to_lab_requested = Signal(str, int)
    open_dns_profiles_requested = Signal()
    select_active_requested = Signal(object)
    import_clipboard_requested = Signal(str, str)
    import_files_requested = Signal(list, str)
    refresh_single_sub_requested = Signal(str)
    refresh_all_subs_requested = Signal()
    new_config_requested = Signal(str)
    edit_config_requested = Signal(object)
    delete_configs_requested = Signal(list)
    ping_configs_requested = Signal(object)
    probe_gemini_requested = Signal(object)
    sort_requested = Signal(str)
    dedup_requested = Signal()
    remove_dead_requested = Signal()
    export_verified_requested = Signal()
    send_batch_to_lab_requested = Signal(list, str)
    manage_subs_requested = Signal()
    hunt_subscription_requested = Signal(str, str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._palette: ThemePalette = DARK_PALETTE
        self._profiles: list[dict] = []
        self._subscriptions: list[dict] = []
        self._selected_index = -1
        self._current_group_key = "__ALL__"
        self._checked_uids: set[str] = set()
        self._visible_rows: list[tuple[int, str, dict]] = []
        self._syncing_table = False
        self.setAcceptDrops(True)

        root = QVBoxLayout(self)
        root.setContentsMargins(20, 12, 20, 14)
        root.setSpacing(10)

        hdr = QHBoxLayout()
        hdr.setSpacing(8)
        t_col = QVBoxLayout()
        t_col.setSpacing(2)
        self.title_lbl = QLabel(I18N.t("vault_title"))
        self.title_lbl.setObjectName("PageTitle")
        self.sub_lbl = QLabel(I18N.t("vault_subtitle"))
        self.sub_lbl.setObjectName("MutedLabel")
        t_col.addWidget(self.title_lbl)
        t_col.addWidget(self.sub_lbl)

        self.hunt_sub_btn = ActionPillButton("bolt", I18N.t("hunt_sub_btn"), variant="emerald")
        self.hunt_sub_btn.clicked.connect(self._on_hunt_sub_clicked)

        self.manage_subs_btn = ActionPillButton("plus", I18N.t("manage_subs_btn"), variant="ghost")
        self.manage_subs_btn.clicked.connect(self.manage_subs_requested.emit)

        hdr.addLayout(t_col, 1)
        hdr.addWidget(self.hunt_sub_btn)
        hdr.addWidget(self.manage_subs_btn)
        root.addLayout(hdr)

        self.tabs_card = NeuCard(mode="inset", radius=14.0, depth=3.8, pad=3.0)
        tabs_outer = QHBoxLayout(self.tabs_card)
        tabs_outer.setContentsMargins(10, 6, 10, 6)
        tabs_outer.setSpacing(6)
        self.group_tabs_host = QWidget()
        self.group_tabs_layout = QHBoxLayout(self.group_tabs_host)
        self.group_tabs_layout.setContentsMargins(0, 0, 0, 0)
        self.group_tabs_layout.setSpacing(6)
        self.group_btn_group = QButtonGroup(self)
        self.group_btn_group.setExclusive(True)
        tabs_outer.addWidget(self.group_tabs_host, 1)
        root.addWidget(self.tabs_card)

        self.toolbar_card = NeuCard(mode="raised", radius=16.0, depth=4.4, pad=5.0)
        toolbar = QHBoxLayout(self.toolbar_card)
        toolbar.setContentsMargins(14, 10, 14, 10)
        toolbar.setSpacing(7)

        self.btn_import = ActionPillButton("plus", I18N.t("import_clip_btn"), variant="ghost")
        self.btn_import.clicked.connect(self._import_from_clipboard)

        self.btn_import_file = ActionPillButton("upload", I18N.t("import_file_btn"), variant="ghost")
        self.btn_import_file.clicked.connect(self._import_from_files)

        self.btn_upd_this_sub = ActionPillButton("refresh", I18N.t("btn_update_this_sub"), variant="ghost")
        self.btn_upd_this_sub.clicked.connect(self._on_refresh_this_sub)

        self.btn_upd_all_subs = ActionPillButton("refresh", I18N.t("btn_update_all_subs"), variant="emerald")
        self.btn_upd_all_subs.clicked.connect(self._on_refresh_all_subs)


        self.btn_new = ActionPillButton("edit", I18N.t("new_config_btn"), variant="ghost")
        self.btn_new.clicked.connect(self._request_new_in_group)

        self.btn_ping = ActionPillButton("bolt", I18N.t("ping_btn"), variant="ghost")
        self.btn_ping.clicked.connect(self._ping_selected_or_tab)

        self.btn_gemini = ActionPillButton("gemini", I18N.t("probe_gemini_btn"), variant="emerald")
        self.btn_gemini.clicked.connect(self._probe_gemini_selected_or_tab)

        self.btn_sort = QPushButton(I18N.t("sort_ping_btn"))
        self.btn_sort.setObjectName("GhostBtn")
        self.btn_sort.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_sort.clicked.connect(lambda: self.sort_requested.emit("ping"))

        self.btn_dedup = QPushButton(I18N.t("dedup_btn"))
        self.btn_dedup.setObjectName("GhostBtn")
        self.btn_dedup.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_dedup.clicked.connect(self.dedup_requested.emit)

        self.btn_rm_dead = QPushButton(I18N.t("remove_dead_btn"))
        self.btn_rm_dead.setObjectName("DangerBtn")
        self.btn_rm_dead.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_rm_dead.clicked.connect(self.remove_dead_requested.emit)

        self.btn_send_lab = ActionPillButton("lab", I18N.t("send_to_lab_btn", n=0), variant="gold")
        self.btn_send_lab.clicked.connect(self._send_checked_or_tab_to_lab)

        toolbar.addWidget(self.btn_import)
        toolbar.addWidget(self.btn_import_file)
        toolbar.addWidget(self.btn_upd_this_sub)
        toolbar.addWidget(self.btn_upd_all_subs)
        toolbar.addWidget(self.btn_new)
        toolbar.addWidget(self.btn_ping)
        toolbar.addWidget(self.btn_gemini)
        toolbar.addWidget(self.btn_sort)
        toolbar.addWidget(self.btn_dedup)
        toolbar.addWidget(self.btn_rm_dead)
        toolbar.addStretch()
        toolbar.addWidget(self.btn_send_lab)
        root.addWidget(self.toolbar_card)

        filter_row = QHBoxLayout()
        filter_row.setSpacing(10)
        self.chk_select_all = QCheckBox(I18N.t("col_sel"))
        self.chk_select_all.toggled.connect(self._on_select_all_toggled)

        self.search_edit = QLineEdit()
        self.search_edit.setPlaceholderText(I18N.t("search_vault_ph"))
        self.search_edit.textChanged.connect(lambda _t: self._rebuild_table())

        filter_row.addWidget(self.chk_select_all)
        filter_row.addWidget(self.search_edit, 1)
        root.addLayout(filter_row)

        self.table = QTableWidget(0, 8)
        self.table.setObjectName("VaultTable")
        self.table.setAlternatingRowColors(True)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.verticalHeader().setVisible(False)
        self.table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self._open_context_menu)
        self.table.itemChanged.connect(self._on_item_check_changed)
        self.table.cellDoubleClicked.connect(self._on_row_double_clicked)

        hh = self.table.horizontalHeader()
        hh.setSectionResizeMode(0, QHeaderView.ResizeMode.Fixed)
        self.table.setColumnWidth(0, 46)
        hh.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        hh.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        hh.setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        hh.setSectionResizeMode(4, QHeaderView.ResizeMode.ResizeToContents)
        hh.setSectionResizeMode(5, QHeaderView.ResizeMode.ResizeToContents)
        hh.setSectionResizeMode(6, QHeaderView.ResizeMode.ResizeToContents)
        hh.setSectionResizeMode(7, QHeaderView.ResizeMode.ResizeToContents)

        root.addWidget(self.table, 1)

        QShortcut(QKeySequence("Ctrl+A"), self, activated=self._shortcut_select_all)
        QShortcut(QKeySequence("Ctrl+V"), self, activated=self._import_from_clipboard)
        QShortcut(QKeySequence(Qt.Key.Key_Delete), self, activated=self._delete_target_uids)

        self._apply_table_headers()
        self._rebuild_group_tabs()
        _reorganize_configs_page_toolbars(self)
        _attach_v180_dns_scanner_and_config_buttons(configs_page=self)

    def _on_hunt_sub_clicked(self) -> None:
        if self._current_group_key not in ("__ALL__", "Manual"):
            self.hunt_subscription_requested.emit(self._current_group_key, self._current_group_key)
            return
        dlg = HuntSubscriptionDialog(
            subscriptions=self._subscriptions,
            groups=self.known_group_names(),
            palette=self._palette,
            parent=self.window(),
        )
        if dlg.exec() == QDialog.DialogCode.Accepted:
            target_sub, custom_title = dlg.collected_target()
            if target_sub:
                self.hunt_subscription_requested.emit(target_sub, custom_title)

    def _apply_table_headers(self) -> None:
        headers = [
            I18N.t("col_sel"),
            I18N.t("col_proto"),
            I18N.t("col_name"),
            I18N.t("col_endpoint"),
            I18N.t("col_group"),
            I18N.t("col_vector"),
            I18N.t("col_gemini"),
            I18N.t("col_ping"),
        ]
        self.table.setHorizontalHeaderLabels(headers)

    def known_group_names(self) -> list[str]:
        names = ["Manual"]
        for s in self._subscriptions:
            if isinstance(s, dict):
                t = strip_emojis(str(s.get("title") or s.get("name") or "")).strip()
                if t and t not in names:
                    names.append(t)
        for p in self._profiles:
            g = extract_profile_group(p)
            if g and g not in names:
                names.append(g)
        return names

    def active_import_group(self) -> str:
        if self._current_group_key in ("__ALL__", "Manual"):
            return "Manual"
        return self._current_group_key

    def set_subscriptions(self, subs: list) -> None:
        self._subscriptions = list(subs or [])
        self._rebuild_group_tabs()

    def set_profiles(self, profiles: list[dict], selected_index: int = -1) -> None:
        self._profiles = list(profiles or [])
        self._selected_index = selected_index
        valid_uids = {extract_profile_uid(p, i) for i, p in enumerate(self._profiles)}
        self._checked_uids.intersection_update(valid_uids)
        self._rebuild_group_tabs()
        self._rebuild_table()

    def _rebuild_group_tabs(self) -> None:
        counts: dict[str, int] = {"Manual": 0}
        for g in self.known_group_names():
            counts.setdefault(g, 0)
        for p in self._profiles:
            g = extract_profile_group(p)
            counts[g] = counts.get(g, 0) + 1

        while self.group_tabs_layout.count():
            item = self.group_tabs_layout.takeAt(0)
            if item.widget():
                self.group_btn_group.removeButton(item.widget())
                item.widget().deleteLater()

        tab_defs = [("__ALL__", I18N.t("tab_all", n=len(self._profiles)))]
        tab_defs.append(("Manual", I18N.t("tab_manual", n=counts.get("Manual", 0))))
        for g_name, cnt in counts.items():
            if g_name != "Manual":
                tab_defs.append((g_name, f"{g_name} ({cnt})"))

        valid_keys = {k for k, _ in tab_defs}
        if self._current_group_key not in valid_keys:
            self._current_group_key = "__ALL__"

        for key, label in tab_defs:
            btn = NeuGroupTabButton(label, self._palette, self.group_tabs_host)
            btn.setChecked(key == self._current_group_key)
            btn.clicked.connect(lambda _c=False, k=key: self._select_group_tab(k))
            self.group_btn_group.addButton(btn)
            self.group_tabs_layout.addWidget(btn)

        self.group_tabs_layout.addStretch()

    def _select_group_tab(self, key: str) -> None:
        self._current_group_key = key
        self._rebuild_group_tabs()
        self._rebuild_table()

    def _rebuild_table(self) -> None:
        self._syncing_table = True
        self.table.setUpdatesEnabled(False)
        try:
            q = self.search_edit.text().strip().lower()
            self._visible_rows.clear()

            for idx, p in enumerate(self._profiles):
                grp = extract_profile_group(p)
                if (self._current_group_key != "__ALL__") and (grp != self._current_group_key):
                    continue
                uid = extract_profile_uid(p, idx)
                if q:
                    hay = " ".join(
                        str(p.get(k) or "")
                        for k in ("name", "title", "protocol", "host", "original_host", "address", "sni", "cached_vector_id")
                    ).lower()
                    if q not in hay and q not in grp.lower():
                        continue
                self._visible_rows.append((idx, uid, p))

            self.table.setRowCount(len(self._visible_rows))
            mono = make_mono_font(10, bold=True)
            mono_reg = make_mono_font(9, bold=False)

            for row_i, (orig_idx, uid, p) in enumerate(self._visible_rows):
                self.table.setRowHeight(row_i, 40)
                is_active = get_bool(p, "is_selected", orig_idx == self._selected_index)

                chk_item = QTableWidgetItem()
                chk_item.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable | Qt.ItemFlag.ItemIsUserCheckable)
                chk_item.setCheckState(Qt.CheckState.Checked if uid in self._checked_uids else Qt.CheckState.Unchecked)
                chk_item.setData(Qt.ItemDataRole.UserRole, uid)
                self.table.setItem(row_i, 0, chk_item)

                proto = str(p.get("protocol") or "VLESS").upper()
                proto_item = QTableWidgetItem(proto)
                proto_item.setFont(mono)
                proto_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                proto_item.setForeground(
                    QColor(self._palette.accent_primary if self._palette.is_dark else "#B45309")
                )
                self.table.setItem(row_i, 1, proto_item)

                raw_name = GeoFlagResolver.clean_display_name(str(p.get("name") or p.get("title") or ""))
                if not raw_name:
                    _cc_fb = GeoFlagResolver.resolve_code(p)
                    _sp_fb = GeoFlagResolver.get_spec(_cc_fb)
                    raw_name = f"{proto} • {_sp_fb.localized_name()} ({_cc_fb})" if _cc_fb else f"{proto} • Node #{orig_idx + 1}"
                prefix = "* " if is_active else ""
                cc = GeoFlagResolver.resolve_code(p)
                name_item = QTableWidgetItem(make_flag_qicon(cc, 24, 16), f"{prefix}{raw_name}")
                name_item.setFont(make_ui_font(10, QFont.Weight.ExtraBold if is_active else QFont.Weight.DemiBold))
                if is_active:
                    name_item.setForeground(QColor(self._palette.emerald))
                self.table.setItem(row_i, 2, name_item)

                host = str(p.get("host") or p.get("original_host") or p.get("address") or "---")
                port = get_int(p, "port", 443)
                ep_txt = f"{host}:{port}" if (host != "---" and ":" not in host) else host
                ep_item = QTableWidgetItem(ep_txt)
                ep_item.setFont(mono_reg)
                ep_item.setForeground(QColor(self._palette.text_secondary))
                self.table.setItem(row_i, 3, ep_item)

                grp_item = QTableWidgetItem(extract_profile_group(p))
                grp_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                grp_item.setForeground(QColor(self._palette.text_muted))
                self.table.setItem(row_i, 4, grp_item)

                vec = str(p.get("cached_vector_id") or p.get("preferred_vector_id") or "AUTO")
                vec_item = QTableWidgetItem(vec)
                vec_item.setFont(mono)
                vec_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                vec_item.setForeground(
                    QColor(self._palette.cyan) if vec != "AUTO" else QColor(self._palette.text_muted)
                )
                self.table.setItem(row_i, 5, vec_item)

                gem_ok = is_gemini_verified(p)
                raw_gem_st = str(p.get("gemini_status") or "").strip().upper()
                if gem_ok:
                    gem_item = QTableWidgetItem(
                        make_vector_qicon("gemini", self._palette.emerald, 14),
                        "Gemini",
                    )
                    gem_item.setFont(mono)
                    gem_item.setForeground(QColor(self._palette.emerald))
                elif raw_gem_st in ("BLOCKED", "FAIL", "FAILED", "NO", "FALSE"):
                    gem_item = QTableWidgetItem("BLOCKED")
                    gem_item.setFont(mono_reg)
                    gem_item.setForeground(QColor(self._palette.danger))
                else:
                    gem_item = QTableWidgetItem("---")
                    gem_item.setFont(mono_reg)
                    gem_item.setForeground(QColor(self._palette.text_muted))
                gem_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                self.table.setItem(row_i, 6, gem_item)

                ping = get_int(p, "ping_ms", 0)
                st_upper = str(p.get("status") or "").upper()
                if ping > 0:
                    ping_txt = f"{ping} ms"
                    ping_col = (
                        QColor(self._palette.emerald)
                        if ping <= 110
                        else (QColor(self._palette.accent_primary) if ping <= 230 else QColor(self._palette.warning))
                    )
                elif st_upper in ("DEAD", "TIMEOUT", "FAILED"):
                    ping_txt = "TIMEOUT"
                    ping_col = QColor(self._palette.danger)
                else:
                    ping_txt = "---"
                    ping_col = QColor(self._palette.text_muted)

                ping_item = QTableWidgetItem(ping_txt)
                ping_item.setFont(mono)
                ping_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                ping_item.setForeground(ping_col)
                self.table.setItem(row_i, 7, ping_item)

            self._update_send_lab_caption()
        finally:
            self.table.setUpdatesEnabled(True)
            self._syncing_table = False

    def _effective_target_uids(self) -> list[str]:
        if self._checked_uids:
            return [uid for _, uid, _ in self._visible_rows if uid in self._checked_uids]
        sel_rows = sorted({idx.row() for idx in self.table.selectionModel().selectedRows()})
        return [self._visible_rows[r][1] for r in sel_rows if 0 <= r < len(self._visible_rows)]

    def _update_send_lab_caption(self) -> None:
        cnt = len(self._checked_uids)
        if cnt > 0:
            self.btn_send_lab.set_label_text(I18N.t("send_to_lab_btn", n=cnt))
        elif self._current_group_key != "__ALL__":
            self.btn_send_lab.set_label_text(I18N.t("send_sub_to_lab_btn"))
        else:
            self.btn_send_lab.set_label_text(I18N.t("send_to_lab_btn", n=len(self._visible_rows)))

    def _on_item_check_changed(self, item: QTableWidgetItem) -> None:
        if self._syncing_table or item.column() != 0:
            return
        uid = str(item.data(Qt.ItemDataRole.UserRole) or "")
        if not uid:
            return
        if item.checkState() == Qt.CheckState.Checked:
            self._checked_uids.add(uid)
        else:
            self._checked_uids.discard(uid)
        self._update_send_lab_caption()

    def _on_select_all_toggled(self, checked: bool) -> None:
        for _, uid, _ in self._visible_rows:
            if checked:
                self._checked_uids.add(uid)
            else:
                self._checked_uids.discard(uid)
        self._rebuild_table()

    def _shortcut_select_all(self) -> None:
        self.chk_select_all.setChecked(True)

    def _on_row_double_clicked(self, row: int, _col: int) -> None:
        if 0 <= row < len(self._visible_rows):
            orig_idx, uid, _ = self._visible_rows[row]
            self.select_active_requested.emit(uid if uid else orig_idx)





    def _on_refresh_this_sub(self) -> None:
        grp = self.active_import_group()
        self.refresh_single_sub_requested.emit(grp)
        self.sub_lbl.setText(I18N.t("vault_feedback_sub_single", group=grp))

    def _on_refresh_all_subs(self) -> None:
        self.refresh_all_subs_requested.emit()
        self.sub_lbl.setText(I18N.t("vault_feedback_sub_all"))

    def _import_from_files(self) -> None:
        files, _ = QFileDialog.getOpenFileNames(
            self,
            I18N.t("import_file_dlg_title"),
            "",
            "Config Files (*.txt *.sub *.conf *.json);;All Files (*.*)",
        )
        if files:
            grp = self.active_import_group()
            self.import_files_requested.emit(list(files), grp)
            self.sub_lbl.setText(I18N.t("vault_feedback_imported_files", n=len(files), group=grp))

    def dragEnterEvent(self, event) -> None:
        if event.mimeData().hasUrls():
            event.acceptProposedAction()
        else:
            super().dragEnterEvent(event)

    def dropEvent(self, event) -> None:
        urls = event.mimeData().urls() if event.mimeData().hasUrls() else []
        local_files = [u.toLocalFile() for u in urls if u.isLocalFile() and os.path.isfile(u.toLocalFile())]
        if local_files:
            grp = self.active_import_group()
            self.import_files_requested.emit(local_files, grp)
            self.sub_lbl.setText(I18N.t("vault_feedback_imported_files", n=len(local_files), group=grp))
            event.acceptProposedAction()
        else:
            super().dropEvent(event)

    def _import_from_clipboard(self) -> None:
        clip = QGuiApplication.clipboard().text().strip()
        if clip:
            grp = self.active_import_group()
            self.import_clipboard_requested.emit(clip, grp)
            self.sub_lbl.setText(I18N.t("vault_feedback_imported", group=grp))
        else:
            self.sub_lbl.setText(I18N.t("vault_feedback_empty_clip"))

    def _request_new_in_group(self) -> None:
        self.new_config_requested.emit(self.active_import_group())

    def _ping_selected_or_tab(self) -> None:
        targets = self._effective_target_uids()
        if targets:
            self.ping_configs_requested.emit(targets)
        elif self._current_group_key != "__ALL__":
            tab_uids = [uid for _, uid, _ in self._visible_rows]
            self.ping_configs_requested.emit(tab_uids)
        else:
            self.ping_configs_requested.emit(None)

    def _probe_gemini_selected_or_tab(self) -> None:
        targets = self._effective_target_uids()
        if targets:
            self.probe_gemini_requested.emit(targets)
        elif self._current_group_key != "__ALL__":
            tab_uids = [uid for _, uid, _ in self._visible_rows]
            self.probe_gemini_requested.emit(tab_uids)
        else:
            self.probe_gemini_requested.emit(None)

    def _send_checked_or_tab_to_lab(self) -> None:
        targets = self._effective_target_uids()
        if targets:
            self.send_batch_to_lab_requested.emit(targets, "")
        else:
            tab_uids = [uid for _, uid, _ in self._visible_rows]
            grp = "" if self._current_group_key == "__ALL__" else self._current_group_key
            self.send_batch_to_lab_requested.emit(tab_uids, grp)

    def _delete_target_uids(self) -> None:
        targets = self._effective_target_uids()
        if targets:
            self.delete_configs_requested.emit(targets)

    def _copy_selected_uris(self) -> None:
        targets = set(self._effective_target_uids())
        uris = [
            str(p.get("raw_uri") or p.get("uri") or "")
            for _, uid, p in self._visible_rows
            if (uid in targets) and (p.get("raw_uri") or p.get("uri"))
        ]
        if uris:
            QGuiApplication.clipboard().setText("\n".join(uris))
            self.sub_lbl.setText(I18N.t("vault_feedback_copied"))

    def _open_context_menu(self, pos) -> None:
        row = self.table.rowAt(pos.y())
        clicked_uid = ""
        clicked_orig_idx = -1
        if 0 <= row < len(self._visible_rows):
            clicked_orig_idx, clicked_uid, _ = self._visible_rows[row]
            if not self.table.selectionModel().isRowSelected(row, self.table.rootIndex()):
                self.table.selectRow(row)

        targets = self._effective_target_uids()
        if (not targets) and clicked_uid:
            targets = [clicked_uid]

        menu = QMenu(self)
        menu.setLayoutDirection(I18N.layout_direction())

        act_active = menu.addAction(I18N.t("ctx_set_active"))
        act_ping = menu.addAction(I18N.t("ctx_real_ping"))
        act_gemini = menu.addAction(I18N.t("ctx_check_gemini"))
        act_hunt_sub = menu.addAction(I18N.t("hunt_sub_btn"))
        menu.addSeparator()
        act_lab_sel = menu.addAction(I18N.t("ctx_send_sel_lab"))
        act_lab_tab = menu.addAction(I18N.t("ctx_send_tab_lab"))
        menu.addSeparator()
        act_edit = menu.addAction(I18N.t("ctx_edit"))
        act_copy = menu.addAction(I18N.t("ctx_copy_uri"))
        act_export = menu.addAction(I18N.t("ctx_export_verified"))
        menu.addSeparator()
        act_del = menu.addAction(I18N.t("ctx_delete_sel"))

        has_single = clicked_orig_idx >= 0
        act_active.setEnabled(has_single)
        act_edit.setEnabled(has_single)
        act_del.setEnabled(bool(targets))

        chosen = menu.exec(self.table.viewport().mapToGlobal(pos))
        if chosen is None:
            return
        if chosen == act_active and has_single:
            self.select_active_requested.emit(clicked_uid or clicked_orig_idx)
        elif chosen == act_ping:
            self.ping_configs_requested.emit(targets if targets else None)
        elif chosen == act_gemini:
            self.probe_gemini_requested.emit(targets if targets else None)
        elif chosen == act_hunt_sub:
            self._on_hunt_sub_clicked()
        elif chosen == act_lab_sel:
            self.send_batch_to_lab_requested.emit(targets, "")
        elif chosen == act_lab_tab:
            tab_uids = [u for _, u, _ in self._visible_rows]
            grp = "" if self._current_group_key == "__ALL__" else self._current_group_key
            self.send_batch_to_lab_requested.emit(tab_uids, grp)
        elif chosen == act_edit and has_single:
            self.edit_config_requested.emit(clicked_uid or clicked_orig_idx)
        elif chosen == act_copy:
            self._copy_selected_uris()
        elif chosen == act_export:
            self.export_verified_requested.emit()
        elif chosen == act_del and targets:
            self.delete_configs_requested.emit(targets)

    def retranslate_ui(self) -> None:
        self.title_lbl.setText(I18N.t("vault_title"))
        self.sub_lbl.setText(I18N.t("vault_subtitle"))
        self.hunt_sub_btn.set_label_text(I18N.t("hunt_sub_btn"))
        self.manage_subs_btn.set_label_text(I18N.t("manage_subs_btn"))
        self.btn_import.set_label_text(I18N.t("import_clip_btn"))
        self.btn_import_file.set_label_text(I18N.t("import_file_btn"))
        self.btn_upd_this_sub.set_label_text(I18N.t("btn_update_this_sub"))
        self.btn_upd_all_subs.set_label_text(I18N.t("btn_update_all_subs"))
        self.btn_new.set_label_text(I18N.t("new_config_btn"))
        self.btn_ping.set_label_text(I18N.t("ping_btn"))
        self.btn_gemini.set_label_text(I18N.t("probe_gemini_btn"))
        self.btn_sort.setText(I18N.t("sort_ping_btn"))
        self.btn_dedup.setText(I18N.t("dedup_btn"))
        self.btn_rm_dead.setText(I18N.t("remove_dead_btn"))
        self.chk_select_all.setText(I18N.t("col_sel"))
        self.search_edit.setPlaceholderText(I18N.t("search_vault_ph"))
        self._apply_table_headers()
        self._rebuild_group_tabs()
        self._rebuild_table()
        for _fl in self.findChildren(JustifiedFlowLayout):
            _fl.invalidate()

    def set_palette_theme(self, palette: ThemePalette) -> None:
        self._palette = palette
        self.tabs_card.set_palette_theme(palette)
        self.toolbar_card.set_palette_theme(palette)
        for b in (
            self.hunt_sub_btn,
            self.manage_subs_btn,
            self.btn_import,
            self.btn_import_file,
            self.btn_upd_this_sub,
            self.btn_upd_all_subs,
            self.btn_new,
            self.btn_ping,
            self.btn_gemini,
            self.btn_send_lab,
        ):
            b.set_palette_theme(palette)
        self._rebuild_group_tabs()
        self._rebuild_table()


class LabPage(QWidget):
    open_pro_dns_scanner_requested = Signal()
    open_universal_ip_scanner_requested = Signal()
    start_lab_scan_requested = Signal(str, list, str, str, bool, bool, bool)
    start_clean_ip_requested = Signal(int)
    start_doh_scan_requested = Signal()
    add_doh_custom_requested = Signal(str)
    apply_doh_tunnel_requested = Signal(str)
    toggle_doh_veil_requested = Signal(bool, str)
    stop_scanner_requested = Signal()
    connect_winner_requested = Signal(str, str)
    apply_clean_ip_requested = Signal(str, bool)
    go_home_requested = Signal()

    CLOUDFLARE_PORTS = [443, 2053, 2083, 2087, 2096, 8443, 80, 8080]

    def __init__(self, parent=None):
        super().__init__(parent)
        self._palette: ThemePalette = DARK_PALETTE
        self._is_running = False
        self._batch_uids: list[str] = []
        self._profiles: list[dict] = []
        self._groups: list[str] = ["Manual"]
        self._vectors: list = []
        self._lab_rows: list[dict] = []
        self._radar_rows: list[dict] = []
        self._doh_rows: list[dict] = []

        root = QVBoxLayout(self)
        root.setContentsMargins(20, 12, 20, 14)
        root.setSpacing(10)

        hdr = QHBoxLayout()
        t_col = QVBoxLayout()
        t_col.setSpacing(2)
        self.title_lbl = QLabel(I18N.t("lab_title"))
        self.title_lbl.setObjectName("PageTitle")
        self.sub_lbl = QLabel(I18N.t("lab_subtitle"))
        self.sub_lbl.setObjectName("MutedLabel")
        t_col.addWidget(self.title_lbl)
        t_col.addWidget(self.sub_lbl)
        hdr.addLayout(t_col, 1)
        root.addLayout(hdr)

        self.mode_seg = SegmentedControl(
            [
                I18N.t("lab_mode_vectors"),
                I18N.t("lab_mode_clean_ip"),
                I18N.t("lab_mode_doh"),
            ]
        )
        self.mode_seg.current_changed.connect(self._on_mode_switched)
        root.addWidget(self.mode_seg)

        self.stack = QStackedWidget()
        root.addWidget(self.stack, 1)

        vec_page = QWidget()
        vec_vbox = QVBoxLayout(vec_page)
        vec_vbox.setContentsMargins(0, 4, 0, 0)
        vec_vbox.setSpacing(10)

        self.cfg_card = NeuCard(mode="raised", radius=18.0, depth=5.0, pad=6.0)
        cfg_vbox = QVBoxLayout(self.cfg_card)
        cfg_vbox.setContentsMargins(18, 15, 18, 15)
        cfg_vbox.setSpacing(10)

        r1 = QHBoxLayout()
        r1.setSpacing(10)
        self.scope_lbl = QLabel(I18N.t("lab_scope_lbl"))
        self.scope_lbl.setObjectName("SecondaryLabel")
        self.scope_combo = QComboBox()
        self.scope_combo.currentIndexChanged.connect(self._sync_scope_selectors)

        self.group_target_combo = QComboBox()
        self.single_target_combo = QComboBox()
        self.single_target_combo.setMinimumWidth(200)

        self.method_lbl = QLabel(I18N.t("lab_method_lbl"))
        self.method_lbl.setObjectName("SecondaryLabel")
        self.method_combo = QComboBox()
        self.method_combo.setMinimumWidth(220)

        r1.addWidget(self.scope_lbl)
        r1.addWidget(self.scope_combo)
        r1.addWidget(self.group_target_combo)
        r1.addWidget(self.single_target_combo, 1)
        r1.addSpacing(10)
        r1.addWidget(self.method_lbl)
        r1.addWidget(self.method_combo, 1)
        cfg_vbox.addLayout(r1)

        r2 = QHBoxLayout()
        r2.setSpacing(14)
        self.chk_gemini = QCheckBox(I18N.t("chk_lab_gemini"))
        self.chk_gemini.setChecked(True)

        self.chk_autoconnect = QCheckBox(I18N.t("chk_lab_autoconnect"))
        self.chk_autoconnect.setChecked(False)

        self.chk_clean_ip = QCheckBox(I18N.t("chk_lab_clean_ip"))
        self.chk_clean_ip.setChecked(False)

        self.sw_winners_only = AnimatedToggleSwitch(checked=True)
        self.sw_winners_only.toggled.connect(lambda _c: self._render_lab_table())
        self.lbl_winners_only = QLabel(I18N.t("sw_winners_only"))
        self.lbl_winners_only.setObjectName("SecondaryLabel")

        self.btn_run_lab = ActionPillButton("play", I18N.t("btn_start_lab"), variant="gold")
        self.btn_run_lab.clicked.connect(self._on_run_or_stop_lab)

        self.btn_go_home = ActionPillButton("check", I18N.t("btn_promote_home", n=0), variant="emerald")
        self.btn_go_home.clicked.connect(self.go_home_requested.emit)

        r2.addWidget(self.chk_gemini)
        r2.addWidget(self.chk_autoconnect)
        r2.addWidget(self.chk_clean_ip)
        r2.addSpacing(8)
        r2.addWidget(self.sw_winners_only)
        r2.addWidget(self.lbl_winners_only)
        r2.addStretch()
        r2.addWidget(self.btn_go_home)
        r2.addWidget(self.btn_run_lab)
        cfg_vbox.addLayout(r2)
        vec_vbox.addWidget(self.cfg_card)

        self.lab_table = QTableWidget(0, 8)
        self.lab_table.setObjectName("VaultTable")
        self.lab_table.setAlternatingRowColors(True)
        self.lab_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.lab_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.lab_table.verticalHeader().setVisible(False)
        lh = self.lab_table.horizontalHeader()
        lh.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        lh.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        lh.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        lh.setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        lh.setSectionResizeMode(4, QHeaderView.ResizeMode.ResizeToContents)
        lh.setSectionResizeMode(5, QHeaderView.ResizeMode.ResizeToContents)
        lh.setSectionResizeMode(6, QHeaderView.ResizeMode.ResizeToContents)
        lh.setSectionResizeMode(7, QHeaderView.ResizeMode.Fixed)
        self.lab_table.setColumnWidth(7, 136)
        vec_vbox.addWidget(self.lab_table, 1)

        radar_page = QWidget()
        rad_vbox = QVBoxLayout(radar_page)
        rad_vbox.setContentsMargins(0, 4, 0, 0)
        rad_vbox.setSpacing(10)

        self.rad_bar = NeuCard(mode="raised", radius=18.0, depth=5.0, pad=6.0)
        rad_row = QHBoxLayout(self.rad_bar)
        rad_row.setContentsMargins(18, 14, 18, 14)
        rad_row.setSpacing(10)

        self.radar_port_lbl = QLabel(I18N.t("radar_port_lbl"))
        self.radar_port_lbl.setObjectName("SecondaryLabel")
        self.radar_port_combo = QComboBox()
        for pt in self.CLOUDFLARE_PORTS:
            self.radar_port_combo.addItem(str(pt), pt)
        enforce_english_ltr(self.radar_port_combo, mono_size=10, bold=True)

        self.btn_run_radar = ActionPillButton("play", I18N.t("btn_start_radar"), variant="gold")
        self.btn_run_radar.clicked.connect(self._on_run_or_stop_radar)

        self.btn_apply_sel_ip = QPushButton(I18N.t("btn_apply_sel_cdn"))
        self.btn_apply_sel_ip.setObjectName("GhostBtn")
        self.btn_apply_sel_ip.clicked.connect(lambda: self._apply_selected_radar_ip(False))

        self.btn_apply_all_ip = QPushButton(I18N.t("btn_apply_all_cdn"))
        self.btn_apply_all_ip.setObjectName("EmeraldBtn")
        self.btn_apply_all_ip.clicked.connect(lambda: self._apply_selected_radar_ip(True))

        rad_row.addWidget(self.radar_port_lbl)
        rad_row.addWidget(self.radar_port_combo)
        rad_row.addWidget(self.btn_run_radar)
        rad_row.addStretch()
        rad_row.addWidget(self.btn_apply_sel_ip)
        rad_row.addWidget(self.btn_apply_all_ip)
        rad_vbox.addWidget(self.rad_bar)

        self.radar_table = QTableWidget(0, 6)
        self.radar_table.setObjectName("VaultTable")
        self.radar_table.setAlternatingRowColors(True)
        self.radar_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.radar_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.radar_table.verticalHeader().setVisible(False)
        rh = self.radar_table.horizontalHeader()
        rh.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        rh.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        rh.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        rh.setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        rh.setSectionResizeMode(4, QHeaderView.ResizeMode.ResizeToContents)
        rh.setSectionResizeMode(5, QHeaderView.ResizeMode.ResizeToContents)
        rad_vbox.addWidget(self.radar_table, 1)

        doh_page = QWidget()
        doh_vbox = QVBoxLayout(doh_page)
        doh_vbox.setContentsMargins(0, 4, 0, 0)
        doh_vbox.setSpacing(10)

        self.doh_bar = NeuCard(mode="raised", radius=18.0, depth=5.0, pad=6.0)
        doh_bar_vbox = QVBoxLayout(self.doh_bar)
        doh_bar_vbox.setContentsMargins(18, 14, 18, 14)
        doh_bar_vbox.setSpacing(10)

        doh_r1 = QHBoxLayout()
        doh_r1.setSpacing(8)
        self.doh_input_edit = QLineEdit()
        self.doh_input_edit.setPlaceholderText(I18N.t("doh_input_ph"))
        enforce_english_ltr(self.doh_input_edit, mono_size=10)

        self.btn_add_doh = ActionPillButton("plus", I18N.t("doh_add_btn"), variant="ghost")
        self.btn_add_doh.clicked.connect(self._on_add_doh_clicked)

        self.btn_run_doh = ActionPillButton("play", I18N.t("btn_start_doh"), variant="gold")
        self.btn_run_doh.clicked.connect(self._on_run_or_stop_doh)

        doh_r1.addWidget(self.doh_input_edit, 1)
        doh_r1.addWidget(self.btn_add_doh)
        doh_r1.addWidget(self.btn_run_doh)
        doh_bar_vbox.addLayout(doh_r1)

        doh_r2 = QHBoxLayout()
        doh_r2.setSpacing(12)
        self.lbl_doh_veil = QLabel(I18N.t("sw_doh_veil"))
        self.lbl_doh_veil.setObjectName("SecondaryLabel")
        self.sw_doh_veil = AnimatedToggleSwitch(checked=False)
        self.sw_doh_veil.toggled.connect(self._on_doh_veil_toggled)
        self.doh_veil_pill = QLabel("OFF")
        self.doh_veil_pill.setObjectName("MutedPill")
        enforce_english_ltr(self.doh_veil_pill, mono_size=9, bold=True)

        self.active_doh_lbl = QLabel("https://cloudflare-dns.com/dns-query")
        self.active_doh_lbl.setObjectName("MutedLabel")
        enforce_english_ltr(self.active_doh_lbl, mono_size=9)

        self.btn_apply_doh_tunnel = QPushButton(I18N.t("btn_apply_doh_tunnel"))
        self.btn_apply_doh_tunnel.setObjectName("EmeraldBtn")
        self.btn_apply_doh_tunnel.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_apply_doh_tunnel.clicked.connect(self._apply_selected_doh_to_tunnel)

        doh_r2.addWidget(self.lbl_doh_veil)
        doh_r2.addWidget(self.sw_doh_veil)
        doh_r2.addWidget(self.doh_veil_pill)
        doh_r2.addWidget(self.active_doh_lbl, 1)
        doh_r2.addWidget(self.btn_apply_doh_tunnel)
        doh_bar_vbox.addLayout(doh_r2)
        doh_vbox.addWidget(self.doh_bar)

        self.doh_table = QTableWidget(0, 6)
        self.doh_table.setObjectName("VaultTable")
        self.doh_table.setAlternatingRowColors(True)
        self.doh_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.doh_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.doh_table.verticalHeader().setVisible(False)
        dh = self.doh_table.horizontalHeader()
        dh.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        dh.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        dh.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        dh.setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        dh.setSectionResizeMode(4, QHeaderView.ResizeMode.ResizeToContents)
        dh.setSectionResizeMode(5, QHeaderView.ResizeMode.Fixed)
        self.doh_table.setColumnWidth(5, 136)
        doh_vbox.addWidget(self.doh_table, 1)

        self.stack.addWidget(vec_page)
        self.stack.addWidget(radar_page)
        self.stack.addWidget(doh_page)

        self._populate_scope_combo()
        self.set_vectors([])
        self._apply_table_headers()
        self._sync_scope_selectors()
        _auto_justify_button_bars(self)
        _attach_v180_dns_scanner_and_config_buttons(lab_page=self)

    def set_doh_repositories(self, repos: list) -> None:
        if self._doh_rows:
            return
        self._doh_rows = [
            {
                "scan_type": "doh",
                "rank": f"#{i + 1}",
                "name": str(r.get("name") or "DoH"),
                "url": str(r.get("url") or ""),
                "category": str(r.get("category") or ""),
                "ping_ms": -1,
                "unblocks": str(r.get("category") or "---"),
                "status": "READY",
                "verified": True,
            }
            for i, r in enumerate(repos or [])
            if isinstance(r, dict) and r.get("url")
        ]
        self._render_doh_table()

    def sync_doh_veil_state(self, active: bool, doh_url: str = "") -> None:
        set_switch_blocked(self.sw_doh_veil, bool(active))
        self.doh_veil_pill.setText("ON" if active else "OFF")
        obj = "EmeraldPill" if active else "MutedPill"
        if self.doh_veil_pill.objectName() != obj:
            self.doh_veil_pill.setObjectName(obj)
            self.doh_veil_pill.style().unpolish(self.doh_veil_pill)
            self.doh_veil_pill.style().polish(self.doh_veil_pill)
        if doh_url:
            self.active_doh_lbl.setText(str(doh_url))

    def _selected_doh_url(self) -> str:
        sel = self.doh_table.currentRow()
        if sel < 0 and self.doh_table.rowCount() > 0:
            sel = 0
        if sel >= 0:
            it = self.doh_table.item(sel, 2)
            if it is not None and it.text().strip().startswith("https://"):
                return it.text().strip()
        txt = self.doh_input_edit.text().strip()
        if txt.startswith("https://"):
            return txt
        return self.active_doh_lbl.text().strip() or "https://cloudflare-dns.com/dns-query"

    def _on_add_doh_clicked(self) -> None:
        txt = self.doh_input_edit.text().strip()
        if not txt:
            txt = QGuiApplication.clipboard().text().strip()
        if txt:
            self.add_doh_custom_requested.emit(txt)
            self.doh_input_edit.clear()

    def _on_run_or_stop_doh(self) -> None:
        if self._is_running:
            self.stop_scanner_requested.emit()
            return
        self._doh_rows.clear()
        self._render_doh_table()
        self.start_doh_scan_requested.emit()

    def _on_doh_veil_toggled(self, checked: bool) -> None:
        url = self._selected_doh_url()
        self.toggle_doh_veil_requested.emit(bool(checked), url)

    def _apply_selected_doh_to_tunnel(self) -> None:
        url = self._selected_doh_url()
        if url:
            self.active_doh_lbl.setText(url)
            self.apply_doh_tunnel_requested.emit(url)

    def _activate_doh_row(self, doh_url: str) -> None:
        if not doh_url:
            return
        self.active_doh_lbl.setText(doh_url)
        self.apply_doh_tunnel_requested.emit(doh_url)
        self.toggle_doh_veil_requested.emit(True, doh_url)

    def _populate_scope_combo(self) -> None:
        prev_scope = self.scope_combo.currentData() or "single"
        with QSignalBlocker(self.scope_combo):
            self.scope_combo.clear()
            self.scope_combo.addItem(I18N.t("scope_batch", n=len(self._batch_uids)), "selected")
            self.scope_combo.addItem(I18N.t("scope_sub"), "group")
            self.scope_combo.addItem(I18N.t("scope_single"), "single")
            i_s = self.scope_combo.findData(prev_scope)
            if i_s >= 0:
                self.scope_combo.setCurrentIndex(i_s)

    def set_vectors(self, vectors: list) -> None:
        self._vectors = list(vectors or [])
        prev_val = str(self.method_combo.currentData() or "ALL")
        with QSignalBlocker(self.method_combo):
            self.method_combo.clear()
            self.method_combo.addItem(I18N.t("method_all"), "ALL")
            for vid, vlabel in normalize_vector_entries(self._vectors):
                self.method_combo.addItem(vlabel, vid)
            idx = self.method_combo.findData(prev_val)
            self.method_combo.setCurrentIndex(idx if idx >= 0 else 0)

    def _apply_table_headers(self) -> None:
        self.lab_table.setHorizontalHeaderLabels(
            [
                I18N.t("lab_col_rank"),
                I18N.t("lab_col_profile"),
                I18N.t("lab_col_vector"),
                I18N.t("lab_col_ping"),
                I18N.t("lab_col_upload_speed"),
                I18N.t("lab_col_gemini"),
                I18N.t("lab_col_status"),
                I18N.t("lab_col_action"),
            ]
        )
        self.radar_table.setHorizontalHeaderLabels(
            [
                I18N.t("lab_col_rank"),
                I18N.t("radar_col_ip"),
                I18N.t("radar_col_tcp"),
                I18N.t("radar_col_tls"),
                I18N.t("radar_col_score"),
                I18N.t("lab_col_status"),
            ]
        )
        self.doh_table.setHorizontalHeaderLabels(
            [
                I18N.t("lab_col_rank"),
                I18N.t("doh_col_name"),
                I18N.t("doh_col_url"),
                I18N.t("doh_col_ping"),
                I18N.t("doh_col_unblocks"),
                I18N.t("doh_col_action"),
            ]
        )

    def _on_mode_switched(self, idx: int) -> None:
        ip_w = getattr(self, 'embedded_ip_scanner', None)
        dns_w = getattr(self, 'embedded_dns_scanner', None)
        leg = getattr(self, '_v180_legacy_lab_widgets', [])
        if idx == 1 and ip_w is not None:
            for w in leg: w.setVisible(False)
            if dns_w is not None: dns_w.setVisible(False)
            ip_w.setVisible(True)
            return
        if idx == 2 and dns_w is not None:
            for w in leg: w.setVisible(False)
            if ip_w is not None: ip_w.setVisible(False)
            dns_w.setVisible(True)
            return
        if ip_w is not None: ip_w.setVisible(False)
        if dns_w is not None: dns_w.setVisible(False)
        for w in leg: w.setVisible(True)
        self._on_mode_switched_legacy(idx)

    def _on_mode_switched_legacy(self, idx: int) -> None:
        self.stack.setCurrentIndex(idx)
        _ra = getattr(self, '_v170_radar_anchor_btn', None)
        if _ra is not None and hasattr(self, 'btn_open_universal_ip_scanner') and _ra.parentWidget() is self:
            self.btn_open_universal_ip_scanner.setVisible(not _ra.isHidden())

    def _sync_scope_selectors(self, *_args) -> None:
        scope = str(self.scope_combo.currentData() or "single")
        self.group_target_combo.setVisible(scope == "group")
        self.single_target_combo.setVisible(scope == "single")

    def set_profiles_and_groups(self, profiles: list[dict], groups: list[str], selected_index: int = -1) -> None:
        self._profiles = list(profiles or [])
        self._groups = list(groups or ["Manual"])

        self.group_target_combo.clear()
        for g in self._groups:
            self.group_target_combo.addItem(g, g)

        self.single_target_combo.clear()
        for idx, p in enumerate(self._profiles):
            uid = extract_profile_uid(p, idx)
            name = GeoFlagResolver.clean_display_name(str(p.get("name") or f"Node #{idx + 1}"))
            cc = GeoFlagResolver.resolve_code(p)
            self.single_target_combo.addItem(
                make_flag_qicon(cc, 22, 15),
                f"{name} ({str(p.get('protocol') or 'VLESS').upper()})",
                uid,
            )
        if 0 <= selected_index < len(self._profiles):
            self.single_target_combo.setCurrentIndex(selected_index)

    def receive_vault_batch(self, uid_list: list[str], group_tag: str = "") -> None:
        self.mode_seg.set_current_index(0, emit_signal=True)
        if group_tag and (not uid_list or len(uid_list) > 1):
            self._batch_uids = list(uid_list)
            self._populate_scope_combo()
            idx_g = self.group_target_combo.findData(group_tag)
            if idx_g >= 0:
                self.group_target_combo.setCurrentIndex(idx_g)
            idx_sc = self.scope_combo.findData("group")
            if idx_sc >= 0:
                self.scope_combo.setCurrentIndex(idx_sc)
        else:
            self._batch_uids = list(uid_list)
            self._populate_scope_combo()
            idx_sc = self.scope_combo.findData("selected")
            if idx_sc >= 0:
                self.scope_combo.setCurrentIndex(idx_sc)
        self._sync_scope_selectors()

    def _on_run_or_stop_lab(self) -> None:
        if self._is_running:
            self.stop_scanner_requested.emit()
            return
        self._lab_rows.clear()
        self._render_lab_table()

        scope = str(self.scope_combo.currentData() or "single")
        selected_vector_id = str(self.method_combo.currentData() or "ALL")
        chk_gem = bool(self.chk_gemini.isChecked())
        auto_conn = bool(self.chk_autoconnect.isChecked())

        if scope == "selected":
            uids = list(self._batch_uids)
            grp = ""
        elif scope == "group":
            uids = []
            grp = str(self.group_target_combo.currentData() or "Manual")
        else:
            cur_uid = str(self.single_target_combo.currentData() or "")
            uids = [cur_uid] if cur_uid else []
            grp = ""

        use_clean_ip = bool(self.chk_clean_ip.isChecked())
        self.start_lab_scan_requested.emit(scope, uids, grp, selected_vector_id, chk_gem, auto_conn, use_clean_ip)

    def _on_run_or_stop_radar(self) -> None:
        if self._is_running:
            self.stop_scanner_requested.emit()
            return
        self._radar_rows.clear()
        self._render_radar_table()
        port = int(self.radar_port_combo.currentData() or 443)
        self.start_clean_ip_requested.emit(port)

    def update_scan_state(self, is_running: bool, _mode: str = "") -> None:
        self._is_running = bool(is_running)
        if self._is_running:
            self.btn_run_lab.set_label_text(I18N.t("btn_stop_lab"))
            self.btn_run_radar.set_label_text(I18N.t("btn_stop_lab"))
            self.btn_run_doh.set_label_text(I18N.t("btn_stop_lab"))
        else:
            self.btn_run_lab.set_label_text(I18N.t("btn_start_lab"))
            self.btn_run_radar.set_label_text(I18N.t("btn_start_radar"))
            self.btn_run_doh.set_label_text(I18N.t("btn_start_doh"))

    def append_scan_row(self, row: dict) -> None:
        st_type = str(row.get("scan_type") or "").lower()
        if st_type == "doh":
            url_key = str(row.get("url") or "")
            replaced = False
            for idx, existing in enumerate(self._doh_rows):
                if str(existing.get("url") or "") == url_key and url_key:
                    self._doh_rows[idx] = dict(row)
                    replaced = True
                    break
            if not replaced:
                self._doh_rows.append(dict(row))
            self._render_doh_table()
        elif st_type in ("clean_ip", "clean_ip_radar", "radar"):
            key = str(row.get("item_id") or row.get("ip") or row.get("endpoint") or "")
            replaced = False
            for idx, existing in enumerate(self._radar_rows):
                if str(existing.get("item_id") or existing.get("ip") or "") == key and key:
                    self._radar_rows[idx] = dict(row)
                    replaced = True
                    break
            if not replaced:
                self._radar_rows.append(dict(row))
            self._render_radar_table()
        else:
            key = f"{row.get('target_uid', '')}:{row.get('vector_id', row.get('item_id', ''))}"
            replaced = False
            for idx, existing in enumerate(self._lab_rows):
                ek = f"{existing.get('target_uid', '')}:{existing.get('vector_id', existing.get('item_id', ''))}"
                if ek == key and key != ":":
                    self._lab_rows[idx] = dict(row)
                    replaced = True
                    break
            if not replaced:
                self._lab_rows.append(dict(row))
            self._render_lab_table()

    def apply_ranked_rows(self, rows: list[dict]) -> None:
        if not rows:
            return
        first_t = str(rows[0].get("scan_type") or "").lower()
        if first_t == "doh":
            self._doh_rows = [dict(r) for r in rows]
            self._render_doh_table()
        elif first_t in ("clean_ip", "clean_ip_radar", "radar"):
            self._radar_rows = [dict(r) for r in rows]
            self._render_radar_table()
        else:
            self._lab_rows = [dict(r) for r in rows]
            self._render_lab_table()

    @staticmethod
    def _is_verified_row(row: dict) -> bool:
        if get_bool(row, "verified", False) or get_bool(row, "passed", False):
            return True
        st = str(row.get("status") or "").upper()
        return st in ("VERIFIED", "TRUE", "PASSED", "OK", "CLEAN")

    def _render_lab_table(self) -> None:
        self.lab_table.setUpdatesEnabled(False)
        try:
            winners_only = self.sw_winners_only.isChecked()
            verified_count = sum(1 for r in self._lab_rows if self._is_verified_row(r))
            self.btn_go_home.set_label_text(I18N.t("btn_promote_home", n=verified_count))

            shown = [r for r in self._lab_rows if (not winners_only) or self._is_verified_row(r)]
            self.lab_table.setRowCount(len(shown))
            mono = make_mono_font(10, bold=True)

            for r_idx, row in enumerate(shown):
                self.lab_table.setRowHeight(r_idx, 42)
                is_ok = self._is_verified_row(row)

                rank_str = str(row.get("rank") or f"#{r_idx + 1}")
                if not rank_str.startswith("#"):
                    rank_str = f"#{rank_str}"
                rk_item = QTableWidgetItem(rank_str)
                rk_item.setFont(mono)
                rk_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                rk_item.setForeground(
                    QColor(self._palette.accent_primary if self._palette.is_dark else "#B45309")
                    if r_idx == 0
                    else QColor(self._palette.text_secondary)
                )
                self.lab_table.setItem(r_idx, 0, rk_item)

                title = GeoFlagResolver.clean_display_name(
                    str(row.get("title") or row.get("profile_name") or row.get("item_id") or "Config")
                )
                cc = GeoFlagResolver.resolve_code(row)
                prof_item = QTableWidgetItem(make_flag_qicon(cc, 22, 15), title)
                prof_item.setFont(make_ui_font(10, QFont.Weight.Bold))
                self.lab_table.setItem(r_idx, 1, prof_item)

                vec = str(row.get("vector_id") or row.get("bound_vector") or row.get("category") or "AUTO")
                vec_item = QTableWidgetItem(vec)
                vec_item.setFont(mono)
                vec_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                vec_item.setForeground(QColor(self._palette.cyan))
                self.lab_table.setItem(r_idx, 2, vec_item)

                ping = get_int(row, "tunnel_ms", get_int(row, "ping_ms", 0))
                p_item = QTableWidgetItem(f"{ping} ms" if ping > 0 else "---")
                p_item.setFont(mono)
                p_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                p_item.setForeground(
                    QColor(self._palette.emerald) if ping > 0 else QColor(self._palette.text_muted)
                )
                self.lab_table.setItem(r_idx, 3, p_item)

                up_kbps = float(row.get("upload_kbps") or 0.0)
                up_ok = get_bool(row, "upload_ok", False) or (up_kbps > 0.0)
                if up_kbps >= 1024.0:
                    up_txt = f"{up_kbps / 1024.0:.2f} MB/s"
                    up_col = QColor(self._palette.emerald)
                elif up_kbps >= 120.0:
                    up_txt = f"{up_kbps:.0f} KB/s"
                    up_col = QColor(self._palette.emerald)
                elif up_kbps > 0.0:
                    up_txt = f"{up_kbps:.0f} KB/s"
                    up_col = QColor(self._palette.accent_primary if self._palette.is_dark else "#B45309")
                elif is_ok and up_ok:
                    up_txt = "OK"
                    up_col = QColor(self._palette.emerald)
                else:
                    up_txt = "STALLED" if (ping > 0 and not is_ok) else "---"
                    up_col = QColor(self._palette.danger) if (ping > 0 and not is_ok) else QColor(self._palette.text_muted)

                up_item = QTableWidgetItem(up_txt)
                up_item.setFont(mono)
                up_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                up_item.setForeground(up_col)
                self.lab_table.setItem(r_idx, 4, up_item)

                gem = is_gemini_verified(row)
                gem_raw = str(row.get("gemini_status") or "").strip().upper()
                gem_txt = "OK" if gem else ("BLOCKED" if gem_raw in ("BLOCKED", "FAIL") else "---")
                gem_item = QTableWidgetItem(gem_txt)
                gem_item.setFont(make_mono_font(9, bold=gem))
                gem_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                gem_item.setForeground(
                    QColor(self._palette.emerald)
                    if gem
                    else (QColor(self._palette.danger) if gem_txt == "BLOCKED" else QColor(self._palette.text_muted))
                )
                self.lab_table.setItem(r_idx, 5, gem_item)

                verdict = "VERIFIED" if is_ok else str(row.get("status") or "FAILED").upper()
                v_item = QTableWidgetItem(verdict)
                v_item.setFont(mono)
                v_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                v_item.setForeground(QColor(self._palette.emerald) if is_ok else QColor(self._palette.danger))
                self.lab_table.setItem(r_idx, 6, v_item)

                target_uid = str(row.get("target_uid") or row.get("uid") or "")
                btn_conn = QPushButton(I18N.t("btn_connect_now"))
                btn_conn.setObjectName("EmeraldBtn" if is_ok else "GhostBtn")
                btn_conn.setEnabled(is_ok)
                btn_conn.setCursor(Qt.CursorShape.PointingHandCursor)
                btn_conn.clicked.connect(
                    lambda _c=False, v=vec, u=target_uid: self.connect_winner_requested.emit(v, u)
                )
                cell_w = QWidget()
                cl = QHBoxLayout(cell_w)
                cl.setContentsMargins(6, 3, 6, 3)
                cl.addWidget(btn_conn)
                self.lab_table.setCellWidget(r_idx, 7, cell_w)
        finally:
            self.lab_table.setUpdatesEnabled(True)

    def _render_radar_table(self) -> None:
        self.radar_table.setUpdatesEnabled(False)
        try:
            self.radar_table.setRowCount(len(self._radar_rows))
            mono = make_mono_font(10, bold=True)
            for idx, row in enumerate(self._radar_rows):
                self.radar_table.setRowHeight(idx, 38)
                ip_txt = str(row.get("ip") or row.get("item_id") or row.get("endpoint") or "").split(":")[0]
                tcp = get_int(row, "tcp_ms", 0)
                tls = get_int(row, "tunnel_ms", get_int(row, "tls_ms", 0))
                score = float(row.get("score") or 0.0)
                st = str(row.get("status") or "CLEAN").upper()

                vals = [
                    f"#{idx + 1}",
                    ip_txt,
                    f"{tcp} ms" if tcp > 0 else "---",
                    f"{tls} ms" if tls > 0 else "---",
                    f"{score:.1f}",
                    st,
                ]
                for c_i, txt in enumerate(vals):
                    it = QTableWidgetItem(txt)
                    it.setFont(mono)
                    it.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                    if c_i == 1:
                        it.setData(Qt.ItemDataRole.UserRole, ip_txt)
                        it.setForeground(
                            QColor(self._palette.accent_primary if self._palette.is_dark else "#B45309")
                        )
                    elif c_i == 5:
                        it.setForeground(QColor(self._palette.emerald))
                    self.radar_table.setItem(idx, c_i, it)
        finally:
            self.radar_table.setUpdatesEnabled(True)

    def _render_doh_table(self) -> None:
        self.doh_table.setUpdatesEnabled(False)
        try:
            self.doh_table.setRowCount(len(self._doh_rows))
            mono = make_mono_font(10, bold=True)
            mono_reg = make_mono_font(9, bold=False)

            for idx, row in enumerate(self._doh_rows):
                self.doh_table.setRowHeight(idx, 42)
                is_ok = get_bool(row, "verified", False)
                st = str(row.get("status") or "READY").upper()
                url_str = str(row.get("url") or "")
                name_str = strip_emojis(str(row.get("name") or f"DoH #{idx + 1}"))
                ping = get_int(row, "ping_ms", -1)
                unblocks = str(row.get("unblocks") or row.get("detail") or "---")

                rk_it = QTableWidgetItem(str(row.get("rank") or f"#{idx + 1}"))
                rk_it.setFont(mono)
                rk_it.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                self.doh_table.setItem(idx, 0, rk_it)

                nm_it = QTableWidgetItem(name_str)
                nm_it.setFont(make_ui_font(10, QFont.Weight.Bold))
                self.doh_table.setItem(idx, 1, nm_it)

                url_it = QTableWidgetItem(url_str)
                url_it.setFont(mono_reg)
                url_it.setForeground(QColor(self._palette.cyan))
                self.doh_table.setItem(idx, 2, url_it)

                p_it = QTableWidgetItem(f"{ping} ms" if ping > 0 else "---")
                p_it.setFont(mono)
                p_it.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                p_it.setForeground(
                    QColor(self._palette.emerald) if ping > 0 else QColor(self._palette.text_muted)
                )
                self.doh_table.setItem(idx, 3, p_it)

                ub_it = QTableWidgetItem(unblocks)
                ub_it.setFont(mono_reg)
                ub_it.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                ub_it.setForeground(
                    QColor(self._palette.emerald) if (is_ok and st == "VERIFIED") else QColor(self._palette.text_secondary)
                )
                self.doh_table.setItem(idx, 4, ub_it)

                btn_use = QPushButton(I18N.t("btn_use_doh"))
                btn_use.setObjectName("EmeraldBtn" if is_ok else "GhostBtn")
                btn_use.setCursor(Qt.CursorShape.PointingHandCursor)
                btn_use.clicked.connect(lambda _c=False, u=url_str: self._activate_doh_row(u))
                cell_w = QWidget()
                cl = QHBoxLayout(cell_w)
                cl.setContentsMargins(6, 3, 6, 3)
                cl.addWidget(btn_use)
                self.doh_table.setCellWidget(idx, 5, cell_w)
        finally:
            self.doh_table.setUpdatesEnabled(True)

    def _apply_selected_radar_ip(self, apply_all_cdn: bool) -> None:
        sel = self.radar_table.currentRow()
        if sel < 0 and self.radar_table.rowCount() > 0:
            sel = 0
        if sel >= 0:
            it = self.radar_table.item(sel, 1)
            if it is not None:
                ip_addr = str(it.data(Qt.ItemDataRole.UserRole) or it.text()).strip()
                if ip_addr:
                    self.apply_clean_ip_requested.emit(ip_addr, apply_all_cdn)

    def retranslate_ui(self) -> None:
        self.title_lbl.setText(I18N.t("lab_title"))
        self.sub_lbl.setText(I18N.t("lab_subtitle"))
        self.mode_seg.update_labels(
            [
                I18N.t("lab_mode_vectors"),
                I18N.t("lab_mode_clean_ip"),
                I18N.t("lab_mode_doh"),
            ]
        )
        self.scope_lbl.setText(I18N.t("lab_scope_lbl"))
        self.method_lbl.setText(I18N.t("lab_method_lbl"))
        self._populate_scope_combo()
        self.set_vectors(self._vectors)
        self.chk_gemini.setText(I18N.t("chk_lab_gemini"))
        self.chk_autoconnect.setText(I18N.t("chk_lab_autoconnect"))
        self.chk_clean_ip.setText(I18N.t("chk_lab_clean_ip"))
        self.lbl_winners_only.setText(I18N.t("sw_winners_only"))
        self.radar_port_lbl.setText(I18N.t("radar_port_lbl"))
        self.btn_apply_sel_ip.setText(I18N.t("btn_apply_sel_cdn"))
        self.btn_apply_all_ip.setText(I18N.t("btn_apply_all_cdn"))
        self.doh_input_edit.setPlaceholderText(I18N.t("doh_input_ph"))
        self.btn_add_doh.set_label_text(I18N.t("doh_add_btn"))
        self.lbl_doh_veil.setText(I18N.t("sw_doh_veil"))
        self.btn_apply_doh_tunnel.setText(I18N.t("btn_apply_doh_tunnel"))
        self.update_scan_state(self._is_running)
        self._apply_table_headers()
        self._render_lab_table()
        self._render_doh_table()
        for _fl in self.findChildren(JustifiedFlowLayout):
            _fl.invalidate()

    def set_palette_theme(self, palette: ThemePalette) -> None:
        self._palette = palette
        self.mode_seg.set_palette_theme(palette)
        self.cfg_card.set_palette_theme(palette)
        self.rad_bar.set_palette_theme(palette)
        self.doh_bar.set_palette_theme(palette)
        self.sw_winners_only.set_palette_theme(palette)
        self.sw_doh_veil.set_palette_theme(palette)
        for b in (self.btn_run_lab, self.btn_go_home, self.btn_run_radar, self.btn_add_doh, self.btn_run_doh):
            b.set_palette_theme(palette)
        self._render_lab_table()
        self._render_radar_table()
        self._render_doh_table()

    def receive_config_for_tab(self, tab_idx: int, info: dict) -> None:
        t = int(tab_idx or 0)
        for sc in self.findChildren(SegmentedControl):
            if hasattr(sc, 'set_current_index'):
                sc.set_current_index(t)
                break
        self._on_mode_switched(t)
        if t == 1 and hasattr(self, 'embedded_ip_scanner'):
            self.embedded_ip_scanner.prepare_for_config(info)
        elif t == 2 and hasattr(self, 'embedded_dns_scanner'):
            self.embedded_dns_scanner.prepare_for_config(info)

    def sync_theme_and_language(self, is_light: bool, is_glass: bool, is_fa: bool) -> None:
        self._ui_is_light = bool(is_light)
        self._ui_is_glass = bool(is_glass)
        self._ui_is_fa = bool(is_fa)
        from PySide6.QtCore import Qt
        self.setLayoutDirection(Qt.LayoutDirection.RightToLeft if is_fa else Qt.LayoutDirection.LeftToRight)
        for sc in self.findChildren(SegmentedControl):
            if sc.parentWidget() is self and hasattr(sc, 'update_labels'):
                try:
                    sc.update_labels(
                        [_bidi('آزمایشگاه متد و کانفیگ'), _bidi('اسکنر پیشرفته IP'), _bidi('اسکنر جامع DNS / DoH / DoT')]
                        if is_fa else ['Method & Config Lab', 'Pro IP Scanner', 'Pro DNS / DoH / DoT']
                    )
                except Exception:
                    pass
                break
        if hasattr(self, 'embedded_ip_scanner') and hasattr(self.embedded_ip_scanner, 'sync_theme_and_language'):
            self.embedded_ip_scanner.sync_theme_and_language(is_light, is_glass, is_fa)
        if hasattr(self, 'embedded_dns_scanner') and hasattr(self.embedded_dns_scanner, 'sync_theme_and_language'):
            self.embedded_dns_scanner.sync_theme_and_language(is_light, is_glass, is_fa)

    def enable_method_lab_auto_persist(self, prefs_file_path: str) -> None:
        """Automatically saves & restores all Method Lab (Tab 0) controls (combos, toggles, checkboxes, inputs)."""
        import json
        from PySide6.QtCore import QTimer
        from PySide6.QtWidgets import QCheckBox, QComboBox, QLineEdit, QSpinBox, QWidget

        leg_roots = list(getattr(self, "_v180_legacy_lab_widgets", []) or [])
        if not leg_roots:
            return

        # Build deterministic map of controls in Tab 0 (Method Lab)
        controls = {}
        seen_ids = set()
        for attr_name, obj in vars(self).items():
            if isinstance(obj, QWidget) and any(r is obj or r.isAncestorOf(obj) for r in leg_roots):
                if isinstance(obj, (QComboBox, QCheckBox, QLineEdit, QSpinBox)) or hasattr(obj, "isChecked"):
                    controls[attr_name] = obj
                    seen_ids.add(id(obj))
        # Also pick up unnamed switches/checkboxes/combos inside leg_roots by stable order
        anon_idx = 0
        for r in leg_roots:
            for w in r.findChildren(QWidget):
                if id(w) in seen_ids:
                    continue
                if isinstance(w, (QComboBox, QCheckBox, QLineEdit, QSpinBox)) or (
                    hasattr(w, "isChecked") and hasattr(w, "setChecked") and hasattr(w, "toggled")
                ):
                    seen_ids.add(id(w))
                    controls[f"_anon_{type(w).__name__}_{anon_idx}"] = w
                    anon_idx += 1

        # Load saved values synchronously
        self._ml_loading = True
        if os.path.isfile(prefs_file_path):
            try:
                with open(prefs_file_path, "r", encoding="utf-8-sig") as fh:
                    saved = json.load(fh)
                if isinstance(saved, dict):
                    for k, w in controls.items():
                        if k not in saved:
                            continue
                        val = saved[k]
                        try:
                            if isinstance(w, QComboBox):
                                if isinstance(val, dict):
                                    idx = w.findData(val.get("data")) if val.get("data") is not None else -1
                                    if idx < 0 and val.get("text"):
                                        idx = w.findText(str(val.get("text")))
                                    if idx < 0 and isinstance(val.get("index"), int) and 0 <= val["index"] < w.count():
                                        idx = val["index"]
                                    if idx >= 0:
                                        w.setCurrentIndex(idx)
                            elif isinstance(w, QSpinBox) and isinstance(val, int):
                                w.setValue(val)
                            elif isinstance(w, QLineEdit) and isinstance(val, str):
                                w.setText(val)
                            elif hasattr(w, "setChecked") and isinstance(val, bool):
                                w.setChecked(val)
                        except Exception:
                            pass
            except Exception:
                pass
        self._ml_loading = False

        if getattr(self, "_ml_auto_persist_wired", False):
            return
        self._ml_auto_persist_wired = True

        t = QTimer(self)
        t.setSingleShot(True)
        t.setInterval(260)

        def _flush():
            if getattr(self, "_ml_loading", False):
                return
            out = {}
            for k, w in controls.items():
                try:
                    if isinstance(w, QComboBox):
                        out[k] = {"index": w.currentIndex(), "text": w.currentText(), "data": w.currentData() if isinstance(w.currentData(), (str, int, float, bool, type(None))) else None}
                    elif isinstance(w, QSpinBox):
                        out[k] = int(w.value())
                    elif isinstance(w, QLineEdit):
                        out[k] = w.text()
                    elif hasattr(w, "isChecked"):
                        out[k] = bool(w.isChecked())
                except Exception:
                    pass
            try:
                os.makedirs(os.path.dirname(prefs_file_path), exist_ok=True)
                tmp = prefs_file_path + ".tmp"
                with open(tmp, "w", encoding="utf-8") as fh:
                    json.dump(out, fh, indent=2, ensure_ascii=False)
                os.replace(tmp, prefs_file_path)
            except Exception:
                pass

        t.timeout.connect(_flush)

        def _sched(*_a):
            if not getattr(self, "_ml_loading", False):
                t.start()

        for w in controls.values():
            try:
                if isinstance(w, QComboBox):
                    w.currentIndexChanged.connect(_sched)
                elif isinstance(w, QSpinBox):
                    w.valueChanged.connect(_sched)
                elif isinstance(w, QLineEdit):
                    w.textChanged.connect(_sched)
                elif hasattr(w, "toggled"):
                    w.toggled.connect(_sched)
            except Exception:
                pass



class RoutingSettingsPage(QWidget):
    ui_theme_changed = Signal(str, bool)
    mtu_finder_requested = Signal()
    mtu_finder_finished = Signal(dict)
    finalmask_apply_requested = Signal(bool, str)
    perapp_v2rayng_import_requested = Signal()
    perapp_v2rayng_export_requested = Signal()
    carrier_memory_clear_requested = Signal()
    backup_export_file_requested = Signal()
    backup_copy_clip_requested = Signal()
    backup_import_file_requested = Signal()
    backup_paste_clip_requested = Signal()
    pro_hot_reload_requested = Signal(dict)
    dns_benchmark_requested = Signal()
    dns_benchmark_finished = Signal(str, str)
    dns_flush_requested = Signal()
    pro_settings_saved = Signal(dict)
    hw_trim_ram_requested = Signal()
    hw_refresh_stats_requested = Signal()
    settings_changed = Signal(dict)
    setting_key_changed = Signal(str, object)
    discover_apps_requested = Signal()
    launch_app_requested = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._palette: ThemePalette = DARK_PALETTE
        self._updating = False
        self._syncing_app_table = False
        self._domains_as_list = False
        self._discovered_apps: list[dict] = []
        self._switches: list[AnimatedToggleSwitch] = []
        self._neu_cards: list[NeuCard] = []
        self._switch_labels: list[tuple[QLabel, str, QLabel | None, str | None]] = []

        self._domain_debounce = QTimer(self)
        self._domain_debounce.setSingleShot(True)
        self._domain_debounce.setInterval(450)
        self._domain_debounce.timeout.connect(self._emit_all)

        root = QVBoxLayout(self)
        root.setContentsMargins(20, 12, 20, 14)
        root.setSpacing(10)

        t_col = QVBoxLayout()
        t_col.setSpacing(2)
        self.title_lbl = QLabel(I18N.t("settings_title"))
        self.title_lbl.setObjectName("PageTitle")
        self.sub_lbl = QLabel(I18N.t("settings_subtitle"))
        self.sub_lbl.setObjectName("MutedLabel")
        t_col.addWidget(self.title_lbl)
        t_col.addWidget(self.sub_lbl)
        root.addLayout(t_col)

        self.sub_tabs = SegmentedControl(
            [
                I18N.t("stab_routing"),
                I18N.t("stab_per_app"),
                I18N.t("stab_behavior"),
                I18N.t("stab_core"),
            ]
        )
        self.sub_tabs.current_changed.connect(lambda idx: self.stack.setCurrentIndex(idx))
        root.addWidget(self.sub_tabs)

        self.stack = QStackedWidget()
        root.addWidget(self.stack, 1)

        self.stack.addWidget(self._build_routing_tab())
        self.stack.addWidget(self._build_per_app_tab())
        self.stack.addWidget(self._build_behavior_tab())
        self.stack.addWidget(self._build_core_tab())
        _auto_justify_button_bars(self)
        _attach_pro_network_settings_hub(self)

    def _build_routing_tab(self) -> QWidget:
        host = QWidget()
        vbox = QVBoxLayout(host)
        vbox.setContentsMargins(0, 4, 6, 8)
        vbox.setSpacing(12)

        card = NeuCard(mode="raised", radius=18.0, depth=5.2, pad=6.5)
        self._neu_cards.append(card)
        cv = QVBoxLayout(card)
        cv.setContentsMargins(20, 18, 20, 18)
        cv.setSpacing(12)

        rm_row = QHBoxLayout()
        self.lbl_rmode = QLabel(I18N.t("routing_mode_lbl"))
        self.lbl_rmode.setObjectName("SecondaryLabel")
        self.routing_mode_combo = QComboBox()
        self.routing_mode_combo.currentIndexChanged.connect(self._emit_all)
        rm_row.addWidget(self.lbl_rmode)
        rm_row.addWidget(self.routing_mode_combo, 1)
        cv.addLayout(rm_row)

        self.sw_block_quic = self._add_switch_item(
            cv, "block_quic", "sw_block_quic", "sw_block_quic_desc", True
        )

        dns_grid = QGridLayout()
        dns_grid.setHorizontalSpacing(14)
        dns_grid.setVerticalSpacing(6)
        self.lbl_remote_dns = QLabel(I18N.t("remote_dns_lbl"))
        self.lbl_remote_dns.setObjectName("SecondaryLabel")
        self.remote_dns_edit = QLineEdit("https://1.1.1.1/dns-query")
        enforce_english_ltr(self.remote_dns_edit, mono_size=10)
        self.remote_dns_edit.editingFinished.connect(self._emit_all)

        self.lbl_dom_dns = QLabel(I18N.t("domestic_dns_lbl"))
        self.lbl_dom_dns.setObjectName("SecondaryLabel")
        self.domestic_dns_edit = QLineEdit("178.22.122.100")
        enforce_english_ltr(self.domestic_dns_edit, mono_size=10)
        self.domestic_dns_edit.editingFinished.connect(self._emit_all)

        dns_grid.addWidget(self.lbl_remote_dns, 0, 0)
        dns_grid.addWidget(self.lbl_dom_dns, 0, 1)
        dns_grid.addWidget(self.remote_dns_edit, 1, 0)
        dns_grid.addWidget(self.domestic_dns_edit, 1, 1)
        cv.addLayout(dns_grid)

        rules_grid = QGridLayout()
        rules_grid.setHorizontalSpacing(12)
        rules_grid.setVerticalSpacing(6)

        self.lbl_direct_dom = QLabel(I18N.t("direct_domains_lbl"))
        self.lbl_direct_dom.setObjectName("SecondaryLabel")
        self.direct_domains_edit = QPlainTextEdit("geosite:ir\ngeoip:ir\ngeoip:private")
        self.direct_domains_edit.setObjectName("CodeEditor")
        self.direct_domains_edit.setMaximumHeight(95)
        enforce_english_ltr(self.direct_domains_edit, mono_size=9)
        self.direct_domains_edit.textChanged.connect(self._schedule_domain_emit)

        self.lbl_proxy_dom = QLabel(I18N.t("proxy_domains_lbl"))
        self.lbl_proxy_dom.setObjectName("SecondaryLabel")
        self.proxy_domains_edit = QPlainTextEdit("geosite:google\ngeosite:youtube\n*.gemini.google.com")
        self.proxy_domains_edit.setObjectName("CodeEditor")
        self.proxy_domains_edit.setMaximumHeight(95)
        enforce_english_ltr(self.proxy_domains_edit, mono_size=9)
        self.proxy_domains_edit.textChanged.connect(self._schedule_domain_emit)

        self.lbl_block_dom = QLabel(I18N.t("blocked_domains_lbl"))
        self.lbl_block_dom.setObjectName("SecondaryLabel")
        self.blocked_domains_edit = QPlainTextEdit("geosite:category-ads-all")
        self.blocked_domains_edit.setObjectName("CodeEditor")
        self.blocked_domains_edit.setMaximumHeight(95)
        enforce_english_ltr(self.blocked_domains_edit, mono_size=9)
        self.blocked_domains_edit.textChanged.connect(self._schedule_domain_emit)

        rules_grid.addWidget(self.lbl_direct_dom, 0, 0)
        rules_grid.addWidget(self.lbl_proxy_dom, 0, 1)
        rules_grid.addWidget(self.lbl_block_dom, 0, 2)
        rules_grid.addWidget(self.direct_domains_edit, 1, 0)
        rules_grid.addWidget(self.proxy_domains_edit, 1, 1)
        rules_grid.addWidget(self.blocked_domains_edit, 1, 2)
        cv.addLayout(rules_grid)

        vbox.addWidget(card)
        vbox.addStretch()
        self._populate_routing_combos()
        return make_transparent_scroll_area(host)

    def _build_per_app_tab(self) -> QWidget:
        host = QWidget()
        vbox = QVBoxLayout(host)
        vbox.setContentsMargins(0, 4, 6, 8)
        vbox.setSpacing(12)

        card = NeuCard(mode="raised", radius=18.0, depth=5.2, pad=6.5)
        self._neu_cards.append(card)
        cv = QVBoxLayout(card)
        cv.setContentsMargins(20, 16, 20, 16)
        cv.setSpacing(10)

        self.lbl_pa_title = QLabel(I18N.t("per_app_launcher_title"))
        self.lbl_pa_title.setFont(make_ui_font(11, QFont.Weight.ExtraBold))
        self.lbl_pa_desc = QLabel(I18N.t("per_app_launcher_desc"))
        self.lbl_pa_desc.setObjectName("MutedLabel")
        self.lbl_pa_desc.setWordWrap(True)
        cv.addWidget(self.lbl_pa_title)
        cv.addWidget(self.lbl_pa_desc)

        mode_row = QHBoxLayout()
        mode_row.setSpacing(10)
        self.lbl_pa_mode = QLabel(I18N.t("per_app_mode_lbl"))
        self.lbl_pa_mode.setObjectName("SecondaryLabel")
        self.per_app_mode_combo = QComboBox()
        self.per_app_mode_combo.currentIndexChanged.connect(self._emit_all)

        self.btn_refresh_apps = ActionPillButton("refresh", I18N.t("btn_refresh_apps"), variant="ghost")
        self.btn_refresh_apps.clicked.connect(self.discover_apps_requested.emit)

        self.btn_browse_exe = ActionPillButton("plus", I18N.t("btn_browse_exe"), variant="emerald")
        self.btn_browse_exe.clicked.connect(self._browse_and_add_exe)

        self.btn_launch_sel_app = ActionPillButton("bolt", I18N.t("btn_launch_custom"), variant="gold")
        self.btn_launch_sel_app.clicked.connect(self._launch_currently_selected_table_app)

        mode_row.addWidget(self.lbl_pa_mode)
        mode_row.addWidget(self.per_app_mode_combo, 1)
        mode_row.addWidget(self.btn_refresh_apps)
        mode_row.addWidget(self.btn_browse_exe)
        mode_row.addWidget(self.btn_launch_sel_app)
        cv.addLayout(mode_row)

        self.app_table = QTableWidget(0, 5)
        self.app_table.setObjectName("VaultTable")
        self.app_table.setMinimumHeight(230)
        self.app_table.setAlternatingRowColors(True)
        self.app_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.app_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.app_table.verticalHeader().setVisible(False)
        self.app_table.itemChanged.connect(self._on_app_table_check_changed)
        ah = self.app_table.horizontalHeader()
        ah.setSectionResizeMode(0, QHeaderView.ResizeMode.Fixed)
        self.app_table.setColumnWidth(0, 54)
        ah.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        ah.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        ah.setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        ah.setSectionResizeMode(4, QHeaderView.ResizeMode.Fixed)
        self.app_table.setColumnWidth(4, 152)
        self.lbl_pa_stats = QLabel(I18N.t("per_app_stats_fmt", tun=0, dir=0))
        self.lbl_pa_stats.setObjectName("EmeraldPill")
        enforce_english_ltr(self.lbl_pa_stats, mono_size=9, bold=True)
        self.sw_winhttp_sync = self._add_switch_item(
            cv, "per_app_winhttp_sync", "sw_winhttp_sync", "sw_winhttp_sync_desc", False
        )
        cv.addWidget(self.lbl_pa_stats)
        cv.addWidget(self.app_table, 1)

        self.lbl_pa_manual = QLabel(I18N.t("per_app_manual_lbl"))
        self.lbl_pa_manual.setObjectName("SecondaryLabel")
        self.per_app_list_edit = QPlainTextEdit("")
        self.per_app_list_edit.setObjectName("CodeEditor")
        self.per_app_list_edit.setPlaceholderText("Telegram.exe\nchrome.exe\nDiscord.exe\nCode.exe")
        self.per_app_list_edit.setMaximumHeight(74)
        enforce_english_ltr(self.per_app_list_edit, mono_size=9)
        self.per_app_list_edit.textChanged.connect(self._schedule_domain_emit)

        cv.addWidget(self.lbl_pa_manual)
        cv.addWidget(self.per_app_list_edit)
        vbox.addWidget(card, 1)

        self._populate_per_app_combos()
        self._apply_per_app_headers()
        return make_transparent_scroll_area(host)

    def _populate_per_app_combos(self) -> None:
        prev = str(self.per_app_mode_combo.currentData() or "off")
        with QSignalBlocker(self.per_app_mode_combo):
            self.per_app_mode_combo.clear()
            self.per_app_mode_combo.addItem(I18N.t("pamode_off"), "off")
            self.per_app_mode_combo.addItem(I18N.t("pamode_include"), "include")
            self.per_app_mode_combo.addItem(I18N.t("pamode_exclude"), "exclude")
            idx = self.per_app_mode_combo.findData(prev)
            if idx >= 0:
                self.per_app_mode_combo.setCurrentIndex(idx)

    def _apply_per_app_headers(self) -> None:
        self.app_table.setHorizontalHeaderLabels(
            [
                I18N.t("per_app_col_sel"),
                I18N.t("per_app_col_name"),
                I18N.t("per_app_col_exe"),
                I18N.t("per_app_col_cat"),
                I18N.t("per_app_col_launch"),
            ]
        )

    def _current_per_app_exe_set(self) -> set[str]:
        raw = self.per_app_list_edit.toPlainText()
        out: set[str] = set()
        for ln in raw.replace(";", "\n").replace(",", "\n").splitlines():
            tok = os.path.basename(ln.strip()).lower()
            if tok:
                out.add(tok)
        return out

    def update_per_app_stats(self, tunneled: int, bypassed: int) -> None:
        if hasattr(self, "lbl_pa_stats"):
            self.lbl_pa_stats.setText(I18N.t("per_app_stats_fmt", tun=int(tunneled), dir=int(bypassed)))

    def set_discovered_apps(self, apps: list) -> None:
        self._discovered_apps = [dict(a) for a in (apps or []) if isinstance(a, dict)]
        self._render_app_table()

    def _render_app_table(self) -> None:
        self._syncing_app_table = True
        self.app_table.setUpdatesEnabled(False)
        try:
            checked_set = self._current_per_app_exe_set()
            self.app_table.setRowCount(len(self._discovered_apps))
            mono = make_mono_font(9, bold=True)

            for r_idx, app in enumerate(self._discovered_apps):
                self.app_table.setRowHeight(r_idx, 42)
                exe_name = str(app.get("exe") or "").strip()
                full_path = str(app.get("path") or exe_name).strip()
                title = strip_emojis(str(app.get("name") or exe_name))
                cat = str(app.get("category") or "App")
                st = str(app.get("status") or "INSTALLED")

                chk = QTableWidgetItem()
                chk.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable | Qt.ItemFlag.ItemIsUserCheckable)
                chk.setCheckState(
                    Qt.CheckState.Checked if exe_name.lower() in checked_set else Qt.CheckState.Unchecked
                )
                chk.setData(Qt.ItemDataRole.UserRole, exe_name)
                chk.setData(Qt.ItemDataRole.UserRole + 1, full_path)
                self.app_table.setItem(r_idx, 0, chk)

                nm_it = QTableWidgetItem(title)
                nm_it.setFont(make_ui_font(10, QFont.Weight.Bold))
                if st == "ACTIVE_NET":
                    nm_it.setForeground(QColor(self._palette.accent_primary if self._palette.is_dark else "#B45309"))
                self.app_table.setItem(r_idx, 1, nm_it)

                ex_it = QTableWidgetItem(exe_name)
                ex_it.setFont(mono)
                ex_it.setForeground(QColor(self._palette.cyan))
                self.app_table.setItem(r_idx, 2, ex_it)

                cat_it = QTableWidgetItem(f"{cat} ({st})")
                cat_it.setFont(mono)
                cat_it.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                cat_it.setForeground(
                    QColor(self._palette.emerald) if st in ("ACTIVE_NET", "RUNNING") else QColor(self._palette.text_muted)
                )
                self.app_table.setItem(r_idx, 3, cat_it)

                btn_launch = QPushButton(I18N.t("btn_launch_app_row"))
                btn_launch.setObjectName("EmeraldBtn")
                btn_launch.setCursor(Qt.CursorShape.PointingHandCursor)
                btn_launch.clicked.connect(lambda _c=False, p=full_path: self.launch_app_requested.emit(p))
                cell_w = QWidget()
                cl = QHBoxLayout(cell_w)
                cl.setContentsMargins(6, 3, 6, 3)
                cl.addWidget(btn_launch)
                self.app_table.setCellWidget(r_idx, 4, cell_w)
        finally:
            self.app_table.setUpdatesEnabled(True)
            self._syncing_app_table = False

    def _on_app_table_check_changed(self, item: QTableWidgetItem) -> None:
        if self._syncing_app_table or item.column() != 0:
            return
        exe_name = str(item.data(Qt.ItemDataRole.UserRole) or "").strip()
        if not exe_name:
            return
        current_lines = [
            ln.strip()
            for ln in self.per_app_list_edit.toPlainText().splitlines()
            if ln.strip()
        ]
        low_map = {os.path.basename(x).lower(): x for x in current_lines}
        if item.checkState() == Qt.CheckState.Checked:
            low_map[exe_name.lower()] = exe_name
            if str(self.per_app_mode_combo.currentData() or "off") == "off":
                idx_inc = self.per_app_mode_combo.findData("include")
                if idx_inc >= 0:
                    self.per_app_mode_combo.setCurrentIndex(idx_inc)
        else:
            low_map.pop(exe_name.lower(), None)

        self.per_app_list_edit.blockSignals(True)
        self.per_app_list_edit.setPlainText("\n".join(low_map.values()))
        self.per_app_list_edit.blockSignals(False)
        self._emit_all()

    def _browse_and_add_exe(self) -> None:
        fpath, _ = QFileDialog.getOpenFileName(
            self,
            "Select Application Executable (.exe)",
            "",
            "Windows Executables (*.exe)",
        )
        if not fpath:
            return
        exe_base = os.path.basename(fpath)
        cur_lines = [ln.strip() for ln in self.per_app_list_edit.toPlainText().splitlines() if ln.strip()]
        if exe_base.lower() not in {os.path.basename(x).lower() for x in cur_lines}:
            cur_lines.append(exe_base)
            self.per_app_list_edit.setPlainText("\n".join(cur_lines))
        if not any(str(a.get("exe") or "").lower() == exe_base.lower() for a in self._discovered_apps):
            self._discovered_apps.insert(0, {
                "name": os.path.splitext(exe_base)[0].title(),
                "exe": exe_base,
                "path": fpath,
                "status": "CUSTOM",
                "category": "Custom App",
            })
        self._render_app_table()
        self.launch_app_requested.emit(fpath)

    def _launch_currently_selected_table_app(self) -> None:
        row = self.app_table.currentRow()
        if row < 0 and self.app_table.rowCount() > 0:
            row = 0
        if row >= 0:
            it = self.app_table.item(row, 0)
            if it is not None:
                full_p = str(it.data(Qt.ItemDataRole.UserRole + 1) or it.data(Qt.ItemDataRole.UserRole) or "")
                if full_p:
                    self.launch_app_requested.emit(full_p)
                    return
        self._browse_and_add_exe()

    def _build_behavior_tab(self) -> QWidget:
        host = QWidget()
        vbox = QVBoxLayout(host)
        vbox.setContentsMargins(0, 4, 6, 8)
        vbox.setSpacing(12)

        card = NeuCard(mode="raised", radius=18.0, depth=5.2, pad=6.5)
        self._neu_cards.append(card)
        cv = QVBoxLayout(card)
        cv.setContentsMargins(22, 18, 22, 18)
        cv.setSpacing(14)

        self.sw_min_tray = self._add_switch_item(
            cv, "minimize_to_tray", "sw_min_tray", "sw_min_tray_desc", True
        )
        self.sw_pool_fallback = self._add_switch_item(
            cv, "auto_pool_fallback", "sw_pool_fallback", "sw_pool_fallback_desc", True
        )
        self.sw_yt_guard = self._add_switch_item(
            cv, "require_youtube_6s", "sw_yt_guard", "sw_yt_guard_desc", True
        )
        self.sw_upload_burst = self._add_switch_item(
            cv, "verify_upload_stream", "sw_upload_burst", "sw_upload_burst_desc", True
        )
        self.sw_watchdog = self._add_switch_item(
            cv, "self_healing_watchdog", "sw_watchdog", "sw_watchdog_desc", True
        )

        sub_row = QHBoxLayout()
        self.lbl_sub_hrs = QLabel(I18N.t("sub_autoupdate_lbl"))
        self.lbl_sub_hrs.setObjectName("SecondaryLabel")
        self.sub_hours_combo = QComboBox()
        self.sub_hours_combo.currentIndexChanged.connect(self._on_sub_hours_combo_changed)
        sub_row.addWidget(self.lbl_sub_hrs)
        sub_row.addWidget(self.sub_hours_combo, 1)
        cv.addLayout(sub_row)

        vbox.addWidget(card)
        vbox.addStretch()
        self._populate_behavior_combos()
        return make_transparent_scroll_area(host)

    def _build_core_tab(self) -> QWidget:
        host = QWidget()
        vbox = QVBoxLayout(host)
        vbox.setContentsMargins(0, 4, 6, 8)
        vbox.setSpacing(12)

        card = NeuCard(mode="raised", radius=18.0, depth=5.2, pad=6.5)
        self._neu_cards.append(card)
        grid = QGridLayout(card)
        grid.setContentsMargins(20, 18, 20, 20)
        grid.setHorizontalSpacing(16)
        grid.setVerticalSpacing(8)

        self.engine_mode_combo = QComboBox()
        self.manual_vec_combo = QComboBox()
        enforce_english_ltr(self.manual_vec_combo, mono_size=10, bold=True)
        self.set_vectors([])

        frag_hdr_w = QWidget()
        fh_row = QHBoxLayout(frag_hdr_w)
        fh_row.setContentsMargins(0, 0, 0, 0)
        self.sw_frag = AnimatedToggleSwitch(checked=True)
        self.sw_frag.toggled.connect(lambda c: self._on_single_switch("fragment_enabled", c))
        self._switches.append(self.sw_frag)
        self.lbl_sw_frag = QLabel(I18N.t("sw_native_frag"))
        self.lbl_sw_frag.setObjectName("SecondaryLabel")
        fh_row.addWidget(self.sw_frag)
        fh_row.addWidget(self.lbl_sw_frag, 1)

        mux_hdr_w = QWidget()
        mh_row = QHBoxLayout(mux_hdr_w)
        mh_row.setContentsMargins(0, 0, 0, 0)
        self.sw_mux = AnimatedToggleSwitch(checked=False)
        self.sw_mux.toggled.connect(lambda c: self._on_single_switch("mux_enabled", c))
        self._switches.append(self.sw_mux)
        self.lbl_sw_mux = QLabel(I18N.t("sw_mux"))
        self.lbl_sw_mux.setObjectName("SecondaryLabel")
        self.mux_conc_spin = QSpinBox()
        self.mux_conc_spin.setRange(1, 64)
        self.mux_conc_spin.setValue(8)
        enforce_english_ltr(self.mux_conc_spin, mono_size=10)
        mh_row.addWidget(self.sw_mux)
        mh_row.addWidget(self.lbl_sw_mux, 1)
        mh_row.addWidget(self.mux_conc_spin)

        self.frag_packets_combo = QComboBox()
        for pk in ("tlshello", "1-3", "1-5"):
            self.frag_packets_combo.addItem(pk, pk)
        enforce_english_ltr(self.frag_packets_combo, mono_size=10)

        self.frag_len_edit = QLineEdit("5-16")
        enforce_english_ltr(self.frag_len_edit, mono_size=10)

        self.frag_int_edit = QLineEdit("2-3")
        enforce_english_ltr(self.frag_int_edit, mono_size=10)

        self.fp_combo = QComboBox()
        enforce_english_ltr(self.fp_combo, mono_size=10)
        self.set_fingerprints([])

        self.alpn_combo = QComboBox()
        for alpn in ("auto", "h2,http/1.1", "http/1.1", "h2"):
            self.alpn_combo.addItem(alpn, alpn)
        enforce_english_ltr(self.alpn_combo, mono_size=10)

        self.ed_combo = QComboBox()
        for ed in (0, 2048, 2560):
            self.ed_combo.addItem(f"{ed} B" if ed > 0 else "0 (Off)", ed)
        self.ed_combo.setCurrentIndex(1)
        enforce_english_ltr(self.ed_combo, mono_size=10)

        self.stride_spin = QSpinBox()
        self.stride_spin.setRange(0, 8192)
        self.stride_spin.setSingleStep(50)
        self.stride_spin.setValue(400)
        enforce_english_ltr(self.stride_spin, mono_size=10)

        self.jitter_spin = QSpinBox()
        self.jitter_spin.setRange(0, 2048)
        self.jitter_spin.setValue(32)
        enforce_english_ltr(self.jitter_spin, mono_size=10)

        self.mtu_spin = QSpinBox()
        self.mtu_spin.setRange(1280, 9000)
        self.mtu_spin.setValue(1360)
        enforce_english_ltr(self.mtu_spin, mono_size=10)

        self.socks_spin = QSpinBox()
        self.socks_spin.setRange(1024, 65535)
        self.socks_spin.setValue(10808)
        enforce_english_ltr(self.socks_spin, mono_size=10)

        self.http_spin = QSpinBox()
        self.http_spin.setRange(1024, 65535)
        self.http_spin.setValue(10809)
        enforce_english_ltr(self.http_spin, mono_size=10)

        self.bridge_spin = QSpinBox()
        self.bridge_spin.setRange(1024, 65535)
        self.bridge_spin.setValue(10810)
        enforce_english_ltr(self.bridge_spin, mono_size=10)

        grid.addWidget(frag_hdr_w, 0, 0)
        grid.addWidget(mux_hdr_w, 0, 1)

        self._core_field_labels: list[tuple[QLabel, str]] = []
        core_fields = [
            ("engine_mode_lbl", self.engine_mode_combo, 1, 0),
            ("manual_vec_lbl", self.manual_vec_combo, 1, 1),
            ("frag_packets_lbl", self.frag_packets_combo, 2, 0),
            ("frag_length_lbl", self.frag_len_edit, 2, 1),
            ("frag_interval_lbl", self.frag_int_edit, 3, 0),
            ("tls_fp_lbl", self.fp_combo, 3, 1),
            ("alpn_lbl", self.alpn_combo, 4, 0),
            ("early_data_lbl", self.ed_combo, 4, 1),
            ("stride_lbl", self.stride_spin, 5, 0),
            ("jitter_lbl", self.jitter_spin, 5, 1),
            ("tun_mtu_lbl", self.mtu_spin, 6, 0),
            ("socks_port_lbl", self.socks_spin, 6, 1),
            ("http_port_lbl", self.http_spin, 7, 0),
            ("bridge_port_lbl", self.bridge_spin, 7, 1),
        ]
        for key_str, widget, r, c in core_fields:
            lbl = QLabel(I18N.t(key_str))
            lbl.setObjectName("SecondaryLabel")
            self._core_field_labels.append((lbl, key_str))
            grid.addWidget(lbl, r * 2 - 1, c)
            grid.addWidget(widget, r * 2, c)

        for cb in (
            self.engine_mode_combo,
            self.manual_vec_combo,
            self.frag_packets_combo,
            self.fp_combo,
            self.alpn_combo,
            self.ed_combo,
        ):
            cb.currentIndexChanged.connect(self._emit_all)

        for ed_w in (self.frag_len_edit, self.frag_int_edit):
            ed_w.editingFinished.connect(self._emit_all)

        for sp_w in (
            self.mux_conc_spin,
            self.stride_spin,
            self.jitter_spin,
            self.mtu_spin,
            self.socks_spin,
            self.http_spin,
            self.bridge_spin,
        ):
            sp_w.valueChanged.connect(self._emit_all)

        vbox.addWidget(card)
        vbox.addStretch()
        self._populate_core_combos()
        return make_transparent_scroll_area(host)

    def _schedule_domain_emit(self) -> None:
        if not self._updating:
            self._domain_debounce.start()

    def _on_sub_hours_combo_changed(self, idx: int) -> None:
        if self._updating or idx < 0:
            return
        hrs = int(self.sub_hours_combo.itemData(idx) or 0)
        self.setting_key_changed.emit("sub_auto_update_hours", hrs)
        self._emit_all()

    def _populate_routing_combos(self) -> None:
        prev = str(self.routing_mode_combo.currentData() or "bypass_ir")
        if prev == "bypass_iran_lan":
            prev = "bypass_ir"
        with QSignalBlocker(self.routing_mode_combo):
            self.routing_mode_combo.clear()
            self.routing_mode_combo.addItem(I18N.t("rmode_bypass_ir"), "bypass_ir")
            self.routing_mode_combo.addItem(I18N.t("rmode_global"), "global")
            self.routing_mode_combo.addItem(I18N.t("rmode_custom"), "custom")
            i = self.routing_mode_combo.findData(prev)
            if i >= 0:
                self.routing_mode_combo.setCurrentIndex(i)

    def _populate_behavior_combos(self) -> None:
        prev = self.sub_hours_combo.currentData()
        hrs_val = int(prev) if prev is not None else 6
        with QSignalBlocker(self.sub_hours_combo):
            self.sub_hours_combo.clear()
            for h in SUB_UPDATE_INTERVAL_HOURS:
                lbl = I18N.t("sub_off") if h == 0 else I18N.t("sub_every_h", h=h)
                self.sub_hours_combo.addItem(lbl, h)
            i = self.sub_hours_combo.findData(hrs_val)
            if i >= 0:
                self.sub_hours_combo.setCurrentIndex(i)

    def _populate_core_combos(self) -> None:
        prev = self.engine_mode_combo.currentData() or "auto_hybrid"
        with QSignalBlocker(self.engine_mode_combo):
            self.engine_mode_combo.clear()
            self.engine_mode_combo.addItem(I18N.t("emode_hybrid"), "auto_hybrid")
            self.engine_mode_combo.addItem(I18N.t("emode_prop"), "proprietary_only")
            self.engine_mode_combo.addItem(I18N.t("emode_frag"), "fragment_only")
            i = self.engine_mode_combo.findData(prev)
            if i >= 0:
                self.engine_mode_combo.setCurrentIndex(i)

    def _add_switch_item(
        self,
        layout: QVBoxLayout,
        setting_key: str,
        title_i18n: str,
        desc_i18n: str,
        default_val: bool,
    ) -> AnimatedToggleSwitch:
        row = QHBoxLayout()
        row.setSpacing(12)
        col = QVBoxLayout()
        col.setSpacing(2)
        t_lbl = QLabel(I18N.t(title_i18n))
        t_lbl.setFont(make_ui_font(10, QFont.Weight.Bold))
        d_lbl = QLabel(I18N.t(desc_i18n))
        d_lbl.setObjectName("MutedLabel")
        d_lbl.setWordWrap(True)
        col.addWidget(t_lbl)
        col.addWidget(d_lbl)

        sw = AnimatedToggleSwitch(checked=default_val)
        sw.toggled.connect(lambda c, k=setting_key: self._on_single_switch(k, c))
        self._switches.append(sw)
        self._switch_labels.append((t_lbl, title_i18n, d_lbl, desc_i18n))

        row.addLayout(col, 1)
        row.addWidget(sw)
        layout.addLayout(row)
        return sw

    def _on_single_switch(self, key: str, checked: bool) -> None:
        if self._updating:
            return
        self.setting_key_changed.emit(key, bool(checked))
        self.settings_changed.emit(self.collect_settings())

    def set_vectors(self, vectors: list) -> None:
        prev = str(self.manual_vec_combo.currentData() or "AUTO")
        self._updating = True
        with QSignalBlocker(self.manual_vec_combo):
            self.manual_vec_combo.clear()
            self.manual_vec_combo.addItem("AUTO", "AUTO")
            for vid, vlabel in normalize_vector_entries(vectors):
                self.manual_vec_combo.addItem(vlabel, vid)
            i = self.manual_vec_combo.findData(prev)
            self.manual_vec_combo.setCurrentIndex(i if i >= 0 else 0)
        self._updating = False

    def set_fingerprints(self, fingerprints: list) -> None:
        prev = str(self.fp_combo.currentData() or "custom_poly")
        self._updating = True
        with QSignalBlocker(self.fp_combo):
            self.fp_combo.clear()
            for fp_val, fp_lbl in normalize_fingerprint_entries(fingerprints):
                self.fp_combo.addItem(fp_lbl, fp_val)
            i = self.fp_combo.findData(prev)
            self.fp_combo.setCurrentIndex(i if i >= 0 else 0)
        self._updating = False

    def set_sub_auto_update_hours_silent(self, hours: int) -> None:
        self._updating = True
        try:
            with QSignalBlocker(self.sub_hours_combo):
                idx = self.sub_hours_combo.findData(int(hours or 0))
                if idx >= 0:
                    self.sub_hours_combo.setCurrentIndex(idx)
        finally:
            self._updating = False

    def apply_settings(self, s: dict) -> None:
        if not isinstance(s, dict):
            return
        self._updating = True
        try:
            for sw, key in (
                (self.sw_block_quic, "block_quic"),
                (self.sw_winhttp_sync, "per_app_winhttp_sync"),
                (self.sw_min_tray, "minimize_to_tray"),
                (self.sw_pool_fallback, "auto_pool_fallback"),
                (self.sw_yt_guard, "require_youtube_6s"),
                (self.sw_upload_burst, "verify_upload_stream"),
                (self.sw_watchdog, "self_healing_watchdog"),
                (self.sw_frag, "fragment_enabled"),
                (self.sw_mux, "mux_enabled"),
            ):
                if key in s:
                    set_switch_blocked(sw, get_bool(s, key, sw.isChecked()))

            if "routing_mode" in s and s["routing_mode"] is not None:
                rm_val = str(s["routing_mode"]).strip()
                if rm_val == "bypass_iran_lan":
                    rm_val = "bypass_ir"
                idx_rm = self.routing_mode_combo.findData(rm_val)
                if idx_rm >= 0:
                    self.routing_mode_combo.setCurrentIndex(idx_rm)

            if "per_app_mode" in s and s["per_app_mode"] is not None:
                pa_val = str(s["per_app_mode"]).strip().lower()
                idx_pa = self.per_app_mode_combo.findData(pa_val)
                if idx_pa >= 0:
                    self.per_app_mode_combo.setCurrentIndex(idx_pa)

            if "per_app_list" in s and s["per_app_list"] is not None:
                pa_raw = s["per_app_list"]
                pa_txt = "\n".join(str(x) for x in pa_raw) if isinstance(pa_raw, list) else str(pa_raw)
                if pa_txt != self.per_app_list_edit.toPlainText():
                    self.per_app_list_edit.setPlainText(pa_txt)
                self._render_app_table()

            for combo, key in (
                (self.sub_hours_combo, "sub_auto_update_hours"),
                (self.engine_mode_combo, "engine_mode"),
                (self.manual_vec_combo, "manual_vector_id"),
                (self.frag_packets_combo, "fragment_packets"),
                (self.fp_combo, "fingerprint"),
                (self.alpn_combo, "alpn_override"),
                (self.ed_combo, "ws_early_data"),
            ):
                if key in s and s[key] is not None:
                    val = s[key]
                    if key in ("fingerprint", "manual_vector_id") and combo.findData(val) < 0:
                        combo.addItem(str(val), str(val))
                    idx = combo.findData(val)
                    if idx >= 0:
                        combo.setCurrentIndex(idx)

            for edit, key in (
                (self.remote_dns_edit, "remote_dns"),
                (self.domestic_dns_edit, "domestic_dns"),
                (self.frag_len_edit, "fragment_length"),
                (self.frag_int_edit, "fragment_interval"),
            ):
                if key in s and s[key] is not None:
                    edit.setText(str(s[key]))

            for area, primary_key, legacy_key in (
                (self.direct_domains_edit, "custom_direct_domains", "direct_domains"),
                (self.proxy_domains_edit, "custom_proxy_domains", "proxy_domains"),
                (self.blocked_domains_edit, "custom_blocked_domains", "blocked_domains"),
            ):
                raw_dom = s.get(primary_key, s.get(legacy_key))
                if raw_dom is not None:
                    if isinstance(raw_dom, list):
                        self._domains_as_list = True
                        txt = "\n".join(str(x) for x in raw_dom if str(x).strip())
                    else:
                        txt = str(raw_dom)
                    area.setPlainText(txt)

            for spin, key in (
                (self.mux_conc_spin, "mux_concurrency"),
                (self.stride_spin, "forward_stride_bytes"),
                (self.jitter_spin, "stride_jitter_bytes"),
                (self.mtu_spin, "tun_mtu"),
                (self.socks_spin, "socks_port"),
                (self.http_spin, "http_port"),
                (self.bridge_spin, "bridge_port"),
            ):
                if key in s and s[key] is not None:
                    spin.setValue(get_int(s, key, spin.value()))
        finally:
            self._updating = False

    def _serialize_domain_field(self, area: QPlainTextEdit):
        raw = area.toPlainText().strip()
        if self._domains_as_list:
            return [ln.strip() for ln in raw.replace(",", "\n").splitlines() if ln.strip()]
        return raw

    def collect_settings(self) -> dict:
        return {
            "routing_mode": str(self.routing_mode_combo.currentData() or "bypass_ir"),
            "per_app_mode": str(self.per_app_mode_combo.currentData() or "off"),
            "per_app_list": self.per_app_list_edit.toPlainText().strip(),
            "per_app_winhttp_sync": bool(self.sw_winhttp_sync.isChecked()),
            "block_quic": bool(self.sw_block_quic.isChecked()),
            "remote_dns": self.remote_dns_edit.text().strip() or "https://1.1.1.1/dns-query",
            "domestic_dns": self.domestic_dns_edit.text().strip() or "178.22.122.100",
            "custom_direct_domains": self._serialize_domain_field(self.direct_domains_edit),
            "custom_proxy_domains": self._serialize_domain_field(self.proxy_domains_edit),
            "custom_blocked_domains": self._serialize_domain_field(self.blocked_domains_edit),
            "minimize_to_tray": bool(self.sw_min_tray.isChecked()),
            "auto_pool_fallback": bool(self.sw_pool_fallback.isChecked()),
            "require_youtube_6s": bool(self.sw_yt_guard.isChecked()),
            "verify_upload_stream": bool(self.sw_upload_burst.isChecked()),
            "self_healing_watchdog": bool(self.sw_watchdog.isChecked()),
            "sub_auto_update_hours": int(self.sub_hours_combo.currentData() or 0),
            "engine_mode": str(self.engine_mode_combo.currentData() or "auto_hybrid"),
            "manual_vector_id": str(self.manual_vec_combo.currentData() or "AUTO"),
            "fragment_enabled": bool(self.sw_frag.isChecked()),
            "fragment_packets": str(self.frag_packets_combo.currentData() or "tlshello"),
            "fragment_length": self.frag_len_edit.text().strip() or "5-16",
            "fragment_interval": self.frag_int_edit.text().strip() or "2-3",
            "fingerprint": str(self.fp_combo.currentData() or "custom_poly"),
            "alpn_override": str(self.alpn_combo.currentData() or "auto"),
            "ws_early_data": int(self.ed_combo.currentData() or 0),
            "mux_enabled": bool(self.sw_mux.isChecked()),
            "mux_concurrency": int(self.mux_conc_spin.value()),
            "forward_stride_bytes": int(self.stride_spin.value()),
            "stride_jitter_bytes": int(self.jitter_spin.value()),
            "tun_mtu": int(self.mtu_spin.value()),
            "socks_port": int(self.socks_spin.value()),
            "http_port": int(self.http_spin.value()),
            "bridge_port": int(self.bridge_spin.value()),
        }

    def _emit_all(self, *_args) -> None:
        if not self._updating:
            self.settings_changed.emit(self.collect_settings())

    def retranslate_ui(self) -> None:
        self.title_lbl.setText(I18N.t("settings_title"))
        self.sub_lbl.setText(I18N.t("settings_subtitle"))
        self.sub_tabs.update_labels(
            [
                I18N.t("stab_routing"),
                I18N.t("stab_per_app"),
                I18N.t("stab_behavior"),
                I18N.t("stab_core"),
            ]
        )
        self.lbl_rmode.setText(I18N.t("routing_mode_lbl"))
        self.lbl_remote_dns.setText(I18N.t("remote_dns_lbl"))
        self.lbl_dom_dns.setText(I18N.t("domestic_dns_lbl"))
        self.lbl_direct_dom.setText(I18N.t("direct_domains_lbl"))
        self.lbl_proxy_dom.setText(I18N.t("proxy_domains_lbl"))
        self.lbl_block_dom.setText(I18N.t("blocked_domains_lbl"))
        self.lbl_pa_title.setText(I18N.t("per_app_launcher_title"))
        self.lbl_pa_desc.setText(I18N.t("per_app_launcher_desc"))
        self.lbl_pa_mode.setText(I18N.t("per_app_mode_lbl"))
        self.btn_refresh_apps.set_label_text(I18N.t("btn_refresh_apps"))
        self.btn_browse_exe.set_label_text(I18N.t("btn_browse_exe"))
        self.btn_launch_sel_app.set_label_text(I18N.t("btn_launch_custom"))
        self.lbl_pa_manual.setText(I18N.t("per_app_manual_lbl"))
        self.lbl_sub_hrs.setText(I18N.t("sub_autoupdate_lbl"))
        self.lbl_sw_frag.setText(I18N.t("sw_native_frag"))
        self.lbl_sw_mux.setText(I18N.t("sw_mux"))
        for t_l, t_k, d_l, d_k in self._switch_labels:
            t_l.setText(I18N.t(t_k))
            if d_l and d_k:
                d_l.setText(I18N.t(d_k))
        for lbl, k_str in self._core_field_labels:
            lbl.setText(I18N.t(k_str))
        self._populate_routing_combos()
        self._populate_per_app_combos()
        self._apply_per_app_headers()
        self._render_app_table()
        self._populate_behavior_combos()
        self._populate_core_combos()
        for _fl in self.findChildren(JustifiedFlowLayout):
            _fl.invalidate()

    def set_palette_theme(self, palette: ThemePalette) -> None:
        self._palette = palette
        self.sub_tabs.set_palette_theme(palette)
        for card in self._neu_cards:
            card.set_palette_theme(palette)
        for sw in self._switches:
            sw.set_palette_theme(palette)
        for b in (self.btn_refresh_apps, self.btn_browse_exe, self.btn_launch_sel_app):
            b.set_palette_theme(palette)
        self._render_app_table()






    def update_carrier_memory_badge(self, summary: dict) -> None:
        if not hasattr(self, 'carrier_mem_lbl') or not isinstance(summary, dict):
            return
        nk = summary.get('network_key', 'default')
        lv = summary.get('last_vector') or '-'
        ip = summary.get('best_clean_ip') or '-'
        self.carrier_mem_lbl.setText(_rtl_mix(f'شبکه فعال: {nk} | آخرین متد برنده: {lv} | IP تمیز: {ip}'))

    def _on_mtu_finder_finished_ui(self, res: dict) -> None:
        if hasattr(self, "btn_mtu_finder"):
            self.btn_mtu_finder.setEnabled(True)
        if not isinstance(res, dict):
            return
        if res.get("recommended_tun_mtu") and hasattr(self, "pro_tun_mtu"):
            self.pro_tun_mtu.setValue(int(res["recommended_tun_mtu"]))
        if res.get("recommended_mss") and hasattr(self, "pro_tcp_mss"):
            self.pro_tcp_mss.setValue(int(res["recommended_mss"]))
        if hasattr(self, "mtu_finder_lbl"):
            self.mtu_finder_lbl.setText(_bidi(str(res.get("message") or "تست MTU پایان یافت.")))

    def _on_dns_benchmark_finished_ui(self, best_dns: str, summary: str) -> None:
        if hasattr(self, "btn_dns_bench"):
            self.btn_dns_bench.setEnabled(True)
        if best_dns and hasattr(self, "pro_remote_dns"):
            self.pro_remote_dns.setCurrentText(str(best_dns))
        if hasattr(self, "dns_lab_status"):
            self.dns_lab_status.setText(_bidi(summary))

    def _apply_pro_preset(self, preset: str, auto_save: bool = False) -> None:
        if preset == "gaming":
            cfg = {
                "xray_log_level": "error", "block_quic_udp443": True, "dns_architecture": "fakedns_turbo",
                "fake_dns_enabled": True, "dns_hijack_port53": True, "warm_pool_mode": "FAST", "warm_pool_enabled": True,
                "tcp_nodelay_enabled": True, "tcp_fast_open": True, "tcp_keepalive_sec": 20,
                "socket_rcvbuf_kb": 512, "socket_sndbuf_kb": 192, "watchdog_enabled": True, "watchdog_interval_sec": 30,
            }
            lbl = "پروفایل گیمینگ و حداقل تاخیر اعمال شد."
        else:
            cfg = {
                "allow_lan": False, "block_quic_udp443": True, "sniffing_enabled": True, "sniffing_route_only": True,
                "xray_log_level": "error", "tls_fingerprint_override": "keep", "tls_alpn_override": "keep",
                "allow_insecure_tls": False, "mux_enabled": False, "mux_concurrency": 8,
                "warm_pool_mode": "AUTO", "warm_pool_enabled": True, "racing_enabled": True, "carrier_memory_enabled": True,
                "telegram_mtproto_routing": True, "watchdog_enabled": True, "watchdog_interval_sec": 60, "watchdog_auto_heal": True,
                "dns_architecture": "split_horizon", "dns_query_strategy": "UseIPv4",
                "remote_dns_server": "https://1.1.1.1/dns-query", "backup_remote_dns": "https://dns.google/dns-query",
                "direct_dns_server": "178.22.122.100", "bootstrap_dns_server": "1.1.1.1",
                "dns_hijack_port53": True, "fake_dns_enabled": False, "dns_disable_fallback": True, "dns_disable_fallback_if_match": True,
                "direct_block_quic": True, "direct_ip_preference": "prefer_v4", "direct_auto_mode": True,
                "direct_dns_parallel_query": True, "direct_dns_serve_stale": True, "direct_telegram_xray_fallback": True,
                "tun_mtu": 1280, "tcp_maxseg_override": 1220, "tcp_nodelay_enabled": True, "tcp_fast_open": False,
                "socket_rcvbuf_kb": 256, "socket_sndbuf_kb": 96,
            }
            lbl = "پروفایل تعادل و بهینه اعمال شد."
        self.load_pro_settings(cfg)
        if auto_save:
            self._emit_pro_settings_save(custom_msg=lbl, hot_reload=False)

    def _emit_pro_settings_save(self, custom_msg: str = "", hot_reload: bool = False) -> None:
        if not hasattr(self, "pro_tabs"):
            return
        w_mode = str(self.pro_warm_mode_combo.currentData() or "AUTO")
        payload = {
            "ui_style_theme": str(self.pro_theme_combo.currentData() or "neumorphic"),
            "warm_pool_mode": w_mode,
            "warm_pool_enabled": bool(self.pro_warm_pool_chk.isChecked() and w_mode != "OFF"),
            "racing_enabled": bool(self.pro_racing_chk.isChecked()),
            "carrier_memory_enabled": bool(self.pro_carrier_mem_chk.isChecked()),
            "strict_method_lock": bool(self.pro_strict_lock_chk.isChecked()),
            "locked_vector_id": str(self.pro_locked_vec_combo.currentData() or ""),
            "watchdog_enabled": bool(self.pro_wd_on.isChecked()),
            "watchdog_interval_sec": int(self.pro_wd_interval.value()),
            "watchdog_auto_heal": bool(self.pro_wd_heal.isChecked()),
            "dns_architecture": str(self.pro_dns_arch.currentData() or "split_horizon"),
            "dns_query_strategy": str(self.pro_dns_strat.currentData() or "UseIPv4"),
            "remote_dns_server": str(self.pro_remote_dns.currentText() or "https://1.1.1.1/dns-query").strip(),
            "direct_dns_primary": str(self.pro_remote_dns.currentText() or "https://1.1.1.1/dns-query").strip(),
            "backup_remote_dns": str(self.pro_backup_dns.currentText() or "").strip(),
            "direct_dns_backup": str(self.pro_backup_dns.currentText() or "").strip(),
            "direct_dns_server": str(self.pro_direct_dns.currentText() or "178.22.122.100").strip(),
            "bootstrap_dns_server": str(self.pro_boot_dns.text() or "1.1.1.1").strip(),
            "direct_ip_preference": str(self.pro_direct_ip_pref.currentData() or "prefer_v4"),
            "direct_block_quic": bool(self.pro_direct_block_quic.isChecked()),
            "direct_auto_mode": bool(self.pro_direct_auto_mode.isChecked()),
            "direct_dns_parallel_query": bool(self.pro_direct_parallel.isChecked()),
            "direct_dns_serve_stale": bool(self.pro_direct_serve_stale.isChecked()),
            "direct_dns_validate_region": bool(self.pro_direct_val_region.isChecked()),
            "direct_telegram_xray_fallback": bool(self.pro_direct_tg_xray.isChecked()),
            "dns_hijack_port53": bool(self.pro_dns_hijack53.isChecked()),
            "fake_dns_enabled": bool(self.pro_fakedns_chk.isChecked()),
            "dns_disable_fallback": bool(self.pro_dns_nofb_chk.isChecked()),
            "dns_disable_fallback_if_match": bool(self.pro_dns_nofb_match.isChecked()),
            "dns_disable_cache": bool(self.pro_dns_nocache_chk.isChecked()),
            "dns_client_ip": str(self.pro_edns_ip.text() or "").strip(),
            "fake_dns_pool_size": int(self.pro_fakedns_pool.value()),
            "custom_dns_hosts": str(self.pro_dns_hosts.toPlainText() or "").strip(),
            "allow_lan": bool(self.pro_allow_lan.isChecked()),
            "block_quic_udp443": bool(self.pro_block_quic.isChecked()),
            "sniffing_enabled": bool(self.pro_sniff_on.isChecked()),
            "sniffing_route_only": bool(self.pro_sniff_ro.isChecked()),
            "telegram_mtproto_routing": bool(self.pro_tg_mtproto_chk.isChecked()),
            "allow_insecure_tls": bool(self.pro_allow_insecure.isChecked()),
            "mux_enabled": bool(self.pro_mux_on.isChecked()),
            "mux_concurrency": int(self.pro_mux_conc.value()),
            "tls_fingerprint_override": str(self.pro_fp_combo.currentData() or "keep"),
            "tls_alpn_override": str(self.pro_alpn_combo.currentData() or "keep"),
            "xray_log_level": str(self.pro_log_combo.currentData() or "error"),
            "routing_domain_strategy": str(self.pro_route_strat.currentData() or "IPIfNonMatch"),
            "block_ads_malware": bool(self.pro_block_ads.isChecked()),
            "bypass_lan_private": bool(self.pro_bypass_lan.isChecked()),
            "custom_proxy_rules": str(self.pro_proxy_rules.toPlainText() or "").strip(),
            "custom_direct_rules": str(self.pro_direct_rules.toPlainText() or "").strip(),
            "custom_block_rules": str(self.pro_block_rules.toPlainText() or "").strip(),
            "tun_mtu": int(self.pro_tun_mtu.value()),
            "tcp_maxseg_override": int(self.pro_tcp_mss.value()),
            "socket_rcvbuf_kb": int(self.pro_rcvbuf_kb.value()),
            "socket_sndbuf_kb": int(self.pro_sndbuf_kb.value()),
            "tcp_keepalive_sec": int(self.pro_keepalive_sec.value()),
            "tcp_nodelay_enabled": bool(self.pro_nodelay_chk.isChecked()),
            "tcp_fast_open": bool(self.pro_tfo_chk.isChecked()),
            "finalmask_enabled": bool(self.pro_finalmask_chk.isChecked()),
            "finalmask_json": str(self.pro_finalmask_edit.toPlainText() or "").strip(),
            "xray_fragment_enabled": bool(self.pro_frag_chk.isChecked()),
            "xray_fragment_packets": str(self.pro_frag_pkts.currentText() or "tlshello").strip(),
            "xray_fragment_length": str(self.pro_frag_len.text() or "10-30").strip(),
            "xray_fragment_interval": str(self.pro_frag_int.text() or "5-15").strip(),
        }
        if hot_reload:
            self.pro_hot_reload_requested.emit(payload)
            msg = custom_msg or "ذخیره شد و تونل فعال در حال اعمال فوری است..."
        else:
            self.pro_settings_saved.emit(payload)
            msg = custom_msg or "تنظیمات با موفقیت ذخیره شد."
        self.pro_status_lbl.setStyleSheet("color: #34D399; font-size: 11px; font-weight: 600; background: transparent;")
        self.pro_status_lbl.setText(_bidi(msg))

    def load_pro_settings(self, s: dict) -> None:
        if not hasattr(self, "pro_tabs") or not isinstance(s, dict):
            return
        def _set_cb(cb, key, default_v):
            if key in s:
                idx = cb.findData(str(s.get(key) if s.get(key) is not None else default_v))
                if idx >= 0:
                    cb.blockSignals(True); cb.setCurrentIndex(idx); cb.blockSignals(False)

        _set_cb(self.pro_theme_combo, "ui_style_theme", "neumorphic")
        _set_cb(self.pro_warm_mode_combo, "warm_pool_mode", "AUTO")
        if "warm_pool_enabled" in s: self.pro_warm_pool_chk.setChecked(bool(s["warm_pool_enabled"]))
        if "racing_enabled" in s: self.pro_racing_chk.setChecked(bool(s["racing_enabled"]))
        if "carrier_memory_enabled" in s: self.pro_carrier_mem_chk.setChecked(bool(s["carrier_memory_enabled"]))
        if "strict_method_lock" in s: self.pro_strict_lock_chk.setChecked(bool(s["strict_method_lock"]))
        _set_cb(self.pro_locked_vec_combo, "locked_vector_id", "")
        if "watchdog_enabled" in s: self.pro_wd_on.setChecked(bool(s["watchdog_enabled"]))
        if "watchdog_interval_sec" in s: self.pro_wd_interval.setValue(int(s["watchdog_interval_sec"] or 60))
        if "watchdog_auto_heal" in s: self.pro_wd_heal.setChecked(bool(s["watchdog_auto_heal"]))

        _set_cb(self.pro_dns_arch, "dns_architecture", "split_horizon")
        _set_cb(self.pro_dns_strat, "dns_query_strategy", "UseIPv4")
        if "remote_dns_server" in s: self.pro_remote_dns.setCurrentText(str(s["remote_dns_server"] or "https://1.1.1.1/dns-query"))
        if "backup_remote_dns" in s: self.pro_backup_dns.setCurrentText(str(s["backup_remote_dns"] or ""))
        if "direct_dns_server" in s: self.pro_direct_dns.setCurrentText(str(s["direct_dns_server"] or "178.22.122.100"))
        if "bootstrap_dns_server" in s: self.pro_boot_dns.setText(str(s["bootstrap_dns_server"] or "1.1.1.1"))
        _set_cb(self.pro_direct_ip_pref, "direct_ip_preference", "prefer_v4")
        if "direct_block_quic" in s: self.pro_direct_block_quic.setChecked(bool(s["direct_block_quic"]))
        if "direct_auto_mode" in s: self.pro_direct_auto_mode.setChecked(bool(s["direct_auto_mode"]))
        if "direct_dns_parallel_query" in s: self.pro_direct_parallel.setChecked(bool(s["direct_dns_parallel_query"]))
        if "direct_dns_serve_stale" in s: self.pro_direct_serve_stale.setChecked(bool(s["direct_dns_serve_stale"]))
        if "direct_dns_validate_region" in s: self.pro_direct_val_region.setChecked(bool(s["direct_dns_validate_region"]))
        if "direct_telegram_xray_fallback" in s: self.pro_direct_tg_xray.setChecked(bool(s["direct_telegram_xray_fallback"]))
        if "dns_hijack_port53" in s: self.pro_dns_hijack53.setChecked(bool(s["dns_hijack_port53"]))
        if "fake_dns_enabled" in s: self.pro_fakedns_chk.setChecked(bool(s["fake_dns_enabled"]))
        if "dns_disable_fallback" in s: self.pro_dns_nofb_chk.setChecked(bool(s["dns_disable_fallback"]))
        if "dns_disable_fallback_if_match" in s: self.pro_dns_nofb_match.setChecked(bool(s["dns_disable_fallback_if_match"]))
        if "dns_disable_cache" in s: self.pro_dns_nocache_chk.setChecked(bool(s["dns_disable_cache"]))
        if "dns_client_ip" in s: self.pro_edns_ip.setText(str(s["dns_client_ip"] or ""))
        if "fake_dns_pool_size" in s: self.pro_fakedns_pool.setValue(int(s["fake_dns_pool_size"] or 65535))
        if "custom_dns_hosts" in s: self.pro_dns_hosts.setPlainText(str(s["custom_dns_hosts"] or ""))

        if "allow_lan" in s: self.pro_allow_lan.setChecked(bool(s["allow_lan"]))
        if "block_quic_udp443" in s: self.pro_block_quic.setChecked(bool(s["block_quic_udp443"]))
        if "sniffing_enabled" in s: self.pro_sniff_on.setChecked(bool(s["sniffing_enabled"]))
        if "sniffing_route_only" in s: self.pro_sniff_ro.setChecked(bool(s["sniffing_route_only"]))
        if "telegram_mtproto_routing" in s: self.pro_tg_mtproto_chk.setChecked(bool(s["telegram_mtproto_routing"]))
        if "allow_insecure_tls" in s: self.pro_allow_insecure.setChecked(bool(s["allow_insecure_tls"]))
        if "mux_enabled" in s: self.pro_mux_on.setChecked(bool(s["mux_enabled"]))
        if "mux_concurrency" in s: self.pro_mux_conc.setValue(int(s["mux_concurrency"] or 8))
        _set_cb(self.pro_fp_combo, "tls_fingerprint_override", "keep")
        _set_cb(self.pro_alpn_combo, "tls_alpn_override", "keep")
        _set_cb(self.pro_log_combo, "xray_log_level", "error")
        _set_cb(self.pro_route_strat, "routing_domain_strategy", "IPIfNonMatch")
        if "block_ads_malware" in s: self.pro_block_ads.setChecked(bool(s["block_ads_malware"]))
        if "bypass_lan_private" in s: self.pro_bypass_lan.setChecked(bool(s["bypass_lan_private"]))
        if "custom_proxy_rules" in s: self.pro_proxy_rules.setPlainText(str(s["custom_proxy_rules"] or ""))
        if "custom_direct_rules" in s: self.pro_direct_rules.setPlainText(str(s["custom_direct_rules"] or ""))
        if "custom_block_rules" in s: self.pro_block_rules.setPlainText(str(s["custom_block_rules"] or ""))

        if "tun_mtu" in s: self.pro_tun_mtu.setValue(int(s["tun_mtu"] or 1280))
        if "tcp_maxseg_override" in s: self.pro_tcp_mss.setValue(int(s["tcp_maxseg_override"] if s["tcp_maxseg_override"] is not None else 1220))
        if "socket_rcvbuf_kb" in s: self.pro_rcvbuf_kb.setValue(int(s["socket_rcvbuf_kb"] or 256))
        if "socket_sndbuf_kb" in s: self.pro_sndbuf_kb.setValue(int(s["socket_sndbuf_kb"] or 96))
        if "tcp_keepalive_sec" in s: self.pro_keepalive_sec.setValue(int(s["tcp_keepalive_sec"] if s["tcp_keepalive_sec"] is not None else 30))
        if "tcp_nodelay_enabled" in s: self.pro_nodelay_chk.setChecked(bool(s["tcp_nodelay_enabled"]))
        if "tcp_fast_open" in s: self.pro_tfo_chk.setChecked(bool(s["tcp_fast_open"]))
        if "finalmask_enabled" in s: self.pro_finalmask_chk.setChecked(bool(s["finalmask_enabled"]))
        if "finalmask_json" in s and s["finalmask_json"]: self.pro_finalmask_edit.setPlainText(str(s["finalmask_json"]))
        if "xray_fragment_enabled" in s: self.pro_frag_chk.setChecked(bool(s["xray_fragment_enabled"]))
        if "xray_fragment_packets" in s: self.pro_frag_pkts.setCurrentText(str(s["xray_fragment_packets"] or "tlshello"))
        if "xray_fragment_length" in s: self.pro_frag_len.setText(str(s["xray_fragment_length"] or "10-30"))
        if "xray_fragment_interval" in s: self.pro_frag_int.setText(str(s["xray_fragment_interval"] or "5-15"))

    def update_hardware_badge(self, info: dict) -> None:
        return

    def sync_theme_and_language(self, is_light: bool, is_glass: bool, is_fa: bool) -> None:
        self._ui_is_light = bool(is_light)
        self._ui_is_glass = bool(is_glass)
        self._ui_is_fa = bool(is_fa)
        from PySide6.QtCore import Qt
        from PySide6.QtWidgets import QLabel, QPlainTextEdit
        self.setLayoutDirection(Qt.LayoutDirection.RightToLeft if is_fa else Qt.LayoutDirection.LeftToRight)

        # 1. Translate native 6-tab SegmentedControl
        if hasattr(self, "pro_seg_nav") and hasattr(self.pro_seg_nav, "update_labels"):
            try:
                self.pro_seg_nav.update_labels(
                    [_bidi("ظاهر و اتصال"), _bidi("DNS و دایرکت"), _bidi("هسته و فایروال"), _bidi("سوکت، MTU و فرگمنت"), _bidi("تفکیک برنامه‌ها"), _bidi("بک‌آپ و بازیابی")]
                    if is_fa else ["Appearance & Conn", "DNS & Direct", "Core & Firewall", "Socket, MTU & Frag", "Per-App Split", "Backup & Restore"]
                )
            except Exception:
                pass

        # 2. Style ALL QPlainTextEdit boxes (including FinalMask JSON!) distinctly so they clearly look like input boxes
        ed_qss = _code_editor_qss(is_light, is_glass)
        for ed in self.findChildren(QPlainTextEdit):
            ed.setStyleSheet(ed_qss)

        # 3. Retranslate main buttons
        btn_map = [
            ("btn_preset_balanced", "پروفایل تعادل", "Balanced Preset"),
            ("btn_preset_gaming", "پروفایل گیمینگ", "Gaming Preset"),
            ("btn_clear_carrier_mem", "پاکسازی حافظه شبکه", "Clear Carrier Memory"),
            ("btn_dns_bench", "بنچمارک و تشخیص مسمومیت DNS", "DNS Benchmark & Poison Check"),
            ("btn_dns_flush", "پاکسازی کش DNS (داخلی + ویندوز)", "Flush DNS Cache (App + Windows)"),
            ("btn_mtu_finder", "تست و تنظیم بهترین MTU", "Discover & Apply Best MTU"),
            ("btn_finalmask_apply", "اعتبارسنجی و اعمال زنده FinalMask", "Validate & Apply Live FinalMask"),
            ("btn_perapp_import_v2", "ایمپورت لیست Per-App (v2rayNG)", "Import Per-App (v2rayNG)"),
            ("btn_perapp_export_v2", "اکسپورت لیست Per-App (v2rayNG)", "Export Per-App (v2rayNG)"),
            ("btn_backup_export_file", "خروجی فایل JSON", "Export JSON File"),
            ("btn_backup_copy_clip", "کپی بک‌آپ در کلیپ‌بورد", "Copy Backup JSON"),
            ("btn_backup_import_file", "بازیابی از فایل JSON", "Restore from File"),
            ("btn_backup_paste_clip", "بازیابی از کلیپ‌بورد", "Restore from Clipboard"),
            ("btn_pro_save", "ذخیره تنظیمات", "Save Settings"),
            ("btn_pro_hotreload", "ذخیره و اعمال فوری", "Save & Hot-Reload"),
            ("btn_pro_reset", "بازنشانی پیش‌فرض", "Reset Defaults"),
        ]
        for attr, fa_t, en_t in btn_map:
            b = getattr(self, attr, None)
            if b is not None and hasattr(b, "set_label_text"):
                b.set_label_text(_bidi(fa_t) if is_fa else en_t)

        # 4. Retranslate Theme Selector items & key Checkboxes
        if hasattr(self, "pro_theme_combo"):
            self.pro_theme_combo.blockSignals(True)
            if self.pro_theme_combo.count() >= 2:
                self.pro_theme_combo.setItemText(0, _bidi("نئومورفیسم ذغالی-طلایی (کلاسیک)") if is_fa else "Charcoal-Gold Neumorphism (Classic)")
                self.pro_theme_combo.setItemText(1, _bidi("گلس‌مورفیسم شیشه‌ای واقعی + افکت Hover") if is_fa else "True Frosted Glassmorphism + Hover")
            self.pro_theme_combo.blockSignals(False)

        chk_map = [
            ("pro_warm_pool_chk", "فعال‌سازی استخر سوکت گرم (WarmSocketPool)", "Enable WarmSocketPool"),
            ("pro_racing_chk", "موتور Racing چندمسیره + تشخیص مرگ (EMA RTT)", "Multi-Path Racing + EMA RTT"),
            ("pro_carrier_mem_chk", "یادگیری خودکار شبکه و اپراتور (AlanCarrierMemory)", "Auto Network Learning (CarrierMemory)"),
            ("pro_strict_lock_chk", "قفل قطعی متد انتخابی (Strict Method Lock)", "Strict Method Lock"),
            ("pro_wd_on", "پایش هوشمند قطعی خاموش (Passive Watchdog)", "Passive Connection Watchdog"),
            ("pro_wd_heal", "ترمیم خودکار اتصال در افت خط", "Auto-Heal on Drop"),
            ("pro_direct_block_quic", "بستن QUIC (UDP 443) در حالت دایرکت", "Block QUIC (UDP 443) in Direct Mode"),
            ("pro_direct_auto_mode", "انتخاب خودکار متد و DNS دایرکت", "Auto Direct Method & DNS"),
            ("pro_direct_parallel", "کوئری موازی DNS (Parallel Query)", "DNS Parallel Query"),
            ("pro_direct_serve_stale", "پاسخ فوری از کش منقضی (Serve-Stale)", "DNS Serve-Stale"),
            ("pro_direct_val_region", "بررسی اصالت منطقه پاسخ (Validate Region)", "Validate Region"),
            ("pro_direct_tg_xray", "روت خودکار تلگرام از طریق کانفیگ Xray در حالت دایرکت", "Auto-Route Telegram via Xray in Direct Mode"),
            ("pro_dns_hijack53", "ربایش اجباری پورت ۵۳ روی هسته", "Force Port-53 DNS Hijack"),
            ("pro_fakedns_chk", "فعال‌سازی FakeDNS", "Enable FakeDNS"),
            ("pro_dns_nofb_chk", "ممنوعیت بازگشت به DNS مسموم سیستم", "Disable Fallback to System DNS"),
            ("pro_dns_nofb_match", "قفل دامنه تطبیق‌یافته", "Disable Fallback If Match"),
            ("pro_dns_nocache_chk", "غیرفعال‌سازی کش داخلی هسته", "Disable Core DNS Cache"),
            ("pro_allow_lan", "اشتراک شبکه محلی (Allow LAN)", "Allow LAN (0.0.0.0)"),
            ("pro_block_quic", "مسدودسازی QUIC (UDP 443)", "Block QUIC (UDP 443)"),
            ("pro_sniff_on", "فعال‌سازی Sniffing عمیق", "Enable Deep Sniffing"),
            ("pro_sniff_ro", "حالت routeOnly (محافظ تلگرام)", "Sniffing routeOnly (MTProto Safe)"),
            ("pro_tg_mtproto_chk", "مسیریابی اختصاصی دیتاسنترهای تلگرام (MTProto)", "Dedicated Telegram MTProto Routing"),
            ("pro_allow_insecure", "پذیرش گواهی نامعتبر (AllowInsecure)", "Allow Insecure TLS"),
            ("pro_mux_on", "فعال‌سازی Mux.Cool", "Enable Mux.Cool"),
            ("pro_block_ads", "مسدودسازی تبلیغات (Ads)", "Block Ads & Trackers"),
            ("pro_bypass_lan", "معافیت شبکه محلی (LAN)", "Bypass Private LAN"),
            ("pro_nodelay_chk", "TCP_NODELAY (کاهش تاخیر)", "TCP_NODELAY (Low Latency)"),
            ("pro_tfo_chk", "TCP Fast Open (TFO)", "TCP Fast Open (TFO)"),
            ("pro_finalmask_chk", "فعال‌سازی FinalMask Fragment (اعمال زنده روی بریج)", "Enable Live FinalMask Fragment"),
            ("pro_frag_chk", "فرگمنت بومی Xray TLS", "Native Xray TLS Fragment"),
        ]
        for attr, fa_t, en_t in chk_map:
            c = getattr(self, attr, None)
            if c is not None:
                c.setText(_bidi(fa_t) if is_fa else en_t)

        # 5. Synchronize every QLabel text color cleanly for Light vs Dark (NEVER black-on-black!)
        fg_main = "#0F172A" if is_light else "#F1F5F9"
        fg_sub = "#334155" if is_light else "#CBD5E1"
        fg_gold = "#92400E" if is_light else "#F5D06B"
        fg_em = "#047857" if is_light else "#34D399"
        for lbl in self.findChildren(QLabel):
            if not hasattr(lbl, "_v183_role"):
                q0 = (lbl.styleSheet() or "").lower()
                if "#f5d06b" in q0 or "#b45309" in q0 or "#92400e" in q0:
                    lbl._v183_role = "gold"
                elif "#34d399" in q0 or "#047857" in q0:
                    lbl._v183_role = "emerald"
                else:
                    lbl._v183_role = "sub"
                lbl._v183_size = "15px" if "15px" in q0 else ("12.5px" if "12.5px" in q0 else "11.5px")
                lbl._v183_bold = "800" if "800" in q0 else ("700" if "700" in q0 else "600")
            col = fg_gold if lbl._v183_role == "gold" else (fg_em if lbl._v183_role == "emerald" else fg_sub)
            lbl.setStyleSheet(f"color: {col}; font-size: {lbl._v183_size}; font-weight: {lbl._v183_bold}; background: transparent;")





















class LogsPage(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self._all_lines: list[str] = []
        self._warn_only = False

        root = QVBoxLayout(self)
        root.setContentsMargins(20, 12, 20, 14)
        root.setSpacing(10)

        self.top_card = NeuCard(mode="raised", radius=16.0, depth=4.5, pad=5.0)
        top = QHBoxLayout(self.top_card)
        top.setContentsMargins(16, 11, 16, 11)
        top.setSpacing(8)
        self.title_lbl = QLabel(I18N.t("logs_title"))
        self.title_lbl.setObjectName("PageTitle")

        self.search_edit = QLineEdit()
        self.search_edit.setPlaceholderText(I18N.t("logs_search_ph"))
        self.search_edit.setMaximumWidth(280)
        enforce_english_ltr(self.search_edit, mono_size=10)
        self.search_edit.textChanged.connect(lambda _t: self._refresh_view())

        self.filter_seg = SegmentedControl([I18N.t("logs_all"), I18N.t("logs_warn")])
        self.filter_seg.current_changed.connect(self._on_filter_mode)

        self.copy_btn = QPushButton(I18N.t("logs_copy"))
        self.copy_btn.setObjectName("GhostBtn")
        self.copy_btn.clicked.connect(lambda: QGuiApplication.clipboard().setText(self.console.toPlainText()))

        self.clear_btn = QPushButton(I18N.t("logs_clear"))
        self.clear_btn.setObjectName("DangerBtn")
        self.clear_btn.clicked.connect(self._clear)

        self.save_btn = QPushButton(I18N.t("logs_save"))
        self.save_btn.setObjectName("AccentBtn")
        self.save_btn.clicked.connect(self._export)

        top.addWidget(self.title_lbl)
        top.addStretch()
        top.addWidget(self.search_edit)
        top.addWidget(self.filter_seg)
        top.addWidget(self.copy_btn)
        top.addWidget(self.clear_btn)
        top.addWidget(self.save_btn)
        root.addWidget(self.top_card)

        self.console = QPlainTextEdit()
        self.console.setObjectName("LogConsole")
        self.console.setReadOnly(True)
        enforce_english_ltr(self.console, mono_size=10)
        root.addWidget(self.console, 1)
        _auto_justify_button_bars(self)

    def _on_filter_mode(self, idx: int) -> None:
        self._warn_only = (idx == 1)
        self._refresh_view()

    def _matches(self, line: str) -> bool:
        low = line.lower()
        if self._warn_only and not any(w in low for w in ("warn", "err", "fail", "timeout", "drop", "block")):
            return False
        q = self.search_edit.text().strip().lower()
        return (not q) or (q in low)

    def append_line(self, line: str) -> None:
        clean = strip_emojis(line)
        self._all_lines.append(clean)
        if len(self._all_lines) > 5000:
            self._all_lines = self._all_lines[-5000:]
        if self._matches(clean):
            self.console.appendPlainText(clean)
            sb = self.console.verticalScrollBar()
            sb.setValue(sb.maximum())

    def _refresh_view(self) -> None:
        self.console.setUpdatesEnabled(False)
        try:
            filtered = [ln for ln in self._all_lines if self._matches(ln)]
            self.console.setPlainText("\n".join(filtered))
            sb = self.console.verticalScrollBar()
            sb.setValue(sb.maximum())
        finally:
            self.console.setUpdatesEnabled(True)

    def _clear(self) -> None:
        self._all_lines.clear()
        self.console.clear()

    def _export(self) -> None:
        fpath, _ = QFileDialog.getSaveFileName(self, "Export Logs", "alan-rip-dpi.log", "Log Files (*.log *.txt)")
        if fpath:
            Path(fpath).write_text(self.console.toPlainText(), encoding="utf-8")

    def retranslate_ui(self) -> None:
        self.title_lbl.setText(I18N.t("logs_title"))
        self.search_edit.setPlaceholderText(I18N.t("logs_search_ph"))
        self.filter_seg.update_labels([I18N.t("logs_all"), I18N.t("logs_warn")])
        self.copy_btn.setText(I18N.t("logs_copy"))
        self.clear_btn.setText(I18N.t("logs_clear"))
        self.save_btn.setText(I18N.t("logs_save"))
        for _fl in self.findChildren(JustifiedFlowLayout):
            _fl.invalidate()

    def set_palette_theme(self, palette: ThemePalette) -> None:
        self.top_card.set_palette_theme(palette)
        self.filter_seg.set_palette_theme(palette)


class AboutPage(QWidget):
    check_update_requested = Signal()

    LINKS_SPEC = [
        ("about_repo_win", "GitHub — Alan-RIP-Dpi-Windows", "https://github.com/DrAlanK/Alan-RIP-Dpi-Windows", "globe"),
        ("about_repo_android", "GitHub — Alan-RIP-Dpi-Android", "https://github.com/DrAlanK/Alan-RIP-Dpi-Android", "bolt"),
        ("about_core_xray", "Core Engine — XTLS / Xray-core", "https://github.com/XTLS/Xray-core", "configs"),
        ("about_telegram", "Telegram Channel — @LabALan", "https://t.me/LabALan", "wave"),
        ("about_credit_floxu", "Acknowledgment — Floxu1 (OOB Method)", "https://github.com/Floxu1/", "shield_check"),
        ("about_credit_wintun", "TUN Driver — Wintun Virtual Adapter", "https://www.wintun.net/", "routing"),
    ]

    def __init__(self, parent=None):
        super().__init__(parent)
        self._palette: ThemePalette = DARK_PALETTE
        self._latest_download_url = "https://github.com/DrAlanK/Alan-RIP-Dpi-Windows/releases/latest"
        self._cards: list[NeuCard] = []
        self._link_buttons: list[tuple[ActionPillButton, str, str]] = []
        self._link_labels: list[tuple[QLabel, str]] = []

        root = QVBoxLayout(self)
        root.setContentsMargins(20, 12, 20, 14)
        root.setSpacing(12)

        host = QWidget()
        vbox = QVBoxLayout(host)
        vbox.setContentsMargins(0, 2, 6, 8)
        vbox.setSpacing(12)

        # Hero Brand & Version Card
        brand_card = NeuCard(mode="raised", radius=20.0, depth=5.5, pad=6.5)
        self._cards.append(brand_card)
        b_row = QHBoxLayout(brand_card)
        b_row.setContentsMargins(24, 20, 24, 20)
        b_row.setSpacing(16)

        self.logo_glyph = VectorGlyph("shield_check", size=54, custom_hex="#FFD000")
        b_col = QVBoxLayout()
        b_col.setSpacing(4)
        t_line = QHBoxLayout()
        t_line.setSpacing(10)
        self.title_lbl = QLabel("Alan-RIP-Dpi")
        self.title_lbl.setObjectName("PageTitle")
        self.ver_pill = QLabel("v1.7.0")
        self.ver_pill.setObjectName("EmeraldPill")
        enforce_english_ltr(self.ver_pill, mono_size=10, bold=True)
        t_line.addWidget(self.title_lbl)
        t_line.addWidget(self.ver_pill)
        t_line.addStretch()

        self.desc_lbl = QLabel(I18N.t("about_subtitle"))
        self.desc_lbl.setObjectName("MutedLabel")
        self.desc_lbl.setWordWrap(True)
        b_col.addLayout(t_line)
        b_col.addWidget(self.desc_lbl)

        b_row.addWidget(self.logo_glyph, 0, Qt.AlignmentFlag.AlignVCenter)
        b_row.addLayout(b_col, 1)
        vbox.addWidget(brand_card)

        # Auto-Update Checker Card
        upd_card = NeuCard(mode="raised", radius=18.0, depth=5.2, pad=6.5)
        self._cards.append(upd_card)
        u_vbox = QVBoxLayout(upd_card)
        u_vbox.setContentsMargins(22, 18, 22, 18)
        u_vbox.setSpacing(10)

        u_top = QHBoxLayout()
        u_top.setSpacing(12)
        u_txt_col = QVBoxLayout()
        u_txt_col.setSpacing(3)
        self.upd_title_lbl = QLabel(I18N.t("about_upd_title"))
        self.upd_title_lbl.setFont(make_ui_font(11, QFont.Weight.ExtraBold))
        self.upd_status_lbl = QLabel(I18N.t("about_upd_idle"))
        self.upd_status_lbl.setObjectName("SecondaryLabel")
        u_txt_col.addWidget(self.upd_title_lbl)
        u_txt_col.addWidget(self.upd_status_lbl)

        self.btn_check_upd = ActionPillButton("refresh", I18N.t("about_check_update"), variant="gold")
        self.btn_check_upd.clicked.connect(self._on_check_clicked)

        self.btn_download_upd = ActionPillButton("download", I18N.t("about_download_btn"), variant="emerald")
        self.btn_download_upd.clicked.connect(lambda: QDesktopServices.openUrl(QUrl(self._latest_download_url)))
        self.btn_download_upd.hide()

        u_top.addLayout(u_txt_col, 1)
        u_top.addWidget(self.btn_download_upd)
        u_top.addWidget(self.btn_check_upd)
        u_vbox.addLayout(u_top)

        self.upd_notes_box = QPlainTextEdit()
        self.upd_notes_box.setObjectName("CodeEditor")
        self.upd_notes_box.setReadOnly(True)
        self.upd_notes_box.setMaximumHeight(110)
        self.upd_notes_box.hide()
        u_vbox.addWidget(self.upd_notes_box)
        vbox.addWidget(upd_card)

        # Links & Ecosystem Card
        links_card = NeuCard(mode="raised", radius=18.0, depth=5.2, pad=6.5)
        self._cards.append(links_card)
        l_vbox = QVBoxLayout(links_card)
        l_vbox.setContentsMargins(22, 18, 22, 18)
        l_vbox.setSpacing(10)

        self.links_hdr_lbl = QLabel(I18N.t("about_links_title"))
        self.links_hdr_lbl.setFont(make_ui_font(11, QFont.Weight.ExtraBold))
        l_vbox.addWidget(self.links_hdr_lbl)

        grid = QGridLayout()
        grid.setHorizontalSpacing(14)
        grid.setVerticalSpacing(10)

        for idx, (i18n_k, sub_url_lbl, url_str, ic_name) in enumerate(self.LINKS_SPEC):
            item_card = NeuCard(mode="inset", radius=14.0, depth=3.4, pad=3.5)
            self._cards.append(item_card)
            ir = QHBoxLayout(item_card)
            ir.setContentsMargins(14, 10, 14, 10)
            ir.setSpacing(10)

            ic_col = QVBoxLayout()
            ic_col.setSpacing(2)
            lbl = QLabel(I18N.t(i18n_k))
            lbl.setFont(make_ui_font(10, QFont.Weight.Bold))
            self._link_labels.append((lbl, i18n_k))

            url_lbl = QLabel(sub_url_lbl)
            url_lbl.setObjectName("MutedLabel")
            enforce_english_ltr(url_lbl, mono_size=8)
            ic_col.addWidget(lbl)
            ic_col.addWidget(url_lbl)

            open_btn = ActionPillButton(ic_name, I18N.t("about_open_link"), variant="ghost")
            open_btn.clicked.connect(lambda _c=False, u=url_str: QDesktopServices.openUrl(QUrl(u)))
            self._link_buttons.append((open_btn, i18n_k, url_str))

            ir.addLayout(ic_col, 1)
            ir.addWidget(open_btn)
            grid.addWidget(item_card, idx // 2, idx % 2)

        l_vbox.addLayout(grid)
        vbox.addWidget(links_card)
        vbox.addStretch()

        root.addWidget(make_transparent_scroll_area(host), 1)

    def _on_check_clicked(self) -> None:
        self.btn_check_upd.setEnabled(False)
        self.upd_status_lbl.setText(I18N.t("about_checking"))
        self.check_update_requested.emit()

    def apply_update_result(self, info: dict) -> None:
        self.btn_check_upd.setEnabled(True)
        if not isinstance(info, dict):
            return
        cur_v = str(info.get("current_version") or "1.7.0")
        lat_v = str(info.get("latest_version") or cur_v)
        self.ver_pill.setText(f"v{cur_v}")

        if not info.get("ok"):
            err = str(info.get("error") or "Network Error")
            self.upd_status_lbl.setText(I18N.t("about_error", err=err))
            self.btn_download_upd.hide()
            return

        rel_url = str(info.get("download_url") or info.get("release_url") or self._latest_download_url)
        self._latest_download_url = rel_url
        notes = str(info.get("notes") or "").strip()

        if info.get("has_update"):
            self.upd_status_lbl.setText(I18N.t("about_new_ver", ver=lat_v))
            self.btn_download_upd.set_label_text(f"{I18N.t('about_download_btn')} (v{lat_v})")
            self.btn_download_upd.show()
            if notes:
                self.upd_notes_box.setPlainText(notes)
                self.upd_notes_box.show()
        else:
            self.upd_status_lbl.setText(I18N.t("about_up_to_date", ver=cur_v))
            self.btn_download_upd.hide()
            self.upd_notes_box.hide()

    def retranslate_ui(self) -> None:
        self.desc_lbl.setText(I18N.t("about_subtitle"))
        self.upd_title_lbl.setText(I18N.t("about_upd_title"))
        self.btn_check_upd.set_label_text(I18N.t("about_check_update"))
        self.btn_download_upd.set_label_text(I18N.t("about_download_btn"))
        self.links_hdr_lbl.setText(I18N.t("about_links_title"))
        for lbl, key in self._link_labels:
            lbl.setText(I18N.t(key))
        for btn, _k, _u in self._link_buttons:
            btn.set_label_text(I18N.t("about_open_link"))

    def set_palette_theme(self, palette: ThemePalette) -> None:
        self._palette = palette
        self.logo_glyph.set_palette_theme(palette, "#FFD000")
        for c in self._cards:
            c.set_palette_theme(palette)
        self.btn_check_upd.set_palette_theme(palette)
        self.btn_download_upd.set_palette_theme(palette)
        for btn, _k, _u in self._link_buttons:
            btn.set_palette_theme(palette)


def _drain_layout_widgets(layout) -> list:
    widgets = []
    if layout is None:
        return widgets
    while layout.count():
        item = layout.takeAt(0)
        if item is None:
            continue
        w = item.widget()
        if w is not None:
            widgets.append(w)
        else:
            sub = item.layout()
            if sub is not None:
                widgets.extend(_drain_layout_widgets(sub))
    return widgets


def _find_widget_parent_layout(layout, target_widget):
    if layout is None or target_widget is None:
        return None, -1
    for i in range(layout.count()):
        item = layout.itemAt(i)
        if item is None:
            continue
        if item.widget() is target_widget:
            return layout, i
        sub = item.layout()
        if sub is not None:
            fl, fi = _find_widget_parent_layout(sub, target_widget)
            if fl is not None:
                return fl, fi
        wdg = item.widget()
        if wdg is not None and wdg.layout() is not None:
            fl, fi = _find_widget_parent_layout(wdg.layout(), target_widget)
            if fl is not None:
                return fl, fi
    return None, -1


def _find_child_layout_parent(root_layout, target_layout):
    if root_layout is None or target_layout is None:
        return None, -1
    for i in range(root_layout.count()):
        item = root_layout.itemAt(i)
        if item is None:
            continue
        sub = item.layout()
        if sub is target_layout:
            return root_layout, i
        if sub is not None:
            fl, fi = _find_child_layout_parent(sub, target_layout)
            if fl is not None:
                return fl, fi
        wdg = item.widget()
        if wdg is not None and wdg.layout() is not None:
            fl, fi = _find_child_layout_parent(wdg.layout(), target_layout)
            if fl is not None:
                return fl, fi
    return None, -1


def _replace_container_layout(container: QWidget, new_layout) -> None:
    old_lay = container.layout()
    if old_lay is not None:
        dummy = QWidget()
        dummy.setLayout(old_lay)
        dummy.deleteLater()
    container.setLayout(new_layout)
    container.setMinimumHeight(0)
    container.setMaximumHeight(16777215)
    sp = container.sizePolicy()
    container.setSizePolicy(sp.horizontalPolicy(), QSizePolicy.Policy.Preferred)


def _extract_widget_caption(w: QWidget) -> str:
    for attr in ("_label", "_text_lbl", "lbl"):
        sub = getattr(w, attr, None)
        if sub is not None and hasattr(sub, "text"):
            return str(sub.text() or "").strip()
    if hasattr(w, "_text"):
        return str(getattr(w, "_text") or "").strip()
    if hasattr(w, "text"):
        try:
            return str(w.text() or "").strip()
        except Exception:
            pass
    return ""


def _auto_justify_button_bars(root_widget, skip_widgets=None) -> int:
    """
    Traverses the full widget hierarchy — including QTabWidget, QScrollArea,
    QStackedWidget, and NeuCard containers — converting crowded QHBoxLayout
    button rows into responsive JustifiedFlowLayout rows.
    """
    from PySide6.QtWidgets import (
        QAbstractButton,
        QComboBox,
        QLineEdit,
        QPlainTextEdit,
        QProgressBar,
        QScrollArea,
        QSlider,
        QSpinBox,
        QStackedWidget,
        QTableWidget,
        QTabWidget,
        QTextEdit,
    )

    skip_set = set(skip_widgets or ())
    disqualifying_types = (
        QLineEdit,
        QPlainTextEdit,
        QTextEdit,
        QTableWidget,
        QScrollArea,
        QTabWidget,
        QSlider,
        QProgressBar,
        QSpinBox,
    )

    widget_root_targets = []
    sub_layout_targets = []
    visited_layouts = set()
    visited_widgets = set()

    def _is_crowded_button_row(hlay: QHBoxLayout) -> bool:
        wdgs = []
        for j in range(hlay.count()):
            it = hlay.itemAt(j)
            if it is None:
                continue
            if it.layout() is not None:
                return False
            w = it.widget()
            if w is not None:
                wdgs.append(w)
        if len(wdgs) < 3:
            return False
        if any(w in skip_set for w in wdgs):
            return False
        if any(isinstance(w, disqualifying_types) for w in wdgs):
            return False

        btn_cnt = 0
        for w in wdgs:
            if isinstance(w, QAbstractButton):
                btn_cnt += 1
            elif isinstance(w, QComboBox):
                continue
            elif isinstance(w, QLabel):
                if w.objectName() in ("PageTitle", "HeroHeadline", "SectionTitle"):
                    return False
            else:
                return False
        return btn_cnt >= 2 and len(wdgs) >= 3

    def _walk_widget(wdg: QWidget):
        if wdg is None or id(wdg) in visited_widgets:
            return
        visited_widgets.add(id(wdg))

        if isinstance(wdg, QScrollArea):
            inner = wdg.widget()
            if inner is not None:
                _walk_widget(inner)
            return

        if isinstance(wdg, (QTabWidget, QStackedWidget)):
            for idx_t in range(wdg.count()):
                _walk_widget(wdg.widget(idx_t))
            return

        if wdg.layout() is not None:
            _walk_layout(wdg.layout(), owner_widget=wdg)

    def _walk_layout(lay, owner_widget=None):
        if lay is None or id(lay) in visited_layouts:
            return
        visited_layouts.add(id(lay))

        if isinstance(lay, QHBoxLayout) and owner_widget is not None and owner_widget is not root_widget:
            if _is_crowded_button_row(lay):
                widget_root_targets.append((owner_widget, lay))
                return

        for i in range(lay.count()):
            item = lay.itemAt(i)
            if item is None:
                continue
            sub = item.layout()
            if sub is not None:
                if isinstance(lay, QVBoxLayout) and isinstance(sub, QHBoxLayout) and _is_crowded_button_row(sub):
                    sub_layout_targets.append((lay, sub))
                    continue
                _walk_layout(sub, owner_widget=None)
            wdg = item.widget()
            if wdg is not None:
                _walk_widget(wdg)

    _walk_widget(root_widget)

    converted = 0
    for card_w, old_h in widget_root_targets:
        wdgs = _drain_layout_widgets(old_h)
        m = old_h.contentsMargins()
        flow = JustifiedFlowLayout(h_spacing=8, v_spacing=8, justify=True)
        flow.setContentsMargins(m)
        _replace_container_layout(card_w, flow)
        for w in wdgs:
            w.setParent(card_w)
            flow.addWidget(w)
        converted += 1

    for parent_v, old_h in sub_layout_targets:
        cur_idx = -1
        for k in range(parent_v.count()):
            if parent_v.itemAt(k).layout() is old_h:
                cur_idx = k
                break
        if cur_idx < 0:
            continue
        wdgs = _drain_layout_widgets(old_h)
        m = old_h.contentsMargins()
        parent_v.takeAt(cur_idx)
        flow = JustifiedFlowLayout(h_spacing=8, v_spacing=8, justify=True)
        flow.setContentsMargins(m)
        for w in wdgs:
            flow.addWidget(w)
        parent_v.insertLayout(cur_idx, flow)
        converted += 1

    return converted


def _reorganize_configs_page_toolbars(page) -> None:
    """
    Splits ConfigsPage's crowded 11-button bar into 3 balanced zones:
      1) Group Tabs Strip + [Update This Sub] [Update All Subs]
      2) Primary Action Bar (JustifiedFlowLayout): 6 core actions
      3) Search Row: [Select All] [Search Box] [Sort Ping] [Remove Dupes] [Prune Dead]
    """
    root = page.layout()
    btn_import = getattr(page, "btn_import", None)
    if root is None or btn_import is None:
        return

    old_tb, _ = _find_widget_parent_layout(root, btn_import)
    if old_tb is None or isinstance(old_tb, JustifiedFlowLayout):
        return

    tb_owner = old_tb.parentWidget()
    is_card_root = (tb_owner is not None) and (tb_owner is not page) and (tb_owner.layout() is old_tb)

    if is_card_root:
        tb_parent, tb_idx = _find_widget_parent_layout(root, tb_owner)
    else:
        tb_parent, tb_idx = _find_child_layout_parent(root, old_tb)

    all_tb_widgets = _drain_layout_widgets(old_tb)
    old_margins = old_tb.contentsMargins()

    # Map widget -> attribute name on page for reliable classification
    attr_by_id = {id(val): key.lower() for key, val in vars(page).items() if isinstance(val, QWidget)}

    sub_btns = []
    maint_btns = []
    primary_btns = []

    for w in all_tb_widgets:
        aname = attr_by_id.get(id(w), "")
        cap = _extract_widget_caption(w).lower()

        if aname in ("btn_upd_this_sub", "btn_upd_all_subs") or any(
            k in cap for k in ("همین ساب", "کل ساب", "update this sub", "update all sub")
        ):
            sub_btns.append(w)
        elif any(k in aname for k in ("sort", "dedup", "dup", "prune", "dead", "clean")) or any(
            k in cap for k in ("مرتب", "تکراری", "خراب", "sort", "dup", "prune", "dead")
        ):
            maint_btns.append(w)
        else:
            primary_btns.append(w)

    # 1. Install JustifiedFlowLayout with ONLY the 6 primary buttons
    primary_flow = JustifiedFlowLayout(h_spacing=8, v_spacing=8, justify=True)
    primary_flow.setContentsMargins(old_margins)

    if is_card_root:
        _replace_container_layout(tb_owner, primary_flow)
        target_parent_w = tb_owner
    else:
        if tb_parent is not None and tb_idx >= 0:
            tb_parent.takeAt(tb_idx)
            tb_parent.insertLayout(tb_idx, primary_flow)
        target_parent_w = page

    for w in primary_btns:
        w.setParent(target_parent_w)
        primary_flow.addWidget(w)

    # 2. Relocate 'Update This Sub' & 'Update All Subs' beside the Group Tabs card
    placed_subs = False
    if sub_btns and isinstance(tb_parent, QVBoxLayout) and tb_idx > 0:
        prev_item = tb_parent.itemAt(tb_idx - 1)
        prev_w = prev_item.widget() if prev_item is not None else None
        if prev_w is not None:
            tb_parent.takeAt(tb_idx - 1)
            tabs_outer = QHBoxLayout()
            tabs_outer.setContentsMargins(0, 0, 0, 0)
            tabs_outer.setSpacing(8)
            tabs_outer.addWidget(prev_w, 1)
            for sb in sub_btns:
                sb.setParent(page)
                tabs_outer.addWidget(sb, 0, Qt.AlignmentFlag.AlignVCenter)
            tb_parent.insertLayout(tb_idx - 1, tabs_outer)
            placed_subs = True

    if sub_btns and not placed_subs:
        for sb in sub_btns:
            sb.setParent(target_parent_w)
            primary_flow.addWidget(sb)

    # 3. Relocate 'Sort Ping', 'Remove Dupes', 'Prune Dead' right next to Search Bar
    from PySide6.QtWidgets import QLineEdit
    search_edit = getattr(page, "search_edit", None)
    if search_edit is None:
        edits = page.findChildren(QLineEdit)
        search_edit = edits[0] if edits else None

    if maint_btns:
        s_parent, _ = _find_widget_parent_layout(root, search_edit)
        if isinstance(s_parent, QHBoxLayout):
            s_owner = s_parent.parentWidget() or page
            if search_edit is not None:
                search_edit.setMinimumWidth(180)
                search_edit.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
                s_parent.setStretchFactor(search_edit, 1)
            for mb in maint_btns:
                mb.setParent(s_owner)
                s_parent.addWidget(mb)
        else:
            for mb in maint_btns:
                mb.setParent(target_parent_w)
                primary_flow.addWidget(mb)

    skip_w = set(sub_btns) | set(maint_btns) | ({search_edit} if search_edit is not None else set())
    _auto_justify_button_bars(page, skip_widgets=skip_w)


def _rtl_mix(text: str) -> str:
    """Adds Unicode RLM so Persian+English strings render in natural RTL order without flipped parens."""
    return "\u200f" + str(text or "")









class HomeLocationHubDialog(QDialog):
    """
    Compact Dark/Gold Liquid Glass 3-Tab Hub opened from the Home control bar:
      - Tab 1: Locations (Countries + Cloud Repo Refresh)
      - Tab 2: Protocol & Transport Filter (XHTTP, WS, gRPC, Reality, TLS, TCP, VLESS/VMess/Trojan/SS)
      - Tab 3: 4-Line Parallel Real Repo SpeedTest (Ping + DL + UL + one-click connect)
    Keeps HomePage 100% uncluttered with zero vertical squishing.
    """

    location_selected = Signal(str)
    repo_refresh_requested = Signal()
    protocol_filter_changed = Signal(str)
    repo_speedtest_requested = Signal()
    repo_speedtest_stop_requested = Signal()
    repo_speed_row_ready = Signal(dict)
    repo_speed_finished = Signal(list)
    repo_speed_connect_requested = Signal(str, str)
    locations_synced = Signal(list, str, list, str)

    def __init__(self, parent=None, locations=None, selected_loc: str = "AUTO", protocols=None, selected_proto: str = "ALL"):
        super().__init__(parent)
        self._apply_win_dark_titlebar()
        from PySide6.QtCore import Qt
        from PySide6.QtWidgets import (
            QAbstractItemView,
            QComboBox,
            QHBoxLayout,
            QHeaderView,
            QLabel,
            QTableWidget,
            QTableWidgetItem,
            QTabWidget,
            QVBoxLayout,
            QWidget,
        )
        self.setWindowTitle("مرکز موقعیت، پروتکل و تست سرعت مخزن")
        self.resize(700, 440)
        self._repo_spd_rows = []
        self._active_proto = str(selected_proto or "ALL").upper()

        self.setStyleSheet("""
            QDialog { background: #0E121A; color: #E5E7EB; }
            QLabel { color: #CBD5E1; font-size: 12px; background: transparent; }
            QComboBox {
                background: rgba(15, 20, 30, 0.92); color: #F3F4F6;
                border: 1px solid rgba(255,255,255,0.12); border-radius: 9px; padding: 6px 10px;
            }
            QTableWidget {
                background: rgba(10, 14, 20, 0.88); color: #E5E7EB;
                border: 1px solid rgba(255,255,255,0.09); border-radius: 10px;
                gridline-color: rgba(255,255,255,0.05); font-size: 11.5px;
            }
            QHeaderView::section {
                background: #141925; color: #F5D06B; border: none; padding: 6px; font-weight: 700;
            }
        """)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 14, 16, 14)
        lay.setSpacing(10)

        hdr = QLabel(_rtl_mix("مرکز هوشمند مخزن ابری — انتخاب کشور، فیلتر پروتکل و تست سرعت ۴ لاین"))
        hdr.setStyleSheet("color: #F5D06B; font-size: 13.5px; font-weight: 800;")
        lay.addWidget(hdr)

        tabs = QTabWidget(self)
        self.hub_tabs = tabs
        tabs.setDocumentMode(True)
        tabs.tabBar().setExpanding(True)
        tabs.setStyleSheet("""
            QTabWidget::pane {
                border: 1px solid rgba(255,255,255,0.08); border-radius: 12px;
                background: rgba(12,16,23,0.65); padding: 12px; margin-top: 6px;
            }
            QTabBar::tab {
                background: rgba(255,255,255,0.04); color: #9CA3AF; padding: 8px 12px;
                margin: 0px 3px; border: 1px solid rgba(255,255,255,0.06); border-radius: 9px;
                font-weight: 700; font-size: 11.5px;
            }
            QTabBar::tab:selected {
                background: rgba(245,208,107,0.16); color: #F5D06B;
                border: 1px solid rgba(245,208,107,0.52);
            }
        """)

        # Tab 1: Locations
        t_loc = QWidget()
        v1 = QVBoxLayout(t_loc)
        v1.setSpacing(10)
        r1 = QHBoxLayout()
        r1.setSpacing(8)
        self.loc_combo = QComboBox()
        self.btn_refresh_repo = ActionPillButton("refresh", "بروزرسانی مخزن ابری", variant="ghost")
        r1.addWidget(QLabel(_rtl_mix("کشور مقصد:")))
        r1.addWidget(self.loc_combo, 1)
        r1.addWidget(self.btn_refresh_repo)
        v1.addLayout(r1)
        self.loc_status = QLabel(_rtl_mix("انتخاب کشور بلافاصله روی حالت اتصال خودکار اعمال می‌شود."))
        self.loc_status.setStyleSheet("color: #9CA3AF; font-size: 11.5px;")
        v1.addWidget(self.loc_status)
        v1.addStretch(1)
        tabs.addTab(t_loc, "موقعیت‌ها")

        # Tab 2: Protocol & Transport Filter
        t_proto = QWidget()
        v2 = QVBoxLayout(t_proto)
        v2.setSpacing(10)
        self.proto_flow = JustifiedFlowLayout(h_spacing=8, v_spacing=8, justify=False)
        self.proto_buttons = {}
        for key_p, title_p in (
            ("ALL", "همه"),
            ("XHTTP", "XHTTP"),
            ("WS", "WS"),
            ("GRPC", "gRPC"),
            ("REALITY", "Reality"),
            ("TLS", "TLS"),
            ("TCP", "TCP"),
            ("VLESS", "VLESS"),
            ("VMESS", "VMess"),
            ("TROJAN", "Trojan"),
            ("SS", "SS"),
        ):
            btn_p = ActionPillButton(
                "spark" if key_p == self._active_proto else "check",
                title_p,
                variant="amber" if key_p == self._active_proto else "ghost",
            )
            btn_p.clicked.connect(lambda _c=False, k=key_p: self._on_proto_clicked(k))
            self.proto_buttons[key_p] = btn_p
            self.proto_flow.addWidget(btn_p)
        v2.addLayout(self.proto_flow)
        self.proto_status = QLabel(_rtl_mix(f"فیلتر فعال مخزن: {self._active_proto}"))
        self.proto_status.setStyleSheet("color: #34D399; font-size: 11.5px; font-weight: 600;")
        v2.addWidget(self.proto_status)
        v2.addStretch(1)
        tabs.addTab(t_proto, "پروتکل و ترنسپورت")

        # Tab 3: 4-Line Parallel Real Repo SpeedTest
        t_spd = QWidget()
        v3 = QVBoxLayout(t_spd)
        v3.setSpacing(8)
        top3 = QHBoxLayout()
        top3.setSpacing(8)
        self.btn_spd_start = ActionPillButton("spark", "شروع تست سرعت مخزن (۴ لاین)", variant="amber")
        self.btn_spd_stop = ActionPillButton("refresh", "توقف", variant="ghost")
        self.btn_spd_connect = ActionPillButton("check", "اتصال به ردیف انتخابی", variant="emerald")
        self.btn_spd_stop.setEnabled(False)
        top3.addWidget(self.btn_spd_start, 1)
        top3.addWidget(self.btn_spd_stop)
        top3.addWidget(self.btn_spd_connect)
        v3.addLayout(top3)

        self.spd_table = QTableWidget(0, 6)
        self.spd_table.setHorizontalHeaderLabels(["سرور", "کشور", "پروتکل", "پینگ", "↓ دانلود", "↑ آپلود"])
        self.spd_table.verticalHeader().setVisible(False)
        self.spd_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.spd_table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.spd_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        hh = self.spd_table.horizontalHeader()
        hh.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        for ci in (1, 2, 3, 4, 5):
            hh.setSectionResizeMode(ci, QHeaderView.ResizeMode.ResizeToContents)
        v3.addWidget(self.spd_table, 1)
        tabs.addTab(t_spd, "تست سرعت مخزن")

        lay.addWidget(tabs, 1)

        self.sync_locations(locations or [], selected_loc)
        self.sync_protocols(protocols or [], selected_proto)

        self.loc_combo.currentIndexChanged.connect(self._on_loc_changed)
        self.btn_refresh_repo.clicked.connect(self._on_refresh_clicked)
        self.btn_spd_start.clicked.connect(self._on_spd_start)
        self.btn_spd_stop.clicked.connect(lambda: self.repo_speedtest_stop_requested.emit())
        self.btn_spd_connect.clicked.connect(self._on_spd_connect)
        self.spd_table.cellDoubleClicked.connect(lambda _r, _c: self._on_spd_connect())
        self.repo_speed_row_ready.connect(self._append_spd_row_ui)
        self.repo_speed_finished.connect(self._on_spd_finished_ui)
        self.locations_synced.connect(self._on_locations_synced_ui)

    def _apply_win_dark_titlebar(self) -> None:
        if os.name != "nt":
            return
        try:
            import ctypes
            hwnd = int(self.winId())
            val = ctypes.c_int(1)
            dwm = ctypes.windll.dwmapi
            for attr in (20, 19):
                dwm.DwmSetWindowAttribute(hwnd, attr, ctypes.byref(val), ctypes.sizeof(val))
        except Exception:
            pass

    def sync_locations(self, locations: list, selected_code: str = "AUTO") -> None:
        self.loc_combo.blockSignals(True)
        self.loc_combo.clear()
        self.loc_combo.addItem(_rtl_mix("خودکار — سریع‌ترین کشور"), "AUTO")
        for loc in (locations or []):
            if isinstance(loc, dict):
                code = str(loc.get("code") or loc.get("country_code") or "").strip().upper()
                name = str(loc.get("name_fa") or loc.get("name") or code).strip()
                cnt = int(loc.get("count") or 0)
                if code and code != "AUTO":
                    self.loc_combo.addItem(_rtl_mix(f"{name} ({code}) — {cnt}"), code)
        idx = self.loc_combo.findData(str(selected_code or "AUTO").upper())
        self.loc_combo.setCurrentIndex(idx if idx >= 0 else 0)
        self.loc_combo.blockSignals(False)

    def sync_protocols(self, proto_items: list, active_key: str = "ALL") -> None:
        self._active_proto = str(active_key or "ALL").upper()
        cnt_map = {str(x.get("key") or "").upper(): int(x.get("count") or 0) for x in (proto_items or []) if isinstance(x, dict)}
        for k, btn in self.proto_buttons.items():
            base = "همه" if k == "ALL" else k
            c = cnt_map.get(k, 0)
            if hasattr(btn, "set_label_text"):
                btn.set_label_text(f"{base} ({c})" if c > 0 else base)
        self.proto_status.setText(_rtl_mix(f"فیلتر فعال مخزن: {self._active_proto}"))

    def _on_loc_changed(self, _idx: int) -> None:
        code = str(self.loc_combo.currentData() or "AUTO")
        self.location_selected.emit(code)
        self.loc_status.setText(_rtl_mix(f"کشور مقصد روی {code} تنظیم شد."))

    def _on_refresh_clicked(self) -> None:
        self.btn_refresh_repo.setEnabled(False)
        self.loc_status.setText(_rtl_mix("در حال بروزرسانی مخزن ابری از گیت‌هاب..."))
        self.repo_refresh_requested.emit()

    def _on_locations_synced_ui(self, locs: list, sel_loc: str, protos: list, sel_p: str) -> None:
        self.btn_refresh_repo.setEnabled(True)
        self.sync_locations(locs, sel_loc)
        self.sync_protocols(protos, sel_p)
        self.loc_status.setText(_rtl_mix("مخزن ابری با موفقیت بروزرسانی شد."))

    def _on_proto_clicked(self, key: str) -> None:
        self._active_proto = str(key or "ALL").upper()
        self.proto_status.setText(_rtl_mix(f"فیلتر فعال مخزن: {self._active_proto}"))
        self.protocol_filter_changed.emit(self._active_proto)

    def _on_spd_start(self) -> None:
        self.spd_table.setRowCount(0)
        self._repo_spd_rows = []
        self.btn_spd_start.setEnabled(False)
        self.btn_spd_stop.setEnabled(True)
        self.repo_speedtest_requested.emit()

    def _append_spd_row_ui(self, row: dict) -> None:
        from PySide6.QtWidgets import QTableWidgetItem
        if not isinstance(row, dict):
            return
        self._repo_spd_rows.append(row)
        r_idx = self.spd_table.rowCount()
        self.spd_table.insertRow(r_idx)
        vals = [
            str(row.get("name") or "Repo Node"),
            str(row.get("country_code") or "GL"),
            str(row.get("protocol") or "-"),
            f"{int(row.get('ping_ms') or 0)} ms",
            f"↓ {row.get('dl_kbps', 0)} KB/s",
            f"↑ {row.get('ul_kbps', 0)} KB/s",
        ]
        for ci, v in enumerate(vals):
            self.spd_table.setItem(r_idx, ci, QTableWidgetItem(v))

    def _on_spd_finished_ui(self, rows: list) -> None:
        self.btn_spd_start.setEnabled(True)
        self.btn_spd_stop.setEnabled(False)
        if isinstance(rows, list) and rows:
            self.spd_table.setRowCount(0)
            self._repo_spd_rows = []
            for r in rows:
                self._append_spd_row_ui(r)

    def _on_spd_connect(self) -> None:
        cur = self.spd_table.currentRow()
        if cur < 0 or cur >= len(self._repo_spd_rows):
            if self._repo_spd_rows:
                cur = 0
            else:
                return
        item = self._repo_spd_rows[cur]
        self.repo_speed_connect_requested.emit(str(item.get("uri") or ""), str(item.get("name") or ""))
        self.accept()


def _find_layout_owning_widget(root_layout, target_widget):
    if root_layout is None or target_widget is None:
        return None
    for i in range(root_layout.count()):
        it = root_layout.itemAt(i)
        if it is None:
            continue
        if it.widget() is target_widget:
            return root_layout
        sub = it.layout()
        if sub is not None:
            found = _find_layout_owning_widget(sub, target_widget)
            if found is not None:
                return found
    return None


def _attach_v170_home_hub(page) -> None:
    """
    Zero-bloat HomePage integration (ZERO extra vertical height):
      1) Adds a subtle inline E2E Ping button right inside the existing 'پینگ واقعی' telemetry card.
      2) Places a single compact 'مرکز مخزن و سرعت' pill button in the empty left half of Row 2
         of the existing bottom control NeuCard to launch the 3-tab HomeLocationHubDialog.
    """
    if hasattr(page, "btn_open_home_hub"):
        return
    from PySide6.QtWidgets import QHBoxLayout, QLabel, QVBoxLayout

    # 1. Embed subtle E2E Ping trigger inside the existing 'پینگ واقعی' CompactTelemetryCard
    ping_card = None
    cards = page.findChildren(CompactTelemetryCard)
    for c in cards:
        for lbl in c.findChildren(QLabel):
            t_low = (lbl.text() or "").lower()
            if "پینگ" in t_low or "ping" in t_low:
                ping_card = c
                break
        if ping_card is not None:
            break
    if ping_card is None and len(cards) >= 2:
        ping_card = cards[1]

    if ping_card is not None:
        page._e2e_ping_value_lbl = None
        for attr in ("value_lbl", "val_lbl", "lbl_value", "_value_label", "metric_lbl"):
            cand = getattr(ping_card, attr, None)
            if isinstance(cand, QLabel):
                page._e2e_ping_value_lbl = cand
                break
        if page._e2e_ping_value_lbl is None:
            for lbl in ping_card.findChildren(QLabel):
                if (lbl.text() or "").strip() in ("---", "--", "0 ms", "-"):
                    page._e2e_ping_value_lbl = lbl
                    break

        page.btn_home_e2e_ping = VectorIconButton("refresh", 24)
        page.btn_home_e2e_ping.setFixedSize(24, 24)
        page.btn_home_e2e_ping.setToolTip("تست پینگ واقعی تونل (E2E)")
        page.btn_home_e2e_ping.clicked.connect(lambda: page.home_e2e_ping_requested.emit())

        c_lay = ping_card.layout()
        placed_ping = False
        if c_lay is not None:
            for i in range(c_lay.count()):
                sub = c_lay.itemAt(i).layout()
                if isinstance(sub, QHBoxLayout):
                    sub.addWidget(page.btn_home_e2e_ping)
                    placed_ping = True
                    break
            if not placed_ping:
                c_lay.addWidget(page.btn_home_e2e_ping)
        page.home_e2e_ping_finished.connect(page._on_home_e2e_ping_ui)

    # 2. Place compact 'مرکز مخزن و سرعت' button in the empty left area of Row 2 of the existing control card
    page.btn_open_home_hub = ActionPillButton("spark", "مرکز مخزن و سرعت", variant="ghost")
    page.btn_open_home_hub.clicked.connect(lambda: page.open_home_hub_requested.emit())

    placed_hub = False
    toggles = page.findChildren(AnimatedToggleSwitch)
    if toggles:
        # Walk up from first toggle switch to its enclosing NeuCard
        cur = toggles[0].parentWidget()
        ctrl_card = None
        while cur is not None and cur is not page:
            if isinstance(cur, NeuCard):
                ctrl_card = cur
                break
            cur = cur.parentWidget()
        if ctrl_card is not None and isinstance(ctrl_card.layout(), QVBoxLayout):
            cv = ctrl_card.layout()
            # Row 2 (switches row) is the last QHBoxLayout inside the control card
            target_row = None
            for i in range(cv.count() - 1, -1, -1):
                sub = cv.itemAt(i).layout()
                if isinstance(sub, QHBoxLayout):
                    target_row = sub
                    break
            if target_row is not None:
                target_row.addWidget(page.btn_open_home_hub)
                placed_hub = True

    if not placed_hub:
        # Safe fallback: put beside the existing refresh button or in page layout
        for btn in page.findChildren(ActionPillButton):
            if "پینگ" in (btn.text() or ""):
                ow = _find_layout_owning_widget(page.layout(), btn)
                if isinstance(ow, QHBoxLayout):
                    ow.addWidget(page.btn_open_home_hub)
                    placed_hub = True
                    break
    if not placed_hub and page.layout() is not None:
        page.layout().addWidget(page.btn_open_home_hub)









class ProDnsScannerDialog(QDialog):
    """
    v1.8.0 Multi-Protocol DNS Scanner & Famous-Apps Domain Method Lab:
      - Built-in 50+ provider DB (AdGuard, Cloudflare, Google, Quad9, ControlD, Mullvad, Shecan, 403, Electro, RadarGame...)
      - Filter by Provider, Protocol (DoH/DoT/UDP/TCP), Category (Unfiltered/AdBlock/Family/Security/Gaming)
      - Bulk add custom DNS (text/.txt) at TOP of list
      - Live Auto-Sort during scan, Stop preserves partial results, Remove Broken, Clear All
      - Clickable Row Inspector (Blockade, NoLeak, Ping, Jitter, Loss%, Resolved IPs, Provider info)
      - Set Primary/Backup DNS, Direct Connect without method, Save as DNS Profile
      - Tab 2: Domain Method Lab (14 famous apps/sites -> per-app best method + overall best method + Telegram Xray notice)
    """

    scan_requested = Signal(dict)
    scan_stop_requested = Signal()
    scan_row_ready = Signal(dict)
    scan_progress = Signal(int, int)
    scan_finished = Signal(list)
    add_custom_requested = Signal(str, str)
    remove_broken_requested = Signal()
    clear_all_requested = Signal()
    apply_dns_pair_requested = Signal(str, str, bool)  # primary, backup, connect_direct
    save_dns_profile_requested = Signal(dict)
    method_lab_requested = Signal(str, list)
    method_lab_finished = Signal(dict)

    def __init__(self, parent=None, providers=None, initial_results=None):
        super().__init__(parent)
        self._apply_win_dark_titlebar()
        from PySide6.QtCore import Qt
        from PySide6.QtWidgets import (
            QAbstractItemView,
            QCheckBox,
            QComboBox,
            QFileDialog,
            QGridLayout,
            QHBoxLayout,
            QHeaderView,
            QInputDialog,
            QLabel,
            QLineEdit,
            QPlainTextEdit,
            QSpinBox,
            QTableWidget,
            QTableWidgetItem,
            QTabWidget,
            QVBoxLayout,
            QWidget,
        )
        self.setWindowTitle("اسکنر جامع DNS و آزمایشگاه متد دامنه‌ها (Alan-RIP-Dpi v1.8.0)")
        self.resize(920, 660)
        self._rows = list(initial_results or [])
        self._primary_dns = ""
        self._backup_dns = ""
        self._last_method_report = {}

        self.setStyleSheet("""
            QDialog { background: #0C1018; color: #E5E7EB; }
            QLabel { color: #CBD5E1; font-size: 11.5px; }
            QComboBox, QSpinBox, QLineEdit, QPlainTextEdit {
                background: rgba(16, 22, 34, 0.90); color: #F3F4F6;
                border: 1px solid rgba(255,255,255,0.13); border-radius: 8px; padding: 5px 8px;
            }
            QTableWidget {
                background: rgba(10, 14, 21, 0.90); color: #E5E7EB;
                border: 1px solid rgba(255,255,255,0.10); border-radius: 10px;
                gridline-color: rgba(255,255,255,0.05); font-size: 11px;
            }
            QHeaderView::section { background: #141B29; color: #F5D06B; border: none; padding: 5px; font-weight: 700; }
            QCheckBox { color: #E5E7EB; spacing: 7px; font-size: 11.5px; }
        """)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(14, 12, 14, 12)
        lay.setSpacing(8)

        tabs = QTabWidget(self)
        self.dns_tabs = tabs
        tabs.setDocumentMode(True)
        tabs.tabBar().setExpanding(True)

        # ---- TAB 1: Multi-Protocol DNS Scanner ----
        t1 = QWidget()
        v1 = QVBoxLayout(t1)
        v1.setSpacing(8)

        fg = QGridLayout()
        fg.setHorizontalSpacing(8)
        fg.setVerticalSpacing(6)

        self.prov_combo = QComboBox()
        self.prov_combo.addItem("همه ارائه‌دهندگان (ALL)", "ALL")
        for p in (providers or ["Custom", "AdGuard", "Cloudflare", "Google", "Quad9", "ControlD", "Mullvad", "NextDNS", "OpenDNS", "CleanBrowsing", "Shecan", "403.online", "Electro", "RadarGame"]):
            self.prov_combo.addItem(str(p), str(p))

        self.proto_combo = QComboBox()
        for k in ("ALL", "DoH", "DoT", "UDP", "TCP"):
            self.proto_combo.addItem(k, k)

        self.cat_combo = QComboBox()
        for k in ("ALL", "Unfiltered", "AdBlock", "Family", "Security", "Gaming/Iran"):
            self.cat_combo.addItem(k, k)

        self.domain_edit = QLineEdit("youtube.com")
        self.domain_edit.setLayoutDirection(Qt.LayoutDirection.LeftToRight)
        self.spin_workers = QSpinBox(); self.spin_workers.setRange(1, 24); self.spin_workers.setValue(10)
        self.spin_timeout = QSpinBox(); self.spin_timeout.setRange(600, 6000); self.spin_timeout.setSingleStep(200); self.spin_timeout.setSuffix(" ms"); self.spin_timeout.setValue(2500)
        self.spin_probes = QSpinBox(); self.spin_probes.setRange(1, 5); self.spin_probes.setValue(2)
        self.chk_flow = QCheckBox(_rtl_mix("تست دیتافلو TCP:443"))
        self.chk_flow.setChecked(True)
        self.chk_autosort = QCheckBox(_rtl_mix("مرتب‌سازی خودکار زنده"))
        self.chk_autosort.setChecked(True)

        fg.addWidget(QLabel(_rtl_mix("ارائه‌دهنده:")), 0, 0); fg.addWidget(self.prov_combo, 0, 1)
        fg.addWidget(QLabel(_rtl_mix("پروتکل:")), 0, 2); fg.addWidget(self.proto_combo, 0, 3)
        fg.addWidget(QLabel(_rtl_mix("نوع فیلتر:")), 0, 4); fg.addWidget(self.cat_combo, 0, 5)
        fg.addWidget(QLabel(_rtl_mix("دامنه تست:")), 1, 0); fg.addWidget(self.domain_edit, 1, 1)
        fg.addWidget(QLabel("W / ms / P:"), 1, 2)
        tp_row = QHBoxLayout(); tp_row.setSpacing(4); tp_row.addWidget(self.spin_workers); tp_row.addWidget(self.spin_timeout); tp_row.addWidget(self.spin_probes)
        fg.addLayout(tp_row, 1, 3)
        fg.addWidget(self.chk_flow, 1, 4); fg.addWidget(self.chk_autosort, 1, 5)
        v1.addLayout(fg)

        # Toolbar
        tb = QHBoxLayout()
        tb.setSpacing(6)
        self.btn_scan = ActionPillButton("spark", "اسکن تب فعلی", variant="amber")
        self.btn_stop = ActionPillButton("refresh", "توقف (حفظ نتایج)", variant="ghost")
        self.btn_add_dns = ActionPillButton("check", "+ افزودن DNS / فایل", variant="ghost")
        self.btn_del_bad = ActionPillButton("refresh", "حذف خراب‌ها", variant="ghost")
        self.btn_del_all = ActionPillButton("refresh", "حذف همه", variant="ghost")
        self.btn_send_lab = ActionPillButton("spark", "ارسال به آزمایشگاه متد ->", variant="emerald")
        self.btn_stop.setEnabled(False)
        for b in (self.btn_scan, self.btn_stop, self.btn_add_dns, self.btn_del_bad, self.btn_del_all, self.btn_send_lab):
            tb.addWidget(b)
        v1.addLayout(tb)

        self.status_lbl = QLabel(_rtl_mix("روی هر نتیجه کلیک کنید تا جزئیات کامل Blockade / NoLeak / IPها نمایش داده شود."))
        self.status_lbl.setStyleSheet("color: #34D399; font-weight: 600;")
        v1.addWidget(self.status_lbl)

        self.table = QTableWidget(0, 8)
        self.table.setHorizontalHeaderLabels(["نام / ارائه‌دهنده", "پروتکل", "نوع", "آدرس DNS", "پینگ", "جیتر", "Loss", "وضعیت (NoLeak/Flow)"])
        self.table.setSortingEnabled(False)
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        hh = self.table.horizontalHeader()
        hh.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        hh.setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        hh.setSectionResizeMode(7, QHeaderView.ResizeMode.ResizeToContents)
        v1.addWidget(self.table, 1)

        # Row Inspector + Primary/Backup + Direct Connect + Save Profile
        self.inspector_lbl = QLabel(_rtl_mix("جزئیات DNS انتخابی: —"))
        self.inspector_lbl.setWordWrap(True)
        self.inspector_lbl.setStyleSheet(
            "background: rgba(15,22,36,0.80); border: 1px solid rgba(245,208,107,0.28); "
            "border-radius: 9px; padding: 7px 10px; color: #E2E8F0; font-size: 11px;"
        )
        v1.addWidget(self.inspector_lbl)

        act_row = QHBoxLayout()
        act_row.setSpacing(6)
        self.btn_set_primary = ActionPillButton("check", "انتخاب به‌عنوان اصلی", variant="emerald")
        self.btn_set_backup = ActionPillButton("check", "انتخاب به‌عنوان رزرو", variant="ghost")
        self.btn_connect_direct = ActionPillButton("spark", "اتصال مستقیم (بدون متد)", variant="amber")
        self.btn_save_profile = ActionPillButton("check", "ذخیره در تب DNS کانفیگ‌ها", variant="ghost")
        for b in (self.btn_set_primary, self.btn_set_backup, self.btn_connect_direct, self.btn_save_profile):
            act_row.addWidget(b, 1)
        v1.addLayout(act_row)
        tabs.addTab(t1, "اسکنر چندپروتکلی DNS")

        # ---- TAB 2: Domain List Method Lab ----
        t2 = QWidget()
        v2 = QVBoxLayout(t2)
        v2.setSpacing(8)
        self.lab_dns_edit = QLineEdit("https://1.1.1.1/dns-query")
        self.lab_dns_edit.setLayoutDirection(Qt.LayoutDirection.LeftToRight)
        top2 = QHBoxLayout()
        top2.addWidget(QLabel(_rtl_mix("سرور DNS هدف:")))
        top2.addWidget(self.lab_dns_edit, 1)
        self.btn_run_method_lab = ActionPillButton("spark", "تست متدها روی اپ‌های انتخابی", variant="amber")
        top2.addWidget(self.btn_run_method_lab)
        v2.addLayout(top2)

        from alan_dpi.engine.dns_lab import APP_DOMAIN_CATALOG
        app_grid = QGridLayout()
        app_grid.setSpacing(6)
        self.app_checks = {}
        defaults_on = {"youtube", "instagram", "twitter_x", "discord", "chatgpt"}
        for idx, (ak, meta) in enumerate(APP_DOMAIN_CATALOG.items()):
            cb = QCheckBox(str(meta["label"]))
            cb.setChecked(ak in defaults_on)
            self.app_checks[ak] = cb
            app_grid.addWidget(cb, idx // 4, idx % 4)
        v2.addLayout(app_grid)

        self.overall_best_lbl = QLabel(_rtl_mix("نتیجه کلی بهترین متد: پس از اجرا نمایش داده می‌شود"))
        self.overall_best_lbl.setStyleSheet(
            "color: #F5D06B; font-weight: 800; font-size: 12px; padding: 7px 10px; "
            "background: rgba(245,208,107,0.12); border: 1px solid rgba(245,208,107,0.40); border-radius: 9px;"
        )
        v2.addWidget(self.overall_best_lbl)

        self.lab_table = QTableWidget(0, 5)
        self.lab_table.setHorizontalHeaderLabels(["اپ / سایت", "دامنه", "IP ریزالوشده", "بهترین متد", "پینگ (ms)"])
        self.lab_table.verticalHeader().setVisible(False)
        self.lab_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        v2.addWidget(self.lab_table, 1)

        self.btn_save_lab_winner = ActionPillButton("check", "ذخیره DNS + بهترین متد در تب DNS کانفیگ‌ها", variant="emerald")
        v2.addWidget(self.btn_save_lab_winner)
        tabs.addTab(t2, "آزمایشگاه متد اپ‌ها و سایت‌ها")

        lay.addWidget(tabs, 1)

        # Wire events
        self.btn_scan.clicked.connect(self._on_scan_clicked)
        self.btn_stop.clicked.connect(lambda: self.scan_stop_requested.emit())
        self.btn_add_dns.clicked.connect(self._on_add_custom_clicked)
        self.btn_del_bad.clicked.connect(self._on_del_bad_clicked)
        self.btn_del_all.clicked.connect(self._on_del_all_clicked)
        self.btn_send_lab.clicked.connect(self._on_send_to_method_lab)
        self.table.itemSelectionChanged.connect(self._update_inspector)
        self.btn_set_primary.clicked.connect(self._on_set_primary)
        self.btn_set_backup.clicked.connect(self._on_set_backup)
        self.btn_connect_direct.clicked.connect(self._on_connect_direct)
        self.btn_save_profile.clicked.connect(self._on_save_profile)
        self.btn_run_method_lab.clicked.connect(self._on_run_method_lab)
        self.btn_save_lab_winner.clicked.connect(self._on_save_lab_winner)

        self.scan_row_ready.connect(self._on_row_ready_ui)
        self.scan_progress.connect(lambda d, t: self.status_lbl.setText(_rtl_mix(f"اسکن DNS: {d} از {t} | سالم: {sum(1 for r in self._rows if r.get('ok'))}")))
        self.scan_finished.connect(self._on_scan_finished_ui)
        self.method_lab_finished.connect(self._on_method_lab_finished_ui)

        if self._rows:
            self._rerender_table()

    def _apply_win_dark_titlebar(self) -> None:
        if os.name != "nt":
            return
        try:
            import ctypes
            hwnd = int(self.winId())
            val = ctypes.c_int(1)
            for attr in (20, 19):
                ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, attr, ctypes.byref(val), ctypes.sizeof(val))
        except Exception:
            pass

    def _selected_row(self):
        idx = self.table.currentRow()
        if 0 <= idx < len(self._rows):
            return self._rows[idx]
        return self._rows[0] if self._rows else None

    def _sort_rows_inplace(self):
        self._rows.sort(
            key=lambda r: (
                0 if (r.get("ok") and r.get("no_leak") and r.get("flow_ok")) else (1 if (r.get("ok") and r.get("no_leak")) else (2 if r.get("ok") else 3)),
                r.get("loss_pct", 100),
                r.get("ping_ms", 9999) if int(r.get("ping_ms", -1)) > 0 else 9999,
            )
        )

    def _rerender_table(self):
        from PySide6.QtWidgets import QTableWidgetItem
        self.table.setRowCount(0)
        for row in self._rows:
            r = self.table.rowCount()
            self.table.insertRow(r)
            vals = [
                f"{row.get('name') or row.get('provider','')}",
                f"{row.get('protocol','')} ({row.get('ip_ver','')})",
                str(row.get("category") or ""),
                str(row.get("address") or ""),
                f"{row.get('ping_ms')} ms" if int(row.get("ping_ms", -1)) > 0 else "—",
                f"±{row.get('jitter_ms',0)} ms",
                f"{row.get('loss_pct',100)}%",
                str(row.get("blockade_status") or row.get("error") or ""),
            ]
            for ci, v in enumerate(vals):
                self.table.setItem(r, ci, QTableWidgetItem(v))

    def _on_scan_clicked(self):
        self._rows = []
        self.table.setRowCount(0)
        self.btn_scan.setEnabled(False)
        self.btn_stop.setEnabled(True)
        opts = {
            "provider": str(self.prov_combo.currentData() or "ALL"),
            "protocol": str(self.proto_combo.currentData() or "ALL"),
            "category": str(self.cat_combo.currentData() or "ALL"),
            "test_domain": self.domain_edit.text().strip() or "youtube.com",
            "workers": int(self.spin_workers.value()),
            "timeout_ms": int(self.spin_timeout.value()),
            "probes": int(self.spin_probes.value()),
            "check_flow": bool(self.chk_flow.isChecked()),
        }
        self.scan_requested.emit(opts)

    def _on_row_ready_ui(self, row: dict):
        self._rows.append(row)
        if self.chk_autosort.isChecked():
            self._sort_rows_inplace()
        self._rerender_table()

    def _on_scan_finished_ui(self, rows: list):
        self.btn_scan.setEnabled(True)
        self.btn_stop.setEnabled(False)
        if isinstance(rows, list) and rows:
            self._rows = list(rows)
            self._sort_rows_inplace()
            self._rerender_table()
        ok_cnt = sum(1 for r in self._rows if r.get("ok") and r.get("no_leak"))
        self.status_lbl.setText(_rtl_mix(f"پایان اسکن — {ok_cnt} سرور DNS تمیز از {len(self._rows)} نتیجه ذخیره شد."))

    def _on_add_custom_clicked(self):
        from PySide6.QtWidgets import QInputDialog
        txt, ok = QInputDialog.getMultiLineText(
            self, "افزودن DNS سفارشی (جدیدها بالای لیست اضافه می‌شوند)",
            "هر خط یک آدرس (https:// / tls:// / udp:// / tcp:// یا IP خام IPv4/IPv6):",
        )
        if ok and txt.strip():
            proto = str(self.proto_combo.currentData() or "DoH")
            if proto == "ALL":
                proto = "DoH"
            self.add_custom_requested.emit(txt.strip(), proto)
            self.status_lbl.setText(_rtl_mix("سرور(های) DNS جدید به بالای لیست اضافه شدند."))

    def _on_del_bad_clicked(self):
        self._rows = [r for r in self._rows if r.get("ok") and not r.get("poisoned")]
        self._rerender_table()
        self.remove_broken_requested.emit()
        self.status_lbl.setText(_rtl_mix(f"سرورهای خراب و مسموم حذف شدند ({len(self._rows)} سرور باقی ماند)."))

    def _on_del_all_clicked(self):
        self._rows = []
        self.table.setRowCount(0)
        self.clear_all_requested.emit()
        self.status_lbl.setText(_rtl_mix("تمام نتایج اسکن DNS پاک شد."))

    def _update_inspector(self):
        row = self._selected_row()
        if not row:
            return
        ips_s = ", ".join(row.get("resolved_ips") or []) or "—"
        self.inspector_lbl.setText(_rtl_mix(
            f"ارائه‌دهنده: {row.get('provider','-')} | پروتکل: {row.get('protocol','-')} ({row.get('ip_ver','-')}) | "
            f"دسته: {row.get('category','-')} | پینگ: {row.get('ping_ms','-')}ms | جیتر: ±{row.get('jitter_ms',0)}ms | "
            f"Loss: {row.get('loss_pct',0)}% | Blockade/NoLeak: {row.get('blockade_status','-')} | "
            f"IPs: {ips_s} | Bootstrap: {row.get('bootstrap') or '-'}"
        ))

    def _on_set_primary(self):
        row = self._selected_row()
        if not row:
            return
        self._primary_dns = str(row.get("address") or "")
        self.apply_dns_pair_requested.emit(self._primary_dns, self._backup_dns, False)
        self.status_lbl.setText(_rtl_mix(f"DNS اصلی ذخیره شد: {self._primary_dns}"))

    def _on_set_backup(self):
        row = self._selected_row()
        if not row:
            return
        self._backup_dns = str(row.get("address") or "")
        self.apply_dns_pair_requested.emit(self._primary_dns, self._backup_dns, False)
        self.status_lbl.setText(_rtl_mix(f"DNS رزرو ذخیره شد: {self._backup_dns}"))

    def _on_connect_direct(self):
        row = self._selected_row()
        if not row:
            return
        addr = str(row.get("address") or "")
        self.apply_dns_pair_requested.emit(addr, self._backup_dns, True)
        self.status_lbl.setText(_rtl_mix(f"در حال اتصال مستقیم با DNS: {addr}"))

    def _on_save_profile(self):
        from PySide6.QtWidgets import QInputDialog
        row = self._selected_row()
        if not row:
            return
        nm, ok = QInputDialog.getText(self, "ذخیره پروفایل DNS", "نام دلخواه پروفایل:", text=str(row.get("name") or "My Direct DNS"))
        if ok and nm.strip():
            self.save_dns_profile_requested.emit({
                "name": nm.strip(),
                "primary_dns": str(row.get("address") or ""),
                "backup_dns": self._backup_dns,
                "protocol": str(row.get("protocol") or "DoH"),
                "provider": str(row.get("provider") or "Custom"),
                "category": str(row.get("category") or "Unfiltered"),
                "vector_id": "",
                "last_ping_ms": int(row.get("ping_ms") or 0),
            })
            self.status_lbl.setText(_rtl_mix(f"پروفایل «{nm.strip()}» در تب DNS کانفیگ‌ها ذخیره شد."))

    def _on_send_to_method_lab(self):
        row = self._selected_row()
        if row and row.get("address"):
            self.lab_dns_edit.setText(str(row.get("address")))
        self.dns_tabs.setCurrentIndex(1)

    def _on_run_method_lab(self):
        selected = [k for k, cb in self.app_checks.items() if cb.isChecked()]
        if not selected:
            selected = ["youtube", "instagram", "twitter_x"]
        self.btn_run_method_lab.setEnabled(False)
        self.overall_best_lbl.setText(_rtl_mix("در حال تست متدها روی دامنه‌های انتخابی..."))
        self.method_lab_requested.emit(self.lab_dns_edit.text().strip(), selected)

    def _on_method_lab_finished_ui(self, rep: dict):
        from PySide6.QtWidgets import QTableWidgetItem
        self.btn_run_method_lab.setEnabled(True)
        self._last_method_report = dict(rep or {})
        best_v = str(rep.get("overall_best_vector") or "بدون متد (Direct)")
        tg_note = " | نکته: تلگرام از طریق کانفیگ Xray روت می‌شود." if rep.get("needs_telegram_xray_fallback") else ""
        self.overall_best_lbl.setText(_rtl_mix(f"بهترین متد کلی برای کل اپ‌های انتخابی: {best_v}{tg_note}"))
        self.lab_table.setRowCount(0)
        for _ak, item in (rep.get("per_app") or {}).items():
            r = self.lab_table.rowCount()
            self.lab_table.insertRow(r)
            vals = [
                str(item.get("label") or ""),
                str(item.get("domain") or ""),
                str(item.get("resolved_ip") or "—"),
                str(item.get("best_vector") or ("Xray Fallback" if not item.get("direct_compatible", True) else "—")),
                f"{item.get('best_ms')} ms" if int(item.get("best_ms", -1)) > 0 else "—",
            ]
            for ci, v in enumerate(vals):
                self.lab_table.setItem(r, ci, QTableWidgetItem(v))

    def _on_save_lab_winner(self):
        from PySide6.QtWidgets import QInputDialog
        rep = self._last_method_report or {}
        best_v = str(rep.get("overall_best_vector") or "")
        addr = self.lab_dns_edit.text().strip()
        if not addr:
            return
        nm, ok = QInputDialog.getText(self, "ذخیره DNS + متد برنده", "نام پروفایل:", text=f"DNS+{best_v or 'Direct'}")
        if ok and nm.strip():
            self.save_dns_profile_requested.emit({
                "name": nm.strip(),
                "primary_dns": addr,
                "backup_dns": self._backup_dns,
                "vector_id": best_v,
                "use_direct_anti_dpi": bool(best_v),
                "app_report": rep.get("per_app") or {},
            })
            self.overall_best_lbl.setText(_rtl_mix(f"پروفایل «{nm.strip()}» با متد {best_v or 'Direct'} ذخیره شد."))


class SavedDnsProfilesDialog(QDialog):
    """Saved DNS Profiles manager inside ConfigsPage (name, primary/backup DNS, bound VEC method, live probe & connect)."""

    connect_dns_profile_requested = Signal(dict)
    save_dns_profile_requested = Signal(dict)
    delete_dns_profile_requested = Signal(str)

    def __init__(self, parent=None, profiles=None):
        super().__init__(parent)
        self._apply_win_dark_titlebar()
        from PySide6.QtWidgets import (
            QAbstractItemView,
            QHBoxLayout,
            QHeaderView,
            QInputDialog,
            QLabel,
            QTableWidget,
            QTableWidgetItem,
            QVBoxLayout,
        )
        self.setWindowTitle("پروفایل‌های ذخیره شده DNS (Configs -> DNS)")
        self.resize(740, 430)
        self._profiles = list(profiles or [])
        self.setStyleSheet("""
            QDialog { background: #0C1018; color: #E5E7EB; }
            QLabel { color: #CBD5E1; font-size: 11.5px; }
            QTableWidget {
                background: rgba(10, 14, 21, 0.90); color: #E5E7EB;
                border: 1px solid rgba(255,255,255,0.10); border-radius: 10px; font-size: 11.5px;
            }
            QHeaderView::section { background: #141B29; color: #F5D06B; border: none; padding: 6px; font-weight: 700; }
        """)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(14, 12, 14, 12)
        lay.setSpacing(8)
        hdr = QLabel(_rtl_mix("مدیریت پروفایل‌های DNS ذخیره شده — انتخاب، اتصال مستقیم و بررسی گزارش متد"))
        hdr.setStyleSheet("color: #F5D06B; font-size: 13.5px; font-weight: 800;")
        lay.addWidget(hdr)

        tb = QHBoxLayout(); tb.setSpacing(8)
        self.btn_add = ActionPillButton("check", "+ افزودن پروفایل DNS", variant="ghost")
        self.btn_connect = ActionPillButton("spark", "اتصال با پروفایل انتخابی", variant="emerald")
        self.btn_delete = ActionPillButton("refresh", "حذف انتخابی", variant="ghost")
        tb.addWidget(self.btn_add); tb.addWidget(self.btn_connect, 1); tb.addWidget(self.btn_delete)
        lay.addLayout(tb)

        self.table = QTableWidget(0, 5)
        self.table.setHorizontalHeaderLabels(["نام پروفایل", "DNS اصلی", "DNS رزرو", "متد VEC", "پینگ"])
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        lay.addWidget(self.table, 1)

        self.btn_add.clicked.connect(self._on_add)
        self.btn_connect.clicked.connect(self._on_connect)
        self.btn_delete.clicked.connect(self._on_delete)
        self.table.cellDoubleClicked.connect(lambda _r, _c: self._on_connect())
        self.populate(self._profiles)

    def _apply_win_dark_titlebar(self) -> None:
        if os.name != "nt":
            return
        try:
            import ctypes
            hwnd = int(self.winId())
            val = ctypes.c_int(1)
            for attr in (20, 19):
                ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, attr, ctypes.byref(val), ctypes.sizeof(val))
        except Exception:
            pass

    def populate(self, profiles: list):
        from PySide6.QtWidgets import QTableWidgetItem
        self._profiles = list(profiles or [])
        self.table.setRowCount(0)
        for p in self._profiles:
            r = self.table.rowCount()
            self.table.insertRow(r)
            vals = [
                str(p.get("name") or ""),
                str(p.get("primary_dns") or ""),
                str(p.get("backup_dns") or "—"),
                str(p.get("vector_id") or "Direct"),
                f"{p.get('last_ping_ms')} ms" if int(p.get("last_ping_ms") or 0) > 0 else "—",
            ]
            for ci, v in enumerate(vals):
                self.table.setItem(r, ci, QTableWidgetItem(v))

    def _on_add(self):
        from PySide6.QtWidgets import QInputDialog
        nm, ok1 = QInputDialog.getText(self, "پروفایل جدید DNS", "نام پروفایل:")
        if not ok1 or not nm.strip():
            return
        dns_u, ok2 = QInputDialog.getText(self, "آدرس DNS اصلی", "آدرس (https:// / tls:// / udp:// / tcp://):", text="https://1.1.1.1/dns-query")
        if not ok2 or not dns_u.strip():
            return
        rec = {"name": nm.strip(), "primary_dns": dns_u.strip(), "backup_dns": "", "vector_id": ""}
        self.save_dns_profile_requested.emit(rec)
        self._profiles.insert(0, rec)
        self.populate(self._profiles)

    def _on_connect(self):
        idx = self.table.currentRow()
        if idx < 0 and self._profiles:
            idx = 0
        if 0 <= idx < len(self._profiles):
            self.connect_dns_profile_requested.emit(self._profiles[idx])
            self.accept()

    def _on_delete(self):
        idx = self.table.currentRow()
        if 0 <= idx < len(self._profiles):
            uid = str(self._profiles[idx].get("uid") or "")
            if uid:
                self.delete_dns_profile_requested.emit(uid)
            self._profiles.pop(idx)
            self.populate(self._profiles)


class UniversalIpScannerDialog(QDialog):
    """
    v1.8.0 3-Stage Pro Clean IP Scanner Dialog:
      - Auto-loaded repo `subnets.txt` (20 groups incl. IPv6, 18 Akamai, 30 Arvan, 6 IR DCs)
      - Unlimited candidates (0 = unlimited) & unlimited ports/ranges
      - Optional Resolve Domains (IPv4 + IPv6), Stage 2 (Cert/Colo/WS with auto CDN compat guard), Stage 3 (DL/UL)
      - Optional FinalMask (OFF by default), Gentle Mode, Live Auto-Sort, Stop preserves partial results
      - Deep TLS/Cert/Header Row Inspector + Export (.txt/.csv/Inline/Comma) + persistent scanner_prefs.json
    """

    subnets_sync_requested = Signal(str)
    subnets_sync_finished = Signal(bool, str, list)
    scan_start_requested = Signal(dict)
    scan_stop_requested = Signal()
    scan_row_ready = Signal(dict)
    scan_progress = Signal(int, int)
    scan_finished = Signal(list)
    clone_ip_requested = Signal(str, int, str)

    def __init__(self, parent=None, datacenters=None, subnets_url: str = "", saved_prefs: dict = None):
        super().__init__(parent)
        self._apply_win_dark_titlebar()
        from PySide6.QtCore import Qt
        from PySide6.QtWidgets import (
            QAbstractItemView,
            QApplication,
            QCheckBox,
            QComboBox,
            QFileDialog,
            QGridLayout,
            QHBoxLayout,
            QHeaderView,
            QLabel,
            QLineEdit,
            QPlainTextEdit,
            QSpinBox,
            QTableWidget,
            QTableWidgetItem,
            QVBoxLayout,
        )
        self.setWindowTitle("اسکنر ۳مرحله‌ای IP تمیز و دیتاسنترها (Alan-RIP-Dpi v1.8.0)")
        self.resize(960, 700)
        self._file_paths = []
        self._rows = []
        prefs = dict(saved_prefs or {})

        self.setStyleSheet("""
            QDialog { background: #0C1018; color: #E5E7EB; }
            QLabel { color: #CBD5E1; font-size: 11.5px; }
            QComboBox, QSpinBox, QLineEdit, QPlainTextEdit {
                background: rgba(16, 22, 34, 0.92); color: #F3F4F6;
                border: 1px solid rgba(255,255,255,0.13); border-radius: 8px; padding: 5px 8px;
            }
            QTableWidget {
                background: rgba(10, 14, 21, 0.90); color: #E5E7EB;
                border: 1px solid rgba(255,255,255,0.10); border-radius: 10px; font-size: 11px;
            }
            QHeaderView::section { background: #141B29; color: #F5D06B; border: none; padding: 5px; font-weight: 700; }
            QCheckBox { color: #E5E7EB; spacing: 7px; font-size: 11.5px; }
        """)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(14, 12, 14, 12)
        lay.setSpacing(8)

        hdr = QLabel(_rtl_mix("اسکنر ۳مرحله‌ای IP (بارگذاری خودکار subnets.txt + سازگاری خودکار CDN + IPv4/IPv6 + تست سرعت)"))
        hdr.setStyleSheet("color: #F5D06B; font-size: 13.5px; font-weight: 800;")
        lay.addWidget(hdr)

        grid = QGridLayout()
        grid.setHorizontalSpacing(8)
        grid.setVerticalSpacing(6)

        self.dc_combo = QComboBox()
        self.populate_datacenters(datacenters or [])
        self.subnets_url_edit = QLineEdit(subnets_url or "https://raw.githubusercontent.com/DrAlanK/Alan-RIP-Dpi-Windows/refs/heads/main/subnets.txt")
        self.subnets_url_edit.setLayoutDirection(Qt.LayoutDirection.LeftToRight)
        self.btn_sync_subnets = ActionPillButton("refresh", "آپدیت آنلاین subnets.txt", variant="ghost")
        self.btn_add_file = ActionPillButton("spark", "فایل .txt/.csv", variant="ghost")

        grid.addWidget(QLabel(_rtl_mix("دیتاسنتر (خودکار از ریپو):")), 0, 0); grid.addWidget(self.dc_combo, 0, 1)
        grid.addWidget(self.btn_sync_subnets, 0, 2); grid.addWidget(self.btn_add_file, 0, 3)

        self.target_text = QPlainTextEdit()
        self.target_text.setLayoutDirection(Qt.LayoutDirection.LeftToRight)
        self.target_text.setFixedHeight(54)
        self.target_text.setPlaceholderText("IPv4 / IPv6 / CIDR / start-end / Domain (empty = scan selected Datacenter above)")
        grid.addWidget(QLabel(_rtl_mix("ورودی دلخواه:")), 1, 0); grid.addWidget(self.target_text, 1, 1, 1, 3)

        self.port_preset_combo = QComboBox()
        for k, v in (
            ("HTTPS (443)", "443"),
            ("CDN TLS (6 Ports)", "443,2053,2083,2087,2096,8443"),
            ("CDN HTTP (7 Ports)", "80,8080,8880,2052,2082,2086,2095"),
            ("All Common CDN (13 Ports)", "443,8443,2053,2083,2087,2096,80,8080,8880,2052,2082,2086,2095"),
        ):
            self.port_preset_combo.addItem(k, v)
        self.ports_edit = QLineEdit(str(prefs.get("ports_spec") or "443"))
        self.ports_edit.setLayoutDirection(Qt.LayoutDirection.LeftToRight)
        self.sni_edit = QLineEdit(str(prefs.get("sni_override") or ""))
        self.sni_edit.setLayoutDirection(Qt.LayoutDirection.LeftToRight)
        self.sni_edit.setPlaceholderText("Optional SNI / Host")

        grid.addWidget(QLabel(_rtl_mix("پریست پورت:")), 2, 0); grid.addWidget(self.port_preset_combo, 2, 1)
        grid.addWidget(QLabel(_rtl_mix("پورت‌ها (نامحدود/رنج):")), 2, 2); grid.addWidget(self.ports_edit, 2, 3)

        # Stage 2/3 & Resolution toggles
        self.chk_resolve_dom = QCheckBox(_rtl_mix("ریزالو دامنه (IPv4 + IPv6)")); self.chk_resolve_dom.setChecked(bool(prefs.get("resolve_domains", True)))
        self.chk_cert = QCheckBox(_rtl_mix("تطبیق گواهی SNI")); self.chk_cert.setChecked(bool(prefs.get("check_cert", False)))
        self.chk_colo = QCheckBox(_rtl_mix("شرط Colo (فقط کلادفلر)")); self.chk_colo.setChecked(bool(prefs.get("require_colo", False)))
        self.chk_ws = QCheckBox(_rtl_mix("تست WebSocket")); self.chk_ws.setChecked(bool(prefs.get("require_ws", False)))
        self.chk_stage3 = QCheckBox(_rtl_mix("مرحله ۳: تست سرعت ↓DL/↑UL")); self.chk_stage3.setChecked(bool(prefs.get("stage3_speed", False)))
        self.gentle_chk = QCheckBox(_rtl_mix("Gentle Mode (ضدبلاک ISP)")); self.gentle_chk.setChecked(bool(prefs.get("gentle_mode", False)))
        self.chk_autosort = QCheckBox(_rtl_mix("مرتب‌سازی زنده")); self.chk_autosort.setChecked(True)

        grid.addWidget(QLabel(_rtl_mix("SNI / Host:")), 3, 0); grid.addWidget(self.sni_edit, 3, 1)
        grid.addWidget(self.chk_resolve_dom, 3, 2); grid.addWidget(self.gentle_chk, 3, 3)

        st_row = QHBoxLayout(); st_row.setSpacing(10)
        for cb in (self.chk_cert, self.chk_colo, self.chk_ws, self.chk_stage3, self.chk_autosort):
            st_row.addWidget(cb)
        grid.addLayout(st_row, 4, 0, 1, 4)

        self.spin_workers = QSpinBox(); self.spin_workers.setRange(1, 48); self.spin_workers.setValue(int(prefs.get("workers") or 16))
        self.spin_timeout = QSpinBox(); self.spin_timeout.setRange(500, 6000); self.spin_timeout.setSingleStep(100); self.spin_timeout.setSuffix(" ms"); self.spin_timeout.setValue(int(prefs.get("timeout_ms") or 1500))
        self.spin_probes = QSpinBox(); self.spin_probes.setRange(1, 5); self.spin_probes.setValue(int(prefs.get("probes_per_ip") or 2))
        self.spin_delay = QSpinBox(); self.spin_delay.setRange(0, 2000); self.spin_delay.setSingleStep(50); self.spin_delay.setSuffix(" ms"); self.spin_delay.setValue(int(prefs.get("delay_ms") or 0))
        self.spin_max_ips = QSpinBox(); self.spin_max_ips.setRange(0, 5000); self.spin_max_ips.setSpecialValueText("نامحدود"); self.spin_max_ips.setValue(int(prefs.get("max_ips") or 0))
        self.spin_dl_kb = QSpinBox(); self.spin_dl_kb.setRange(16, 16384); self.spin_dl_kb.setSuffix(" KB"); self.spin_dl_kb.setValue(int(prefs.get("max_dl_kb") or 256))
        self.spin_ul_kb = QSpinBox(); self.spin_ul_kb.setRange(0, 8192); self.spin_ul_kb.setSuffix(" KB"); self.spin_ul_kb.setValue(int(prefs.get("max_ul_kb") or 64))

        tune_row = QHBoxLayout(); tune_row.setSpacing(6)
        for lbl_t, wt in (("W:", self.spin_workers), ("TO:", self.spin_timeout), ("P:", self.spin_probes), ("Delay:", self.spin_delay), ("سقف IP:", self.spin_max_ips), ("DL:", self.spin_dl_kb), ("UL:", self.spin_ul_kb)):
            tune_row.addWidget(QLabel(lbl_t)); tune_row.addWidget(wt)
        grid.addLayout(tune_row, 5, 0, 1, 4)
        lay.addLayout(grid)

        ctrl_row = QHBoxLayout(); ctrl_row.setSpacing(6)
        self.btn_start = ActionPillButton("spark", "شروع اسکن ۳مرحله‌ای", variant="amber")
        self.btn_stop = ActionPillButton("refresh", "توقف (حفظ نتایج)", variant="ghost")
        self.btn_clone = ActionPillButton("check", "کلون روی کانفیگ فعال", variant="emerald")
        self.btn_export_txt = ActionPillButton("check", "خروجی .txt", variant="ghost")
        self.btn_export_csv = ActionPillButton("check", "خروجی .csv", variant="ghost")
        self.btn_copy = ActionPillButton("check", "کپی همه (Inline)", variant="ghost")
        self.btn_stop.setEnabled(False)
        for b in (self.btn_start, self.btn_stop, self.btn_clone, self.btn_export_txt, self.btn_export_csv, self.btn_copy):
            ctrl_row.addWidget(b)
        lay.addLayout(ctrl_row)

        self.status_lbl = QLabel(_rtl_mix("دیتابیس subnets.txt خودکار بارگذاری شد — آماده اسکن"))
        self.status_lbl.setStyleSheet("color: #34D399; font-weight: 600;")
        lay.addWidget(self.status_lbl)

        self.table = QTableWidget(0, 8)
        self.table.setHorizontalHeaderLabels(["IP:Port", "دیتاسنتر / POP", "پینگ", "جیتر", "Loss", "↓ DL", "↑ UL", "مرحله / TLS"])
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        hh = self.table.horizontalHeader()
        hh.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        hh.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        lay.addWidget(self.table, 1)

        self.inspector_lbl = QLabel(_rtl_mix("بازرس عمیق TLS/گواهی: روی هر ردیف کلیک کنید."))
        self.inspector_lbl.setWordWrap(True)
        self.inspector_lbl.setStyleSheet(
            "background: rgba(15,22,36,0.80); border: 1px solid rgba(245,208,107,0.28); "
            "border-radius: 9px; padding: 6px 10px; color: #E2E8F0; font-size: 11px;"
        )
        lay.addWidget(self.inspector_lbl)

        self.port_preset_combo.currentIndexChanged.connect(lambda _i: self.ports_edit.setText(str(self.port_preset_combo.currentData() or "443")))
        self.gentle_chk.toggled.connect(lambda chk: (self.spin_workers.setValue(min(5, self.spin_workers.value())), self.spin_delay.setValue(max(240, self.spin_delay.value()))) if chk else None)
        self.btn_sync_subnets.clicked.connect(lambda: (self.btn_sync_subnets.setEnabled(False), self.subnets_sync_requested.emit(self.subnets_url_edit.text().strip())))
        self.btn_add_file.clicked.connect(self._on_browse_files)
        self.btn_start.clicked.connect(self._on_start_clicked)
        self.btn_stop.clicked.connect(lambda: self.scan_stop_requested.emit())
        self.btn_clone.clicked.connect(self._on_clone_clicked)
        self.btn_export_txt.clicked.connect(lambda: self._on_export("inline"))
        self.btn_export_csv.clicked.connect(lambda: self._on_export("csv"))
        self.btn_copy.clicked.connect(self._on_copy_all)
        self.table.itemSelectionChanged.connect(self._update_inspector)

        self.subnets_sync_finished.connect(self._on_sync_done_ui)
        self.scan_row_ready.connect(self._on_row_ready_ui)
        self.scan_progress.connect(lambda d, t: self.status_lbl.setText(_rtl_mix(f"پیشرفت اسکن: {d}/{t} | سالم: {len(self._rows)}")))
        self.scan_finished.connect(self._on_scan_done_ui)

    def _apply_win_dark_titlebar(self) -> None:
        if os.name != "nt":
            return
        try:
            import ctypes
            hwnd = int(self.winId())
            val = ctypes.c_int(1)
            for attr in (20, 19):
                ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, attr, ctypes.byref(val), ctypes.sizeof(val))
        except Exception:
            pass

    def populate_datacenters(self, dc_list: list) -> None:
        self.dc_combo.clear()
        for item in (dc_list or []):
            if isinstance(item, dict) and item.get("tag"):
                self.dc_combo.addItem(f"{item['tag']} ({item.get('cidr_count', 0)} CIDR)", str(item["tag"]))
        if self.dc_combo.count() == 0:
            for tag in ("ALL", "CLOUDFLARE", "CLOUDFLARE_IPV6", "AKAMAI", "AKAMAI_IPV6", "FASTLY_RAILWAY", "CLOUDFRONT", "ARVAN"):
                self.dc_combo.addItem(tag, tag)

    def _on_sync_done_ui(self, ok: bool, msg: str, dc_list: list) -> None:
        self.btn_sync_subnets.setEnabled(True)
        if dc_list:
            self.populate_datacenters(dc_list)
        self.status_lbl.setText(_rtl_mix(msg))

    def _on_browse_files(self) -> None:
        from PySide6.QtWidgets import QFileDialog
        files, _ = QFileDialog.getOpenFileNames(self, "انتخاب فایل لیست IP", "", "IP Lists (*.txt *.csv);;All Files (*.*)")
        if files:
            self._file_paths = list(files)
            self.status_lbl.setText(_rtl_mix(f"{len(files)} فایل انتخاب شد."))

    def _on_start_clicked(self) -> None:
        self.table.setRowCount(0)
        self._rows = []
        self.btn_start.setEnabled(False)
        self.btn_stop.setEnabled(True)
        opts = {
            "raw_text": self.target_text.toPlainText().strip(),
            "file_paths": list(self._file_paths),
            "datacenter_tag": str(self.dc_combo.currentData() or "CLOUDFLARE"),
            "ports_spec": self.ports_edit.text().strip() or "443",
            "sni_override": self.sni_edit.text().strip(),
            "workers": int(self.spin_workers.value()),
            "timeout_ms": int(self.spin_timeout.value()),
            "probes_per_ip": int(self.spin_probes.value()),
            "delay_ms": int(self.spin_delay.value()),
            "gentle_mode": bool(self.gentle_chk.isChecked()),
            "max_ips": int(self.spin_max_ips.value()),
            "resolve_domains": bool(self.chk_resolve_dom.isChecked()),
            "require_colo": bool(self.chk_colo.isChecked()),
            "check_cert": bool(self.chk_cert.isChecked()),
            "require_ws": bool(self.chk_ws.isChecked()),
            "stage3_speed": bool(self.chk_stage3.isChecked()),
            "max_dl_kb": int(self.spin_dl_kb.value()),
            "max_ul_kb": int(self.spin_ul_kb.value()),
        }
        self.scan_start_requested.emit(opts)

    def _rerender_table(self):
        from PySide6.QtWidgets import QTableWidgetItem
        self.table.setRowCount(0)
        for row in self._rows:
            r = self.table.rowCount()
            self.table.insertRow(r)
            vals = [
                str(row.get("endpoint") or ""),
                str(row.get("dc_label") or row.get("datacenter") or ""),
                f"{row.get('avg_ms', -1)} ms",
                f"±{row.get('jitter_ms', 0)} ms",
                f"{row.get('loss_pct', 0)}%",
                f"{row.get('download_kbps', 0)} KB/s" if row.get("download_kbps") else "—",
                f"{row.get('upload_kbps', 0)} KB/s" if row.get("upload_kbps") else "—",
                f"S{row.get('stage_passed', 1)} | {row.get('tls_version') or ('HTTP' if not row.get('tls_ok') else 'TLS')}",
            ]
            for ci, v in enumerate(vals):
                self.table.setItem(r, ci, QTableWidgetItem(v))

    def _on_row_ready_ui(self, row: dict):
        self._rows.append(row)
        if self.chk_autosort.isChecked():
            self._rows.sort(key=lambda r: (-r.get("stage_passed", 0), -r.get("score", -9999), r.get("avg_ms", 9999)))
        self._rerender_table()

    def _on_scan_done_ui(self, ranked: list):
        self.btn_start.setEnabled(True)
        self.btn_stop.setEnabled(False)
        if isinstance(ranked, list) and ranked:
            self._rows = list(ranked)
            self._rerender_table()
        self.status_lbl.setText(_rtl_mix(f"پایان اسکن — {len(self._rows)} اندپوینت سالم (آماده کلون و اکسپورت)."))

    def _selected_row(self):
        idx = self.table.currentRow()
        if 0 <= idx < len(self._rows):
            return self._rows[idx]
        return self._rows[0] if self._rows else None

    def _update_inspector(self):
        r = self._selected_row()
        if not r:
            return
        ig = ", ".join(r.get("ignored_guards") or []) or "none"
        sans = ", ".join((r.get("cert_sans") or [])[:4]) or "—"
        self.inspector_lbl.setText(_rtl_mix(
            f"TCP: {r.get('tcp_ms',0)}ms | TLS: {r.get('tls_ms',0)}ms ({r.get('tls_version','-')} / {r.get('cipher_suite','-')}) | "
            f"Cert CN: {r.get('cert_subject','-')} | Issuer: {r.get('cert_issuer','-')} | SANs: {sans} | "
            f"HTTP: {r.get('http_status',0)} | WS: {r.get('ws_supported',False)} | AutoCompat: {ig}"
        ))

    def _on_clone_clicked(self):
        row = self._selected_row()
        if row:
            self.clone_ip_requested.emit(str(row.get("ip") or ""), int(row.get("port") or 443), str(row.get("dc_label") or ""))
            self.status_lbl.setText(_rtl_mix(f"کلون IP ({row.get('endpoint')}) ارسال شد."))

    def _on_export(self, fmt: str):
        from PySide6.QtWidgets import QFileDialog
        from alan_dpi.engine.subnet_scanner import UniversalIpScanner
        if not self._rows:
            return
        ext = "csv" if fmt == "csv" else "txt"
        fp, _ = QFileDialog.getSaveFileName(self, "ذخیره خروجی اسکن IP", f"clean_ips.{ext}", f"*.{ext}")
        if fp:
            UniversalIpScanner.export_results(self._rows, fmt=fmt, include_port=True, file_path=fp)
            self.status_lbl.setText(_rtl_mix(f"خروجی {len(self._rows)} IP ذخیره شد: {os.path.basename(fp)}"))

    def _on_copy_all(self):
        from PySide6.QtWidgets import QApplication
        from alan_dpi.engine.subnet_scanner import UniversalIpScanner
        if not self._rows:
            return
        txt = UniversalIpScanner.export_results(self._rows, fmt="inline", include_port=True)
        QApplication.clipboard().setText(txt)
        self.status_lbl.setText(_rtl_mix(f"{len(self._rows)} اندپوینت در کلیپ‌بورد کپی شد."))


_NATIVE_GOLD_BTN = "gold"
_NATIVE_GREEN_BTN = "emerald"
_NATIVE_GHOST_BTN = "ghost"
_NATIVE_SEG_SIGNAL = "current_changed"
_NATIVE_SEG_TUPLES = False


def _bidi(text: str) -> str:
    return "\u200f" + str(text or "")


def _make_native_segmented_bar(labels: list, parent=None, on_changed=None):
    """Builds the app's native SegmentedControl (replaces ugly light-grey QTabWidget everywhere!)."""
    import inspect
    items = [(f"t{i}", str(lbl)) for i, lbl in enumerate(labels)] if _NATIVE_SEG_TUPLES else [str(lbl) for lbl in labels]
    sig = inspect.signature(SegmentedControl.__init__)
    params = [p for p in sig.parameters.keys() if p != "self"]
    if params and params[0] in ("items", "labels", "tabs", "options"):
        seg = SegmentedControl(items, parent)
    else:
        seg = SegmentedControl(parent)
        if hasattr(seg, "set_items"):
            seg.set_items(items)
        elif hasattr(seg, "update_labels"):
            seg.update_labels([str(lbl) for lbl in labels])
    if callable(on_changed):
        s_obj = getattr(seg, _NATIVE_SEG_SIGNAL, None)
        if s_obj is None:
            for cand in ("currentChanged", "index_changed", "indexChanged", "tabChanged", "changed", "selection_changed"):
                s_obj = getattr(seg, cand, None)
                if s_obj is not None:
                    break
        if s_obj is not None and hasattr(s_obj, "connect"):
            s_obj.connect(on_changed)
    return seg









class EmbeddedProDnsScannerWidget(QWidget):
    """
    Clean 3-SubTab Embedded DNS Scanner using native SegmentedControl (ZERO grey QTabWidget!):
      - SubTab 0 (اسکنر DNS): Single clean row + full table + inspector + Primary/Backup/Direct/Save bar
      - SubTab 1 (آزمایشگاه متد اپ‌ها): 14 famous apps/sites -> per-app & overall best VEC method
      - SubTab 2 (تنظیمات اسکنر DNS): Test Domain, Workers, Timeout, Probes, Flow check, Auto-Sort
    """

    scan_requested = Signal(dict)
    scan_stop_requested = Signal()
    scan_row_ready = Signal(dict)
    scan_progress = Signal(int, int)
    scan_finished = Signal(list)
    add_custom_requested = Signal(str, str)
    remove_broken_requested = Signal()
    clear_all_requested = Signal()
    apply_dns_pair_requested = Signal(str, str, bool)
    save_dns_profile_requested = Signal(dict)
    method_lab_requested = Signal(str, list)
    method_lab_finished = Signal(dict)

    def __init__(self, parent=None):
        super().__init__(parent)
        from PySide6.QtCore import Qt
        from PySide6.QtWidgets import (
            QAbstractItemView, QComboBox, QGridLayout, QHBoxLayout,
            QHeaderView, QLabel, QLineEdit, QSpinBox, QStackedWidget,
            QTableWidget, QVBoxLayout, QWidget,
        )
        from alan_dpi.ui.animated_widgets import StyledCheckBox

        self._rows = []
        self._primary_dns = ""
        self._backup_dns = ""
        self._last_method_report = {}

        root = QVBoxLayout(self); root.setContentsMargins(0, 4, 0, 0); root.setSpacing(8)

        def _lb(t: str) -> QLabel:
            l = QLabel(_bidi(t))
            l.setStyleSheet("color: #CBD5E1; font-size: 11.5px; font-weight: 600; background: transparent;")
            return l

        self.dns_stack = QStackedWidget(self)
        self.dns_seg = _make_native_segmented_bar(
            [_bidi("اسکنر چندپروتکلی DNS"), _bidi("آزمایشگاه متد اپ‌ها و سایت‌ها"), _bidi("تنظیمات اسکنر DNS")],
            parent=self,
            on_changed=self.dns_stack.setCurrentIndex,
        )
        root.addWidget(self.dns_seg)
        root.addWidget(self.dns_stack, 1)

        # -------- SUBTAB 0: Clean Base Row + Results Table --------
        t1 = QWidget(); v1 = QVBoxLayout(t1); v1.setContentsMargins(0, 0, 0, 0); v1.setSpacing(8)

        top_c = NeuCard(t1)
        tc = QVBoxLayout(top_c); tc.setContentsMargins(14, 10, 14, 10); tc.setSpacing(8)

        r1 = QHBoxLayout(); r1.setSpacing(8)
        self.prov_combo = QComboBox(); self.populate_providers([])
        self.proto_combo = QComboBox()
        for k in ("ALL", "DoH", "DoT", "UDP", "TCP"): self.proto_combo.addItem(k, k)
        self.cat_combo = QComboBox()
        for k in ("ALL", "Unfiltered", "AdBlock", "Family", "Security", "Gaming/Iran"): self.cat_combo.addItem(k, k)

        self.btn_scan = ActionPillButton("play", _bidi("اسکن تب فعلی"), variant=_NATIVE_GOLD_BTN)
        self.btn_stop = ActionPillButton("refresh", _bidi("توقف (حفظ نتایج)"), variant=_NATIVE_GHOST_BTN)
        self.btn_toggle_tools = ActionPillButton("spark", _bidi("ابزارهای لیست ▾"), variant=_NATIVE_GHOST_BTN)
        self.btn_stop.setEnabled(False)

        r1.addWidget(_lb("ارائه‌دهنده:")); r1.addWidget(self.prov_combo, 1)
        r1.addWidget(_lb("پروتکل:")); r1.addWidget(self.proto_combo)
        r1.addWidget(_lb("نوع:")); r1.addWidget(self.cat_combo)
        r1.addWidget(self.btn_scan); r1.addWidget(self.btn_stop); r1.addWidget(self.btn_toggle_tools)
        tc.addLayout(r1)

        # Collapsible list tools drawer
        self.tools_drawer = QWidget(top_c)
        td = QHBoxLayout(self.tools_drawer); td.setContentsMargins(0, 4, 0, 0); td.setSpacing(8)
        self.btn_add_dns = ActionPillButton("check", _bidi("+ افزودن DNS (بالای لیست)"), variant=_NATIVE_GHOST_BTN)
        self.btn_del_bad = ActionPillButton("refresh", _bidi("حذف خراب‌ها"), variant=_NATIVE_GHOST_BTN)
        self.btn_del_all = ActionPillButton("refresh", _bidi("حذف همه"), variant=_NATIVE_GHOST_BTN)
        self.btn_send_lab = ActionPillButton("spark", _bidi("ارسال انتخابی به آزمایشگاه اپ‌ها"), variant=_NATIVE_GREEN_BTN)
        for b in (self.btn_add_dns, self.btn_del_bad, self.btn_del_all, self.btn_send_lab):
            td.addWidget(b)
        td.addStretch(1)
        self.tools_drawer.setVisible(False)
        tc.addWidget(self.tools_drawer)

        self.status_lbl = QLabel(_bidi("دیتابیس ۵۰+ سروری (AdGuard, Cloudflare, Google, Quad9, ControlD, Shecan...) آماده اسکن"))
        self.status_lbl.setStyleSheet("color: #34D399; font-size: 11.5px; font-weight: 600; background: transparent;")
        tc.addWidget(self.status_lbl)
        v1.addWidget(top_c)

        self.table = QTableWidget(0, 8)
        self.table.setHorizontalHeaderLabels(["نام / ارائه‌دهنده", "پروتکل", "نوع", "آدرس DNS", "پینگ", "جیتر", "Loss", "وضعیت (NoLeak/Flow)"])
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        hh = self.table.horizontalHeader()
        hh.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        hh.setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        hh.setSectionResizeMode(7, QHeaderView.ResizeMode.ResizeToContents)
        v1.addWidget(self.table, 1)

        self.inspector_lbl = QLabel(_bidi("جزئیات کامل DNS انتخابی (Blockade / NoLeak / IPها / Bootstrap): روی یک ردیف کلیک کنید."))
        self.inspector_lbl.setWordWrap(True)
        self.inspector_lbl.setStyleSheet(
            "background: rgba(14,20,32,0.62); border: 1px solid rgba(245,208,107,0.28); "
            "border-radius: 10px; padding: 7px 10px; color: #E2E8F0; font-size: 11px;"
        )
        v1.addWidget(self.inspector_lbl)

        act = QHBoxLayout(); act.setSpacing(8)
        self.btn_connect_direct = ActionPillButton("play", _bidi("اتصال مستقیم (بدون متد)"), variant=_NATIVE_GOLD_BTN)
        self.btn_set_primary = ActionPillButton("check", _bidi("انتخاب DNS اصلی"), variant=_NATIVE_GREEN_BTN)
        self.btn_set_backup = ActionPillButton("check", _bidi("انتخاب DNS رزرو"), variant=_NATIVE_GHOST_BTN)
        self.btn_save_profile = ActionPillButton("spark", _bidi("ذخیره در تب DNS کانفیگ‌ها"), variant=_NATIVE_GHOST_BTN)
        for b in (self.btn_connect_direct, self.btn_set_primary, self.btn_set_backup, self.btn_save_profile):
            act.addWidget(b, 1)
        v1.addLayout(act)
        self.dns_stack.addWidget(t1)

        # -------- SUBTAB 1: 14-App Domain Method Lab --------
        t2 = QWidget(); v2 = QVBoxLayout(t2); v2.setContentsMargins(0, 0, 0, 0); v2.setSpacing(8)
        c2 = NeuCard(t2); l2 = QVBoxLayout(c2); l2.setContentsMargins(14, 12, 14, 12); l2.setSpacing(10)
        self.lab_dns_edit = QLineEdit("https://1.1.1.1/dns-query"); self.lab_dns_edit.setLayoutDirection(Qt.LayoutDirection.LeftToRight)
        top2 = QHBoxLayout(); top2.setSpacing(8)
        top2.addWidget(_lb("سرور DNS هدف:")); top2.addWidget(self.lab_dns_edit, 1)
        self.btn_run_method_lab = ActionPillButton("play", _bidi("تست متدها روی اپ‌های انتخابی"), variant=_NATIVE_GOLD_BTN)
        top2.addWidget(self.btn_run_method_lab)
        l2.addLayout(top2)

        from alan_dpi.engine.dns_lab import APP_DOMAIN_CATALOG
        ag = QGridLayout(); ag.setSpacing(8)
        self.app_checks = {}
        defaults_on = {"youtube", "instagram", "twitter_x", "discord", "chatgpt"}
        for idx, (ak, meta) in enumerate(APP_DOMAIN_CATALOG.items()):
            cb = StyledCheckBox(str(meta["label"]))
            cb.setChecked(ak in defaults_on)
            self.app_checks[ak] = cb
            ag.addWidget(cb, idx // 4, idx % 4)
        l2.addLayout(ag)

        self.overall_best_lbl = QLabel(_bidi("بهترین متد کلی برای تمام اپ‌های انتخابی: پس از اجرا مشخص می‌شود"))
        self.overall_best_lbl.setStyleSheet(
            "color: #E5CFA0; font-weight: 800; font-size: 12px; padding: 7px 10px; "
            "background: rgba(245,208,107,0.14); border: 1px solid rgba(245,208,107,0.42); border-radius: 9px;"
        )
        l2.addWidget(self.overall_best_lbl)
        v2.addWidget(c2)

        self.lab_table = QTableWidget(0, 5)
        self.lab_table.setHorizontalHeaderLabels(["اپ / سایت", "دامنه", "IP ریزالوشده", "بهترین متد", "پینگ"])
        self.lab_table.verticalHeader().setVisible(False)
        self.lab_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        v2.addWidget(self.lab_table, 1)

        self.btn_save_lab_winner = ActionPillButton("check", _bidi("ذخیره DNS + متد برنده در کانفیگ‌ها"), variant=_NATIVE_GREEN_BTN)
        v2.addWidget(self.btn_save_lab_winner)
        self.dns_stack.addWidget(t2)

        # -------- SUBTAB 2: DNS Scanner Settings --------
        t3 = QWidget(); v3 = QVBoxLayout(t3); v3.setContentsMargins(0, 0, 0, 0); v3.setSpacing(8)
        c3 = NeuCard(t3); g3 = QGridLayout(c3); g3.setContentsMargins(14, 12, 14, 12); g3.setHorizontalSpacing(12); g3.setVerticalSpacing(10)
        g3.setColumnStretch(1, 1); g3.setColumnStretch(3, 1)
        self.domain_edit = QLineEdit("youtube.com"); self.domain_edit.setLayoutDirection(Qt.LayoutDirection.LeftToRight)
        self.spin_workers = QSpinBox(); self.spin_workers.setRange(1, 24); self.spin_workers.setValue(10)
        self.spin_timeout = QSpinBox(); self.spin_timeout.setRange(600, 6000); self.spin_timeout.setSingleStep(200); self.spin_timeout.setSuffix(" ms"); self.spin_timeout.setValue(2500)
        self.spin_probes = QSpinBox(); self.spin_probes.setRange(1, 5); self.spin_probes.setValue(2)
        self.chk_flow = StyledCheckBox(_bidi("تست واقعی دیتافلو TCP:443")); self.chk_flow.setChecked(True)
        self.chk_autosort = StyledCheckBox(_bidi("مرتب‌سازی خودکار زنده حین اسکن")); self.chk_autosort.setChecked(True)

        g3.addWidget(_lb("دامنه هدف تست:"), 0, 0); g3.addWidget(self.domain_edit, 0, 1)
        g3.addWidget(_lb("تعداد Worker موازی:"), 0, 2); g3.addWidget(self.spin_workers, 0, 3)
        g3.addWidget(_lb("تایم‌اوت هر کوئری:"), 1, 0); g3.addWidget(self.spin_timeout, 1, 1)
        g3.addWidget(_lb("تعداد پروب (Jitter):"), 1, 2); g3.addWidget(self.spin_probes, 1, 3)
        g3.addWidget(self.chk_flow, 2, 0, 1, 2); g3.addWidget(self.chk_autosort, 2, 2, 1, 2)
        v3.addWidget(c3); v3.addStretch(1)
        self.dns_stack.addWidget(t3)

        self.btn_toggle_tools.clicked.connect(lambda: (self.tools_drawer.setVisible(not self.tools_drawer.isVisible()), self.btn_toggle_tools.set_label_text(_bidi("ابزارهای لیست ▴" if self.tools_drawer.isVisible() else "ابزارهای لیست ▾")) if hasattr(self.btn_toggle_tools, "set_label_text") else None))
        self.btn_scan.clicked.connect(self._on_scan_clicked)
        self.btn_stop.clicked.connect(lambda: self.scan_stop_requested.emit())
        self.btn_add_dns.clicked.connect(self._on_add_custom_clicked)
        self.btn_del_bad.clicked.connect(self._on_del_bad_clicked)
        self.btn_del_all.clicked.connect(self._on_del_all_clicked)
        self.btn_send_lab.clicked.connect(self._on_send_to_method_lab)
        self.table.itemSelectionChanged.connect(self._update_inspector)
        self.btn_set_primary.clicked.connect(self._on_set_primary)
        self.btn_set_backup.clicked.connect(self._on_set_backup)
        self.btn_connect_direct.clicked.connect(self._on_connect_direct)
        self.btn_save_profile.clicked.connect(self._on_save_profile)
        self.btn_run_method_lab.clicked.connect(self._on_run_method_lab)
        self.btn_save_lab_winner.clicked.connect(self._on_save_lab_winner)
        self.scan_row_ready.connect(self._on_row_ready_ui)
        self.scan_progress.connect(lambda d, t: self.status_lbl.setText(_bidi(f"اسکن DNS: {d} از {t} | سالم: {sum(1 for r in self._rows if r.get('ok'))}")))
        self.scan_finished.connect(self._on_scan_finished_ui)
        self.method_lab_finished.connect(self._on_method_lab_finished_ui)

    def populate_providers(self, providers: list) -> None:
        self.prov_combo.clear()
        self.prov_combo.addItem(_bidi("همه (ALL)"), "ALL")
        for p in (providers or ["Custom", "AdGuard", "Cloudflare", "Google", "Quad9", "ControlD", "Mullvad", "NextDNS", "OpenDNS", "CleanBrowsing", "Shecan", "403.online", "Electro", "RadarGame"]):
            self.prov_combo.addItem(str(p), str(p))

    def load_initial_results(self, rows: list) -> None:
        if isinstance(rows, list) and rows:
            self._rows = list(rows); self._rerender_table()

    def _selected_row(self):
        idx = self.table.currentRow()
        return self._rows[idx] if 0 <= idx < len(self._rows) else (self._rows[0] if self._rows else None)

    def _sort_rows_inplace(self):
        self._rows.sort(key=lambda r: (
            0 if (r.get("ok") and r.get("no_leak") and r.get("flow_ok")) else (1 if (r.get("ok") and r.get("no_leak")) else (2 if r.get("ok") else 3)),
            r.get("loss_pct", 100),
            r.get("ping_ms", 9999) if int(r.get("ping_ms", -1)) > 0 else 9999,
        ))

    def _rerender_table(self):
        from PySide6.QtWidgets import QTableWidgetItem
        self.table.setRowCount(0)
        for row in self._rows:
            r = self.table.rowCount(); self.table.insertRow(r)
            vals = [
                f"{row.get('name') or row.get('provider','')}",
                f"{row.get('protocol','')} ({row.get('ip_ver','')})",
                str(row.get("category") or ""), str(row.get("address") or ""),
                f"{row.get('ping_ms')} ms" if int(row.get("ping_ms", -1)) > 0 else "—",
                f"±{row.get('jitter_ms',0)} ms", f"{row.get('loss_pct',100)}%",
                str(row.get("blockade_status") or row.get("error") or ""),
            ]
            for ci, v in enumerate(vals):
                self.table.setItem(r, ci, QTableWidgetItem(v))

    def _on_scan_clicked(self):
        self._rows = []; self.table.setRowCount(0)
        self.btn_scan.setEnabled(False); self.btn_stop.setEnabled(True)
        self.scan_requested.emit({
            "provider": str(self.prov_combo.currentData() or "ALL"),
            "protocol": str(self.proto_combo.currentData() or "ALL"),
            "category": str(self.cat_combo.currentData() or "ALL"),
            "test_domain": self.domain_edit.text().strip() or "youtube.com",
            "workers": int(self.spin_workers.value()),
            "timeout_ms": int(self.spin_timeout.value()),
            "probes": int(self.spin_probes.value()),
            "check_flow": bool(self.chk_flow.isChecked()),
        })



    def _on_add_custom_clicked(self):
        from PySide6.QtWidgets import QInputDialog
        txt, ok = QInputDialog.getMultiLineText(self, "افزودن DNS (بالای لیست)", "هر خط یک آدرس (https:// / tls:// / udp:// / tcp:// یا IP خام):")
        if ok and txt.strip():
            pr = str(self.proto_combo.currentData() or "DoH")
            self.add_custom_requested.emit(txt.strip(), "DoH" if pr == "ALL" else pr)
            self.status_lbl.setText(_bidi("سرور(های) DNS جدید به بالای لیست اضافه شدند."))

    def _on_del_bad_clicked(self):
        self._rows = [r for r in self._rows if r.get("ok") and not r.get("poisoned")]
        self._rerender_table(); self.remove_broken_requested.emit()

    def _on_del_all_clicked(self):
        self._rows = []; self.table.setRowCount(0); self.clear_all_requested.emit()

    def _update_inspector(self):
        row = self._selected_row()
        if not row: return
        ips_s = ", ".join(row.get("resolved_ips") or []) or "—"
        self.inspector_lbl.setText(_bidi(
            f"ارائه‌دهنده: {row.get('provider','-')} | پروتکل: {row.get('protocol','-')} ({row.get('ip_ver','-')}) | "
            f"دسته: {row.get('category','-')} | پینگ: {row.get('ping_ms','-')}ms | جیتر: ±{row.get('jitter_ms',0)}ms | "
            f"وضعیت: {row.get('blockade_status','-')} | IPs: {ips_s}"
        ))

    def _on_set_primary(self):
        row = self._selected_row()
        if row:
            self._primary_dns = str(row.get("address") or "")
            self.apply_dns_pair_requested.emit(self._primary_dns, self._backup_dns, False)
            self.status_lbl.setText(_bidi(f"DNS اصلی ذخیره شد: {self._primary_dns}"))

    def _on_set_backup(self):
        row = self._selected_row()
        if row:
            self._backup_dns = str(row.get("address") or "")
            self.apply_dns_pair_requested.emit(self._primary_dns, self._backup_dns, False)
            self.status_lbl.setText(_bidi(f"DNS رزرو ذخیره شد: {self._backup_dns}"))

    def _on_connect_direct(self):
        row = self._selected_row()
        if row:
            addr = str(row.get("address") or "")
            self.apply_dns_pair_requested.emit(addr, self._backup_dns, True)
            self.status_lbl.setText(_bidi(f"اتصال مستقیم فعال شد: {addr}"))

    def _on_save_profile(self):
        from PySide6.QtWidgets import QInputDialog
        row = self._selected_row()
        if not row: return
        nm, ok = QInputDialog.getText(self, "ذخیره پروفایل DNS", "نام پروفایل:", text=str(row.get("name") or "Direct DNS"))
        if ok and nm.strip():
            self.save_dns_profile_requested.emit({
                "name": nm.strip(), "primary_dns": str(row.get("address") or ""), "backup_dns": self._backup_dns,
                "protocol": str(row.get("protocol") or "DoH"), "provider": str(row.get("provider") or "Custom"),
                "category": str(row.get("category") or "Unfiltered"), "vector_id": "", "last_ping_ms": int(row.get("ping_ms") or 0),
            })
            self.status_lbl.setText(_bidi(f"پروفایل «{nm.strip()}» ذخیره شد."))

    def _on_send_to_method_lab(self):
        row = self._selected_row()
        if row and row.get("address"): self.lab_dns_edit.setText(str(row.get("address")))
        self.dns_stack.setCurrentIndex(1)
        if hasattr(self.dns_seg, "set_current_index"): self.dns_seg.set_current_index(1)

    def _on_run_method_lab(self):
        selected = [k for k, cb in self.app_checks.items() if cb.isChecked()] or ["youtube", "instagram", "twitter_x"]
        self.btn_run_method_lab.setEnabled(False)
        self.overall_best_lbl.setText(_bidi("در حال تست متدها روی دامنه‌های انتخابی..."))
        self.method_lab_requested.emit(self.lab_dns_edit.text().strip(), selected)

    def _on_method_lab_finished_ui(self, rep: dict):
        from PySide6.QtWidgets import QTableWidgetItem
        self.btn_run_method_lab.setEnabled(True)
        self._last_method_report = dict(rep or {})
        best_v = str(rep.get("overall_best_vector") or "Direct")
        tg_note = " — تلگرام از طریق کانفیگ Xray روت می‌شود" if rep.get("needs_telegram_xray_fallback") else ""
        self.overall_best_lbl.setText(_bidi(f"بهترین متد کلی: {best_v}{tg_note}"))
        self.lab_table.setRowCount(0)
        for _ak, item in (rep.get("per_app") or {}).items():
            r = self.lab_table.rowCount(); self.lab_table.insertRow(r)
            vals = [
                str(item.get("label") or ""), str(item.get("domain") or ""), str(item.get("resolved_ip") or "—"),
                str(item.get("best_vector") or ("Xray Fallback" if not item.get("direct_compatible", True) else "—")),
                f"{item.get('best_ms')} ms" if int(item.get("best_ms", -1)) > 0 else "—",
            ]
            for ci, v in enumerate(vals):
                self.lab_table.setItem(r, ci, QTableWidgetItem(v))

    def _on_save_lab_winner(self):
        from PySide6.QtWidgets import QInputDialog
        rep = self._last_method_report or {}
        best_v = str(rep.get("overall_best_vector") or "")
        addr = self.lab_dns_edit.text().strip()
        if not addr: return
        nm, ok = QInputDialog.getText(self, "ذخیره DNS + متد برنده", "نام پروفایل:", text=f"DNS+{best_v or 'Direct'}")
        if ok and nm.strip():
            self.save_dns_profile_requested.emit({
                "name": nm.strip(), "primary_dns": addr, "backup_dns": self._backup_dns,
                "vector_id": best_v, "use_direct_anti_dpi": bool(best_v), "app_report": rep.get("per_app") or {},
            })
            self.overall_best_lbl.setText(_bidi(f"پروفایل «{nm.strip()}» ذخیره شد."))

    def prepare_for_config(self, info: dict) -> None:
        if not isinstance(info, dict): return
        host = str(info.get('host') or '').strip()
        if host and hasattr(self, 'domain_edit'):
            self.domain_edit.setText(host)
        if hasattr(self, 'status_lbl'):
            self.status_lbl.setText(_bidi(f'دامنه کانفیگ برای تست DNS تنظیم شد: {host or "youtube.com"}'))

    def sync_theme_and_language(self, is_light: bool, is_glass: bool, is_fa: bool) -> None:
        self._ui_is_light = bool(is_light)
        self._ui_is_glass = bool(is_glass)
        self._ui_is_fa = bool(is_fa)
        from PySide6.QtCore import Qt
        self.setLayoutDirection(Qt.LayoutDirection.RightToLeft if is_fa else Qt.LayoutDirection.LeftToRight)
        if hasattr(self, "dns_seg") and hasattr(self.dns_seg, "update_labels"):
            try:
                self.dns_seg.update_labels(
                    [_bidi("اسکنر چندپروتکلی DNS"), _bidi("آزمایشگاه متد اپ‌ها و سایت‌ها"), _bidi("تنظیمات اسکنر DNS")]
                    if is_fa else ["Multi-Protocol DNS Scanner", "Apps & Sites Method Lab", "DNS Scanner Settings"]
                )
            except Exception:
                pass
        if hasattr(self, "table"):
            self.table.setHorizontalHeaderLabels(
                ["نام / ارائه‌دهنده", "پروتکل", "نوع", "آدرس DNS", "پینگ", "جیتر", "Loss", "وضعیت (NoLeak/Flow)"]
                if is_fa else ["Provider / Name", "Protocol", "Category", "DNS Address", "Ping", "Jitter", "Loss", "Status (NoLeak/Flow)"]
            )
        if hasattr(self, "lab_table"):
            self.lab_table.setHorizontalHeaderLabels(
                ["اپ / سایت", "دامنه", "IP ریزالوشده", "بهترین متد", "پینگ"]
                if is_fa else ["App / Site", "Domain", "Resolved IP", "Best Method", "Ping"]
            )
        fg_em = "#047857" if is_light else "#34D399"
        if hasattr(self, "status_lbl"):
            self.status_lbl.setStyleSheet(f"color: {fg_em}; font-size: 11.5px; font-weight: 600; background: transparent;")
        if hasattr(self, "inspector_lbl"):
            bg_i = "rgba(255,255,255,0.82)" if (is_light and is_glass) else ("#F1F5F9" if is_light else "rgba(14,20,32,0.62)")
            fg_i = "#0F172A" if is_light else "#E2E8F0"
            bd_i = "#CBD5E1" if is_light else "rgba(245,208,107,0.32)"
            self.inspector_lbl.setStyleSheet(f"background: {bg_i}; border: 1px solid {bd_i}; border-radius: 10px; padding: 7px 10px; color: {fg_i}; font-size: 11px;")
        if hasattr(self, "overall_best_lbl"):
            self.overall_best_lbl.setStyleSheet(
                f"color: {'#78350F' if is_light else '#FDE68A'}; font-weight: 800; font-size: 12px; padding: 7px 10px; "
                f"background: {'rgba(217,159,38,0.18)' if is_light else 'rgba(245,208,107,0.14)'}; "
                f"border: 1px solid {'rgba(180,120,20,0.45)' if is_light else 'rgba(245,208,107,0.42)'}; border-radius: 9px;"
            )
        # Retranslate primary buttons cleanly
        btn_map = [
            ("btn_scan", "اسکن تب فعلی", "Scan Current Tab"),
            ("btn_stop", "توقف (حفظ نتایج)", "Stop (Keep Results)"),
            ("btn_toggle_tools", "ابزارهای لیست ▾", "List Tools ▾"),
            ("btn_add_dns", "+ افزودن DNS (بالای لیست)", "+ Add DNS (Top)"),
            ("btn_del_bad", "حذف خراب‌ها", "Remove Broken"),
            ("btn_del_all", "حذف همه", "Clear All"),
            ("btn_send_lab", "ارسال انتخابی به آزمایشگاه اپ‌ها", "Send to Apps Lab"),
            ("btn_connect_direct", "اتصال مستقیم (بدون متد)", "Direct Connect (No Method)"),
            ("btn_set_primary", "انتخاب DNS اصلی", "Set Primary DNS"),
            ("btn_set_backup", "انتخاب DNS رزرو", "Set Backup DNS"),
            ("btn_save_profile", "ذخیره در تب DNS کانفیگ‌ها", "Save DNS Profile"),
            ("btn_run_method_lab", "تست متدها روی اپ‌های انتخابی", "Test Methods on Selected Apps"),
            ("btn_save_lab_winner", "ذخیره DNS + متد برنده در کانفیگ‌ها", "Save DNS + Winner Method"),
        ]
        for attr, fa_t, en_t in btn_map:
            b = getattr(self, attr, None)
            if b is not None and hasattr(b, "set_label_text"):
                b.set_label_text(_bidi(fa_t) if is_fa else en_t)

    def collect_prefs_dict(self) -> dict:
        return {
            "provider": str(self.prov_combo.currentData() or "ALL"),
            "protocol": str(self.proto_combo.currentData() or "ALL"),
            "category": str(self.cat_combo.currentData() or "ALL"),
            "test_domain": self.domain_edit.text().strip() or "youtube.com",
            "workers": int(self.spin_workers.value()),
            "timeout_ms": int(self.spin_timeout.value()),
            "probes": int(self.spin_probes.value()),
            "check_flow": bool(self.chk_flow.isChecked()),
            "auto_sort": bool(self.chk_autosort.isChecked()),
            "lab_dns": self.lab_dns_edit.text().strip() or "https://1.1.1.1/dns-query",
            "selected_apps": [k for k, cb in self.app_checks.items() if cb.isChecked()],
        }

    def load_saved_prefs(self, prefs: dict) -> None:
        if not isinstance(prefs, dict):
            return
        self._loading_prefs_guard = True
        try:
            for cb, key in ((self.prov_combo, "provider"), (self.proto_combo, "protocol"), (self.cat_combo, "category")):
                if key in prefs:
                    idx = cb.findData(str(prefs[key]))
                    if idx >= 0:
                        cb.setCurrentIndex(idx)
            if prefs.get("test_domain"):
                self.domain_edit.setText(str(prefs["test_domain"]))
            if "workers" in prefs:
                self.spin_workers.setValue(int(prefs["workers"] or 10))
            if "timeout_ms" in prefs:
                self.spin_timeout.setValue(int(prefs["timeout_ms"] or 2500))
            if "probes" in prefs:
                self.spin_probes.setValue(int(prefs["probes"] or 2))
            if "check_flow" in prefs:
                self.chk_flow.setChecked(bool(prefs["check_flow"]))
            if "auto_sort" in prefs:
                self.chk_autosort.setChecked(bool(prefs["auto_sort"]))
            if prefs.get("lab_dns"):
                self.lab_dns_edit.setText(str(prefs["lab_dns"]))
            if isinstance(prefs.get("selected_apps"), list):
                sel = set(prefs["selected_apps"])
                for k, cb in self.app_checks.items():
                    cb.setChecked(k in sel)
        finally:
            self._loading_prefs_guard = False

    def enable_auto_persist_prefs(self, prefs_file_path: str) -> None:
        import json
        from PySide6.QtCore import QTimer
        self._dns_prefs_path = prefs_file_path
        if os.path.isfile(prefs_file_path):
            try:
                with open(prefs_file_path, "r", encoding="utf-8-sig") as fh:
                    self.load_saved_prefs(json.load(fh))
            except Exception:
                pass
        if getattr(self, "_dns_auto_persist_wired", False):
            return
        self._dns_auto_persist_wired = True
        t = QTimer(self)
        t.setSingleShot(True)
        t.setInterval(260)

        def _flush():
            if getattr(self, "_loading_prefs_guard", False):
                return
            try:
                os.makedirs(os.path.dirname(prefs_file_path), exist_ok=True)
                tmp = prefs_file_path + ".tmp"
                with open(tmp, "w", encoding="utf-8") as fh:
                    json.dump(self.collect_prefs_dict(), fh, indent=2, ensure_ascii=False)
                os.replace(tmp, prefs_file_path)
            except Exception:
                pass

        t.timeout.connect(_flush)

        def _sched(*_a):
            if not getattr(self, "_loading_prefs_guard", False):
                t.start()

        for cb in (self.prov_combo, self.proto_combo, self.cat_combo):
            cb.currentIndexChanged.connect(_sched)
        for ed in (self.domain_edit, self.lab_dns_edit):
            ed.textChanged.connect(_sched)
        for sp in (self.spin_workers, self.spin_timeout, self.spin_probes):
            sp.valueChanged.connect(_sched)
        for ch in (self.chk_flow, self.chk_autosort):
            ch.toggled.connect(_sched)
        for ch in self.app_checks.values():
            ch.toggled.connect(_sched)

    def _ensure_dns_batch_timer(self) -> None:
        if hasattr(self, "_dns_batch_timer"):
            return
        from PySide6.QtCore import QTimer
        self._dns_pending_rows = []
        t = QTimer(self)
        t.setSingleShot(True)
        t.setInterval(180)
        t.timeout.connect(self._flush_dns_pending_ui)
        self._dns_batch_timer = t

    def _on_row_ready_ui(self, row: dict) -> None:
        self._ensure_dns_batch_timer()
        self._dns_pending_rows.append(dict(row))
        if not self._dns_batch_timer.isActive():
            self._dns_batch_timer.start()

    def _flush_dns_pending_ui(self) -> None:
        if not getattr(self, "_dns_pending_rows", None):
            return
        self._rows.extend(self._dns_pending_rows)
        self._dns_pending_rows.clear()
        if self.chk_autosort.isChecked():
            self._sort_rows_inplace()
        self._rerender_table()

    def _on_scan_finished_ui(self, rows: list) -> None:
        self._ensure_dns_batch_timer()
        self._dns_batch_timer.stop()
        self._dns_pending_rows.clear()
        self.btn_scan.setEnabled(True)
        self.btn_stop.setEnabled(False)
        if isinstance(rows, list) and rows:
            self._rows = list(rows)
            self._sort_rows_inplace()
        self._rerender_table()
        ok_cnt = sum(1 for r in self._rows if r.get("ok") and r.get("no_leak"))
        self.status_lbl.setText(_bidi(f"پایان اسکن — {ok_cnt} سرور DNS تمیز از {len(self._rows)} نتیجه ذخیره شد."))





def _attach_v180_embedded_lab_tabs(page) -> None:
    if hasattr(page, "embedded_ip_scanner"):
        return
    lay = page.layout()
    if lay is None: return
    seg_idx, seg_ctrl = -1, None
    for i in range(lay.count()):
        w = lay.itemAt(i).widget()
        if isinstance(w, SegmentedControl):
            seg_idx, seg_ctrl = i, w
            break
    if seg_ctrl is not None and hasattr(seg_ctrl, "update_labels"):
        try:
            seg_ctrl.update_labels([_bidi("آزمایشگاه متد و کانفیگ"), _bidi("اسکنر پیشرفته IP"), _bidi("اسکنر جامع DNS / DoH / DoT")])
        except Exception:
            pass
    legacy_widgets = []
    for i in range((seg_idx + 1) if seg_idx >= 0 else 0, lay.count()):
        w = lay.itemAt(i).widget()
        if w is not None: legacy_widgets.append(w)
    page._v180_legacy_lab_widgets = legacy_widgets
    page.embedded_ip_scanner = EmbeddedProIpScannerWidget(page)
    page.embedded_dns_scanner = EmbeddedProDnsScannerWidget(page)
    page.embedded_ip_scanner.setVisible(False)
    page.embedded_dns_scanner.setVisible(False)
    lay.addWidget(page.embedded_ip_scanner, 1)
    lay.addWidget(page.embedded_dns_scanner, 1)


def _attach_v180_dns_scanner_and_config_buttons(lab_page=None, configs_page=None) -> None:
    if lab_page is not None:
        _attach_v180_embedded_lab_tabs(lab_page)
    if configs_page is not None and not hasattr(configs_page, "btn_open_dns_profiles"):
        configs_page.btn_open_dns_profiles = ActionPillButton("spark", _bidi("پروفایل‌های DNS"), variant=_NATIVE_GOLD_BTN)
        configs_page.btn_open_dns_profiles.clicked.connect(lambda: configs_page.open_dns_profiles_requested.emit())
        placed_c = False
        for b in configs_page.findChildren(ActionPillButton):
            if b is configs_page.btn_open_dns_profiles: continue
            pw = b.parentWidget()
            if pw is not None and pw.layout() is not None:
                ow = _find_layout_owning_widget(pw.layout(), b)
                if ow is not None:
                    ow.addWidget(configs_page.btn_open_dns_profiles)
                    placed_c = True
                    break
        if not placed_c and configs_page.layout() is not None:
            configs_page.layout().addWidget(configs_page.btn_open_dns_profiles)


def _attach_pro_network_settings_hub(page) -> None:
    """
    100% App-Native Unified 6-Tab Settings Center:
      - Uses native SegmentedControl + QStackedWidget + NeuCard (ZERO ugly grey QTabWidget!).
      - Uses app's exact native gold/emerald/ghost ActionPillButton variants.
      - ZERO CPU/RAM section & ZERO Compact checkbox.
    """
    if hasattr(page, "pro_tabs"):
        return
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import (
        QComboBox, QFrame, QGridLayout, QHBoxLayout, QLabel,
        QLineEdit, QPlainTextEdit, QScrollArea, QSpinBox,
        QStackedWidget, QVBoxLayout, QWidget,
    )
    from alan_dpi.ui.animated_widgets import StyledCheckBox

    for sc in page.findChildren(SegmentedControl):
        sc.setVisible(False)

    legacy_per_app_widget = None
    for stk in page.findChildren(QStackedWidget):
        for i in range(stk.count()):
            w = stk.widget(i)
            if w is None: continue
            has_app_tbl = any("per_app" in k.lower() or "app_table" in k.lower() for k, v in vars(page).items() if v is w or (isinstance(v, QWidget) and w.isAncestorOf(v)))
            if has_app_tbl or i == 1:
                legacy_per_app_widget = w
                break
        stk.setVisible(False)

    main_lay = page.layout()
    if not isinstance(main_lay, QVBoxLayout):
        return
    for i in range(main_lay.count()):
        w = main_lay.itemAt(i).widget()
        if isinstance(w, (QScrollArea, QStackedWidget, SegmentedControl, NeuCard)):
            w.setVisible(False)

    # Top header + native SegmentedControl bar
    hdr_row = QHBoxLayout(); hdr_row.setSpacing(8)
    hdr = QLabel(_bidi("مرکز تنظیمات یکپارچه Alan-RIP-Dpi v1.8.0"))
    hdr.setStyleSheet("font-size: 15px; font-weight: 800; color: #F5D06B; background: transparent;")
    hdr_row.addWidget(hdr, 1)
    page.btn_preset_balanced = ActionPillButton("spark", _bidi("پروفایل تعادل"), variant=_NATIVE_GHOST_BTN)
    page.btn_preset_gaming = ActionPillButton("refresh", _bidi("پروفایل گیمینگ"), variant=_NATIVE_GOLD_BTN)
    hdr_row.addWidget(page.btn_preset_balanced)
    hdr_row.addWidget(page.btn_preset_gaming)
    main_lay.addLayout(hdr_row)

    page.pro_tabs = QStackedWidget(page)
    page.pro_seg_nav = _make_native_segmented_bar(
        [_bidi("ظاهر و اتصال"), _bidi("DNS و دایرکت"), _bidi("هسته و فایروال"), _bidi("سوکت، MTU و فرگمنت"), _bidi("تفکیک برنامه‌ها"), _bidi("بک‌آپ و بازیابی")],
        parent=page,
        on_changed=page.pro_tabs.setCurrentIndex,
    )
    main_lay.addWidget(page.pro_seg_nav)

    scroll = QScrollArea(page)
    scroll.setWidgetResizable(True)
    scroll.setFrameShape(QFrame.Shape.NoFrame)
    scroll.setStyleSheet("QScrollArea { background: transparent; border: none; }")
    scroll.setWidget(page.pro_tabs)
    main_lay.addWidget(scroll, 1)

    def _make_card(title_text: str):
        fr = NeuCard(page)
        pv = QVBoxLayout(fr); pv.setContentsMargins(16, 13, 16, 13); pv.setSpacing(10)
        tl = QLabel(_bidi(title_text))
        tl.setStyleSheet("color: #F5D06B; font-size: 12.5px; font-weight: 800; background: transparent;")
        pv.addWidget(tl)
        grid = QGridLayout(); grid.setHorizontalSpacing(14); grid.setVerticalSpacing(9)
        grid.setColumnStretch(1, 1); grid.setColumnStretch(3, 1)
        pv.addLayout(grid)
        return fr, grid

    def _lbl(t: str) -> QLabel:
        lb = QLabel(_bidi(t))
        lb.setStyleSheet("color: #CBD5E1; font-size: 11.5px; font-weight: 600; background: transparent;")
        return lb

    def _ltr_edit(placeholder: str, height: int = 48) -> QPlainTextEdit:
        ed = QPlainTextEdit(); ed.setLayoutDirection(Qt.LayoutDirection.LeftToRight)
        ed.setPlaceholderText(placeholder); ed.setFixedHeight(height)
        return ed

    # ========= TAB 0: ظاهر و اتصال =========
    t1 = QWidget(); v1 = QVBoxLayout(t1); v1.setContentsMargins(0, 6, 0, 6); v1.setSpacing(10)

    p1a, g1a = _make_card("ظاهر و استایل رابط کاربری")
    page.pro_theme_combo = QComboBox()
    page.pro_theme_combo.addItem(_bidi("نئومورفیسم ذغالی-طلایی (کلاسیک)"), "neumorphic")
    page.pro_theme_combo.addItem(_bidi("گلس‌مورفیسم شیشه‌ای واقعی + افکت Hover"), "glassmorphism")
    g1a.addWidget(_lbl("استایل برنامه:"), 0, 0); g1a.addWidget(page.pro_theme_combo, 0, 1, 1, 3)
    v1.addWidget(p1a)

    p1b, g1b = _make_card("شتاب‌دهی اتصال، حافظه شبکه (CarrierMemory) و قفل متد")
    page.pro_warm_mode_combo = QComboBox()
    for lw, vw in (("AUTO — هوشمند و بهینه (۲ سوکت)", "AUTO"), ("FAST — حداکثر سرعت (۳ سوکت)", "FAST"), ("OFF — خاموش", "OFF")):
        page.pro_warm_mode_combo.addItem(_bidi(lw), vw)
    page.pro_warm_pool_chk = StyledCheckBox(_bidi("فعال‌سازی استخر سوکت گرم (WarmSocketPool)"))
    page.pro_racing_chk = StyledCheckBox(_bidi("موتور Racing چندمسیره + تشخیص مرگ (EMA RTT)"))
    page.pro_carrier_mem_chk = StyledCheckBox(_bidi("یادگیری خودکار شبکه و اپراتور (AlanCarrierMemory)"))
    page.pro_strict_lock_chk = StyledCheckBox(_bidi("قفل قطعی متد انتخابی (Strict Method Lock)"))
    page.pro_locked_vec_combo = QComboBox(); page.pro_locked_vec_combo.addItem(_bidi("بدون قفل (خودکار)"), "")
    for iv in range(29): page.pro_locked_vec_combo.addItem(f"VEC-{iv:02d}", f"VEC-{iv:02d}")
    page.carrier_mem_lbl = QLabel(_bidi("حافظه شبکه: آماده یادگیری"))
    page.carrier_mem_lbl.setStyleSheet("color: #34D399; font-size: 11.5px; background: transparent;")
    page.btn_clear_carrier_mem = ActionPillButton("refresh", _bidi("پاکسازی حافظه شبکه"), variant=_NATIVE_GHOST_BTN)

    g1b.addWidget(_lbl("حالت آمادگی اتصال:"), 0, 0); g1b.addWidget(page.pro_warm_mode_combo, 0, 1)
    g1b.addWidget(page.pro_warm_pool_chk, 0, 2, 1, 2)
    g1b.addWidget(page.pro_racing_chk, 1, 0, 1, 2); g1b.addWidget(page.pro_carrier_mem_chk, 1, 2, 1, 2)
    g1b.addWidget(page.pro_strict_lock_chk, 2, 0, 1, 2); g1b.addWidget(_lbl("متد قفل‌شده:"), 2, 2); g1b.addWidget(page.pro_locked_vec_combo, 2, 3)
    g1b.addWidget(page.carrier_mem_lbl, 3, 0, 1, 2); g1b.addWidget(page.btn_clear_carrier_mem, 3, 2, 1, 2)
    v1.addWidget(p1b)

    p1c, g1c = _make_card("نگهبان غیرفعال اتصال (Passive Watchdog)")
    page.pro_wd_on = StyledCheckBox(_bidi("پایش هوشمند قطعی خاموش (۶۰ثانیه پایدار / ۱۰ثانیه ناپایدار)"))
    page.pro_wd_heal = StyledCheckBox(_bidi("ترمیم خودکار اتصال در افت خط"))
    page.pro_wd_interval = QSpinBox(); page.pro_wd_interval.setRange(10, 120); page.pro_wd_interval.setSuffix(" ثانیه"); page.pro_wd_interval.setValue(60)
    g1c.addWidget(page.pro_wd_on, 0, 0, 1, 2); g1c.addWidget(_lbl("بازه بررسی:"), 0, 2); g1c.addWidget(page.pro_wd_interval, 0, 3)
    g1c.addWidget(page.pro_wd_heal, 1, 0, 1, 4)
    v1.addWidget(p1c); v1.addStretch(1)
    page.pro_tabs.addWidget(t1)

    # ========= TAB 1: DNS و دایرکت =========
    t2 = QWidget(); v2 = QVBoxLayout(t2); v2.setContentsMargins(0, 6, 0, 6); v2.setSpacing(10)

    p2a, g2a = _make_card("معماری یکپارچه DNS و سرورهای اصلی / رزرو")
    page.pro_dns_arch = QComboBox()
    for lbl, val in (("Split-Horizon (پیشنهادی ایران)", "split_horizon"), ("Zero-Leak (ضد نشت ۱۰۰٪)", "zero_leak"), ("FakeDNS Turbo (گیمینگ)", "fakedns_turbo")):
        page.pro_dns_arch.addItem(_bidi(lbl), val)
    page.pro_dns_strat = QComboBox()
    for lbl, val in (("فقط IPv4", "UseIPv4"), ("دوگانه IPv4 + IPv6", "UseIP"), ("فقط IPv6", "UseIPv6")):
        page.pro_dns_strat.addItem(_bidi(lbl), val)
    page.pro_remote_dns = QComboBox(); page.pro_remote_dns.setEditable(True); page.pro_remote_dns.setLayoutDirection(Qt.LayoutDirection.LeftToRight)
    for d in ("https://1.1.1.1/dns-query", "https://dns.adguard-dns.com/dns-query", "https://unfiltered.adguard-dns.com/dns-query", "https://dns.google/dns-query", "https://dns.quad9.net/dns-query", "tls://1.1.1.1/cloudflare-dns.com", "udp://178.22.122.100:53"):
        page.pro_remote_dns.addItem(d)
    page.pro_backup_dns = QComboBox(); page.pro_backup_dns.setEditable(True); page.pro_backup_dns.setLayoutDirection(Qt.LayoutDirection.LeftToRight)
    for d in ("https://dns.google/dns-query", "https://dns.quad9.net/dns-query", "https://1.1.1.1/dns-query", "8.8.8.8", ""): page.pro_backup_dns.addItem(d)
    page.pro_direct_dns = QComboBox(); page.pro_direct_dns.setEditable(True); page.pro_direct_dns.setLayoutDirection(Qt.LayoutDirection.LeftToRight)
    for d in ("178.22.122.100", "185.51.200.2", "10.202.10.202", "78.157.42.100", "localhost"): page.pro_direct_dns.addItem(d)
    page.pro_boot_dns = QLineEdit("1.1.1.1"); page.pro_boot_dns.setLayoutDirection(Qt.LayoutDirection.LeftToRight)

    g2a.addWidget(_lbl("معماری DNS:"), 0, 0); g2a.addWidget(page.pro_dns_arch, 0, 1)
    g2a.addWidget(_lbl("استراتژی IP:"), 0, 2); g2a.addWidget(page.pro_dns_strat, 0, 3)
    g2a.addWidget(_lbl("DNS اصلی:"), 1, 0); g2a.addWidget(page.pro_remote_dns, 1, 1)
    g2a.addWidget(_lbl("DNS رزرو:"), 1, 2); g2a.addWidget(page.pro_backup_dns, 1, 3)
    g2a.addWidget(_lbl("DNS مستقیم ایران:"), 2, 0); g2a.addWidget(page.pro_direct_dns, 2, 1)
    g2a.addWidget(_lbl("Bootstrap DNS:"), 2, 2); g2a.addWidget(page.pro_boot_dns, 2, 3)
    v2.addWidget(p2a)

    p2b, g2b = _make_card("تنظیمات تخصصی حالت دایرکت DNS")
    page.pro_direct_ip_pref = QComboBox()
    for lbl, val in (("ترجیح IPv4", "prefer_v4"), ("فقط IPv4", "v4_only"), ("ترجیح IPv6", "prefer_v6"), ("فقط IPv6", "v6_only")):
        page.pro_direct_ip_pref.addItem(_bidi(lbl), val)
    page.pro_direct_block_quic = StyledCheckBox(_bidi("بستن QUIC (UDP 443) در حالت دایرکت"))
    page.pro_direct_auto_mode = StyledCheckBox(_bidi("انتخاب خودکار متد و DNS دایرکت"))
    page.pro_direct_parallel = StyledCheckBox(_bidi("کوئری موازی DNS (Parallel Query)"))
    page.pro_direct_serve_stale = StyledCheckBox(_bidi("پاسخ فوری از کش منقضی (Serve-Stale)"))
    page.pro_direct_val_region = StyledCheckBox(_bidi("بررسی اصالت منطقه پاسخ (Validate Region)"))
    page.pro_direct_tg_xray = StyledCheckBox(_bidi("روت خودکار تلگرام از طریق کانفیگ Xray در حالت دایرکت"))

    g2b.addWidget(_lbl("ترجیح نسخه IP:"), 0, 0); g2b.addWidget(page.pro_direct_ip_pref, 0, 1)
    g2b.addWidget(page.pro_direct_block_quic, 0, 2, 1, 2)
    g2b.addWidget(page.pro_direct_auto_mode, 1, 0, 1, 2); g2b.addWidget(page.pro_direct_parallel, 1, 2, 1, 2)
    g2b.addWidget(page.pro_direct_serve_stale, 2, 0, 1, 2); g2b.addWidget(page.pro_direct_val_region, 2, 2, 1, 2)
    g2b.addWidget(page.pro_direct_tg_xray, 3, 0, 1, 4)
    v2.addWidget(p2b)

    p2c, g2c = _make_card("سپر ضد نشت، FakeDNS / EDNS / Hosts و بنچمارک زنده")
    page.pro_dns_hijack53 = StyledCheckBox(_bidi("ربایش اجباری پورت ۵۳ روی هسته"))
    page.pro_fakedns_chk = StyledCheckBox(_bidi("فعال‌سازی FakeDNS"))
    page.pro_dns_nofb_chk = StyledCheckBox(_bidi("ممنوعیت بازگشت به DNS مسموم سیستم"))
    page.pro_dns_nofb_match = StyledCheckBox(_bidi("قفل دامنه تطبیق‌یافته"))
    page.pro_dns_nocache_chk = StyledCheckBox(_bidi("غیرفعال‌سازی کش داخلی هسته"))
    page.pro_edns_ip = QLineEdit(""); page.pro_edns_ip.setLayoutDirection(Qt.LayoutDirection.LeftToRight); page.pro_edns_ip.setPlaceholderText("Optional EDNS Client IP")
    page.pro_fakedns_pool = QSpinBox(); page.pro_fakedns_pool.setRange(4096, 131072); page.pro_fakedns_pool.setSingleStep(4096); page.pro_fakedns_pool.setValue(65535)
    page.pro_dns_hosts = _ltr_edit("cloudflare-dns.com=1.1.1.1\ndns.google=8.8.8.8", height=42)
    page.btn_dns_bench = ActionPillButton("spark", _bidi("بنچمارک و تشخیص مسمومیت DNS"), variant=_NATIVE_GOLD_BTN)
    page.btn_dns_flush = ActionPillButton("refresh", _bidi("پاکسازی کش DNS (داخلی + ویندوز)"), variant=_NATIVE_GHOST_BTN)
    page.dns_lab_status = QLabel(_bidi("آماده بنچمارک زنده و تشخیص مسمومیت 10.10.34.x"))
    page.dns_lab_status.setStyleSheet("color: #34D399; font-size: 11px; font-weight: 600; background: transparent;")

    g2c.addWidget(page.pro_dns_hijack53, 0, 0, 1, 2); g2c.addWidget(page.pro_fakedns_chk, 0, 2, 1, 2)
    g2c.addWidget(page.pro_dns_nofb_chk, 1, 0, 1, 2); g2c.addWidget(page.pro_dns_nofb_match, 1, 2, 1, 2)
    g2c.addWidget(_lbl("EDNS Client IP:"), 2, 0); g2c.addWidget(page.pro_edns_ip, 2, 1)
    g2c.addWidget(_lbl("FakeDNS Pool:"), 2, 2); g2c.addWidget(page.pro_fakedns_pool, 2, 3)
    g2c.addWidget(_lbl("جدول Hosts:"), 3, 0); g2c.addWidget(page.pro_dns_hosts, 3, 1, 1, 3)
    g2c.addWidget(page.pro_dns_nocache_chk, 4, 0, 1, 4)
    dt_row = QHBoxLayout(); dt_row.setSpacing(8); dt_row.addWidget(page.btn_dns_bench, 1); dt_row.addWidget(page.btn_dns_flush, 1)
    g2c.addLayout(dt_row, 5, 0, 1, 4); g2c.addWidget(page.dns_lab_status, 6, 0, 1, 4)
    v2.addWidget(p2c); v2.addStretch(1)
    page.pro_tabs.addWidget(t2)

    # ========= TAB 2: هسته و فایروال =========
    t3 = QWidget(); v3 = QVBoxLayout(t3); v3.setContentsMargins(0, 6, 0, 6); v3.setSpacing(10)
    p3a, g3a = _make_card("پروتکل هسته Xray، TLS / Mux و تلگرام MTProto")
    page.pro_allow_lan = StyledCheckBox(_bidi("اشتراک شبکه محلی (Allow LAN)"))
    page.pro_block_quic = StyledCheckBox(_bidi("مسدودسازی QUIC (UDP 443)"))
    page.pro_sniff_on = StyledCheckBox(_bidi("فعال‌سازی Sniffing عمیق"))
    page.pro_sniff_ro = StyledCheckBox(_bidi("حالت routeOnly (محافظ تلگرام)"))
    page.pro_tg_mtproto_chk = StyledCheckBox(_bidi("مسیریابی اختصاصی دیتاسنترهای تلگرام (MTProto)"))
    page.pro_allow_insecure = StyledCheckBox(_bidi("پذیرش گواهی نامعتبر (AllowInsecure)"))
    page.pro_mux_on = StyledCheckBox(_bidi("فعال‌سازی Mux.Cool"))
    page.pro_mux_conc = QSpinBox(); page.pro_mux_conc.setRange(1, 32); page.pro_mux_conc.setValue(8)
    page.pro_fp_combo = QComboBox()
    for lbl, val in (("حفظ پیش‌فرض", "keep"), ("Chrome", "chrome"), ("Firefox", "firefox"), ("Safari", "safari"), ("iOS", "ios"), ("Android", "android"), ("Edge", "edge"), ("Randomized", "randomized")):
        page.pro_fp_combo.addItem(_bidi(lbl), val)
    page.pro_alpn_combo = QComboBox()
    for lbl, val in (("حفظ پیش‌فرض", "keep"), ("h2, http/1.1", "h2,http/1.1"), ("http/1.1", "http/1.1"), ("h2", "h2")):
        page.pro_alpn_combo.addItem(_bidi(lbl), val)
    page.pro_log_combo = QComboBox()
    for lbl, val in (("خطاها (error)", "error"), ("خاموش (none)", "none"), ("هشدار (warning)", "warning"), ("کامل (info)", "info")):
        page.pro_log_combo.addItem(_bidi(lbl), val)

    g3a.addWidget(page.pro_allow_lan, 0, 0, 1, 2); g3a.addWidget(page.pro_block_quic, 0, 2, 1, 2)
    g3a.addWidget(page.pro_sniff_on, 1, 0, 1, 2); g3a.addWidget(page.pro_sniff_ro, 1, 2, 1, 2)
    g3a.addWidget(page.pro_tg_mtproto_chk, 2, 0, 1, 2); g3a.addWidget(page.pro_allow_insecure, 2, 2, 1, 2)
    g3a.addWidget(page.pro_mux_on, 3, 0, 1, 2); g3a.addWidget(_lbl("کانال Mux:"), 3, 2); g3a.addWidget(page.pro_mux_conc, 3, 3)
    g3a.addWidget(_lbl("uTLS Fingerprint:"), 4, 0); g3a.addWidget(page.pro_fp_combo, 4, 1)
    al_r = QHBoxLayout(); al_r.setSpacing(6); al_r.addWidget(page.pro_alpn_combo, 1); al_r.addWidget(page.pro_log_combo, 1)
    g3a.addWidget(_lbl("ALPN / سطح لاگ:"), 4, 2); g3a.addLayout(al_r, 4, 3)
    v3.addWidget(p3a)

    p3b, g3b = _make_card("فایروال و مسیریابی ACL")
    page.pro_route_strat = QComboBox()
    for lbl, val in (("IPIfNonMatch (هوشمند)", "IPIfNonMatch"), ("AsIs (فقط دامنه)", "AsIs"), ("IPOnDemand", "IPOnDemand")):
        page.pro_route_strat.addItem(_bidi(lbl), val)
    page.pro_block_ads = StyledCheckBox(_bidi("مسدودسازی تبلیغات (Ads)"))
    page.pro_bypass_lan = StyledCheckBox(_bidi("معافیت شبکه محلی (LAN)"))
    page.pro_proxy_rules = _ltr_edit("gemini.google.com\nopenai.com", height=44)
    page.pro_direct_rules = _ltr_edit("digikala.com\n192.168.1.0/24", height=44)
    page.pro_block_rules = _ltr_edit("doubleclick.net", height=38)

    g3b.addWidget(_lbl("استراتژی مسیر:"), 0, 0); g3b.addWidget(page.pro_route_strat, 0, 1)
    g3b.addWidget(page.pro_block_ads, 0, 2); g3b.addWidget(page.pro_bypass_lan, 0, 3)
    g3b.addWidget(_lbl("Force-Proxy:"), 1, 0); g3b.addWidget(page.pro_proxy_rules, 1, 1, 1, 3)
    g3b.addWidget(_lbl("Direct:"), 2, 0); g3b.addWidget(page.pro_direct_rules, 2, 1, 1, 3)
    g3b.addWidget(_lbl("Block:"), 3, 0); g3b.addWidget(page.pro_block_rules, 3, 1, 1, 3)
    v3.addWidget(p3b); v3.addStretch(1)
    page.pro_tabs.addWidget(t3)

    # ========= TAB 3: سوکت، MTU و فرگمنت =========
    t4 = QWidget(); v4 = QVBoxLayout(t4); v4.setContentsMargins(0, 6, 0, 6); v4.setSpacing(10)
    p4a, g4a = _make_card("تیونینگ سوکت لایه ۴ و یافتن خودکار بهترین MTU")
    page.pro_tun_mtu = QSpinBox(); page.pro_tun_mtu.setRange(1200, 1500); page.pro_tun_mtu.setValue(1280)
    page.pro_tcp_mss = QSpinBox(); page.pro_tcp_mss.setRange(0, 1460); page.pro_tcp_mss.setSpecialValueText("خودکار"); page.pro_tcp_mss.setValue(1220)
    page.pro_rcvbuf_kb = QSpinBox(); page.pro_rcvbuf_kb.setRange(64, 1024); page.pro_rcvbuf_kb.setSingleStep(32); page.pro_rcvbuf_kb.setSuffix(" KB"); page.pro_rcvbuf_kb.setValue(256)
    page.pro_sndbuf_kb = QSpinBox(); page.pro_sndbuf_kb.setRange(32, 512); page.pro_sndbuf_kb.setSingleStep(16); page.pro_sndbuf_kb.setSuffix(" KB"); page.pro_sndbuf_kb.setValue(96)
    page.pro_keepalive_sec = QSpinBox(); page.pro_keepalive_sec.setRange(0, 300); page.pro_keepalive_sec.setSuffix(" ثانیه"); page.pro_keepalive_sec.setValue(30)
    page.pro_nodelay_chk = StyledCheckBox(_bidi("TCP_NODELAY (کاهش تاخیر)"))
    page.pro_tfo_chk = StyledCheckBox(_bidi("TCP Fast Open (TFO)"))
    page.btn_mtu_finder = ActionPillButton("spark", _bidi("تست و تنظیم بهترین MTU"), variant=_NATIVE_GOLD_BTN)
    page.mtu_finder_lbl = QLabel(_bidi("پیش‌فرض بهینه: MTU=1280 / MSS=1220"))
    page.mtu_finder_lbl.setStyleSheet("color: #34D399; font-size: 11.5px; font-weight: 600; background: transparent;")

    g4a.addWidget(_lbl("TUN MTU:"), 0, 0); g4a.addWidget(page.pro_tun_mtu, 0, 1)
    g4a.addWidget(_lbl("TCP MSS:"), 0, 2); g4a.addWidget(page.pro_tcp_mss, 0, 3)
    g4a.addWidget(_lbl("SO_RCVBUF:"), 1, 0); g4a.addWidget(page.pro_rcvbuf_kb, 1, 1)
    g4a.addWidget(_lbl("SO_SNDBUF:"), 1, 2); g4a.addWidget(page.pro_sndbuf_kb, 1, 3)
    g4a.addWidget(_lbl("KeepAlive:"), 2, 0); g4a.addWidget(page.pro_keepalive_sec, 2, 1)
    g4a.addWidget(page.pro_nodelay_chk, 2, 2); g4a.addWidget(page.pro_tfo_chk, 2, 3)
    g4a.addWidget(page.btn_mtu_finder, 3, 0, 1, 2); g4a.addWidget(page.mtu_finder_lbl, 3, 2, 1, 2)
    v4.addWidget(p4a)

    p4b, g4b = _make_card("موتور فرگمنت زنده FinalMask (JSON) و Xray TLS Fragment")
    page.pro_finalmask_chk = StyledCheckBox(_bidi("فعال‌سازی FinalMask Fragment (اعمال زنده روی بریج)"))
    page.pro_finalmask_edit = _ltr_edit('{"tcp":[{"type":"fragment","settings":{"packets":"tlshello","length":"10-30","delay":"5-15","maxSplit":64}}]}', height=56)
    page.btn_finalmask_apply = ActionPillButton("check", _bidi("اعتبارسنجی و اعمال زنده FinalMask"), variant=_NATIVE_GREEN_BTN)
    page.finalmask_status_lbl = QLabel(_bidi("آماده اعتبارسنجی قالب FinalMask JSON"))
    page.finalmask_status_lbl.setStyleSheet("color: #9CA3AF; font-size: 11px; background: transparent;")
    page.pro_frag_chk = StyledCheckBox(_bidi("فرگمنت بومی Xray TLS"))
    page.pro_frag_pkts = QComboBox(); page.pro_frag_pkts.setLayoutDirection(Qt.LayoutDirection.LeftToRight)
    for v in ("tlshello", "1-3", "1-2", "1-5"): page.pro_frag_pkts.addItem(v)
    page.pro_frag_len = QLineEdit("10-30"); page.pro_frag_len.setLayoutDirection(Qt.LayoutDirection.LeftToRight)
    page.pro_frag_int = QLineEdit("5-15"); page.pro_frag_int.setLayoutDirection(Qt.LayoutDirection.LeftToRight)

    g4b.addWidget(page.pro_finalmask_chk, 0, 0, 1, 4)
    g4b.addWidget(page.pro_finalmask_edit, 1, 0, 1, 4)
    g4b.addWidget(page.btn_finalmask_apply, 2, 0, 1, 2); g4b.addWidget(page.finalmask_status_lbl, 2, 2, 1, 2)
    g4b.addWidget(page.pro_frag_chk, 3, 0, 1, 2)
    fr_r = QHBoxLayout(); fr_r.setSpacing(6); fr_r.addWidget(page.pro_frag_pkts); fr_r.addWidget(page.pro_frag_len); fr_r.addWidget(page.pro_frag_int)
    g4b.addLayout(fr_r, 3, 2, 1, 2)
    v4.addWidget(p4b); v4.addStretch(1)
    page.pro_tabs.addWidget(t4)

    # ========= TAB 4: تفکیک برنامه‌ها =========
    t5 = QWidget(); v5 = QVBoxLayout(t5); v5.setContentsMargins(0, 6, 0, 6); v5.setSpacing(8)
    pa_bar = QHBoxLayout(); pa_bar.setSpacing(8)
    page.btn_perapp_import_v2 = ActionPillButton("spark", _bidi("ایمپورت لیست Per-App (v2rayNG)"), variant=_NATIVE_GOLD_BTN)
    page.btn_perapp_export_v2 = ActionPillButton("check", _bidi("اکسپورت لیست Per-App (v2rayNG)"), variant=_NATIVE_GREEN_BTN)
    pa_bar.addWidget(page.btn_perapp_import_v2, 1); pa_bar.addWidget(page.btn_perapp_export_v2, 1)
    v5.addLayout(pa_bar)
    if legacy_per_app_widget is not None:
        legacy_per_app_widget.setParent(t5); legacy_per_app_widget.setVisible(True); v5.addWidget(legacy_per_app_widget, 1)
    else:
        v5.addStretch(1)
    page.pro_tabs.addWidget(t5)

    # ========= TAB 5: بک‌آپ و بازیابی =========
    t6 = QWidget(); v6 = QVBoxLayout(t6); v6.setContentsMargins(0, 6, 0, 6); v6.setSpacing(10)
    p6, g6 = _make_card("پشتیبان‌گیری و بازیابی کامل (Full JSON Backup / Restore)")
    page.btn_backup_export_file = ActionPillButton("check", _bidi("خروجی فایل JSON"), variant=_NATIVE_GREEN_BTN)
    page.btn_backup_copy_clip = ActionPillButton("spark", _bidi("کپی بک‌آپ در کلیپ‌بورد"), variant=_NATIVE_GHOST_BTN)
    page.btn_backup_import_file = ActionPillButton("refresh", _bidi("بازیابی از فایل JSON"), variant=_NATIVE_GOLD_BTN)
    page.btn_backup_paste_clip = ActionPillButton("refresh", _bidi("بازیابی از کلیپ‌بورد"), variant=_NATIVE_GHOST_BTN)
    page.backup_status_lbl = QLabel(_bidi("شامل تمام کانفیگ‌ها، اشتراک‌ها، تنظیمات، قفل متد، پروفایل‌های DNS و حافظه شبکه"))
    page.backup_status_lbl.setStyleSheet("color: #9CA3AF; font-size: 11.5px; background: transparent;")
    g6.addWidget(page.btn_backup_export_file, 0, 0); g6.addWidget(page.btn_backup_copy_clip, 0, 1)
    g6.addWidget(page.btn_backup_import_file, 0, 2); g6.addWidget(page.btn_backup_paste_clip, 0, 3)
    g6.addWidget(page.backup_status_lbl, 1, 0, 1, 4)
    v6.addWidget(p6); v6.addStretch(1)
    page.pro_tabs.addWidget(t6)

    # Footer bar
    foot_card = NeuCard(page)
    foot = QHBoxLayout(foot_card); foot.setContentsMargins(14, 9, 14, 9); foot.setSpacing(8)
    page.pro_status_lbl = QLabel(_bidi("آماده ذخیره و اعمال تنظیمات"))
    page.pro_status_lbl.setStyleSheet("color: #9CA3AF; font-size: 11.5px; background: transparent;")
    page.btn_pro_save = ActionPillButton("check", _bidi("ذخیره تنظیمات"), variant=_NATIVE_GREEN_BTN)
    page.btn_pro_hotreload = ActionPillButton("spark", _bidi("ذخیره و اعمال فوری"), variant=_NATIVE_GOLD_BTN)
    page.btn_pro_reset = ActionPillButton("refresh", _bidi("بازنشانی پیش‌فرض"), variant=_NATIVE_GHOST_BTN)
    foot.addWidget(page.pro_status_lbl, 1)
    foot.addWidget(page.btn_pro_save); foot.addWidget(page.btn_pro_hotreload); foot.addWidget(page.btn_pro_reset)
    main_lay.addWidget(foot_card)

    # Wire signals
    page.btn_pro_save.clicked.connect(lambda: page._emit_pro_settings_save(hot_reload=False))
    page.btn_pro_hotreload.clicked.connect(lambda: page._emit_pro_settings_save(hot_reload=True))
    page.btn_pro_reset.clicked.connect(lambda: page._apply_pro_preset("balanced", auto_save=True))
    page.btn_preset_balanced.clicked.connect(lambda: page._apply_pro_preset("balanced", auto_save=True))
    page.btn_preset_gaming.clicked.connect(lambda: page._apply_pro_preset("gaming", auto_save=True))
    page.pro_theme_combo.currentIndexChanged.connect(lambda _i: page.ui_theme_changed.emit(str(page.pro_theme_combo.currentData() or "neumorphic"), False))
    page.btn_dns_bench.clicked.connect(lambda: page.dns_benchmark_requested.emit())
    page.btn_dns_flush.clicked.connect(lambda: page.dns_flush_requested.emit())
    page.dns_benchmark_finished.connect(page._on_dns_benchmark_finished_ui)
    page.btn_clear_carrier_mem.clicked.connect(lambda: page.carrier_memory_clear_requested.emit())
    page.btn_backup_export_file.clicked.connect(lambda: page.backup_export_file_requested.emit())
    page.btn_backup_copy_clip.clicked.connect(lambda: page.backup_copy_clip_requested.emit())
    page.btn_backup_import_file.clicked.connect(lambda: page.backup_import_file_requested.emit())
    page.btn_backup_paste_clip.clicked.connect(lambda: page.backup_paste_clip_requested.emit())
    page.btn_mtu_finder.clicked.connect(lambda: page.mtu_finder_requested.emit())
    page.mtu_finder_finished.connect(page._on_mtu_finder_finished_ui)
    page.btn_finalmask_apply.clicked.connect(lambda: page.finalmask_apply_requested.emit(bool(page.pro_finalmask_chk.isChecked()), page.pro_finalmask_edit.toPlainText().strip()))
    page.btn_perapp_import_v2.clicked.connect(lambda: page.perapp_v2rayng_import_requested.emit())
    page.btn_perapp_export_v2.clicked.connect(lambda: page.perapp_v2rayng_export_requested.emit())


def _is_fa(widget=None) -> bool:
    if widget is not None and hasattr(widget, '_ui_is_fa'):
        return bool(widget._ui_is_fa)
    from alan_dpi.ui.animated_widgets import is_app_persian
    return is_app_persian(widget)


def _is_light(widget=None) -> bool:
    if widget is not None and hasattr(widget, '_ui_is_light'):
        return bool(widget._ui_is_light)
    from alan_dpi.ui.animated_widgets import is_glass_light_mode
    return is_glass_light_mode(widget)


def _is_glass() -> bool:
    from alan_dpi.ui.animated_widgets import get_global_ui_visual_style
    return get_global_ui_visual_style() == "glassmorphism"


def _tr(widget, fa_text: str, en_text: str) -> str:
    return _bidi(fa_text) if _is_fa(widget) else str(en_text)


def _ltr_iso(text: str) -> str:
    return "\u2066" + str(text or "") + "\u2069"


def _code_editor_qss(is_light: bool, is_glass: bool) -> str:
    from alan_dpi.ui.theme_orchestrator import get_tokens
    tk = get_tokens('glassmorphism' if is_glass else 'neumorphic', bool(is_light))
    return (
        f'QPlainTextEdit {{ background-color: {tk.bg_code}; color: {tk.text_primary}; '
        f'border: 1.5px solid {tk.border_subtle}; border-radius: 11px; padding: 8px 11px; '
        f'font-family: "JetBrains Mono", "Consolas", monospace; font-size: 11.5px; '
        f'selection-background-color: {tk.bg_popup_sel}; selection-color: {tk.accent_text}; }} '
        f'QPlainTextEdit:hover {{ border: 1.5px solid {tk.border_strong}; background-color: {tk.bg_input_hover}; }} '
        f'QPlainTextEdit:focus {{ border: 1.5px solid {tk.border_focus}; background-color: {tk.bg_input_focus}; }}'
    )


def build_neumorphic_widget_polish_qss(is_light: bool = False) -> str:
    """Mode-aware QSS for v1.8 inputs, tables & menus in Neumorphism (fixes dark boxes in Light Neumorphism!)."""
    if is_light:
        return """
            QComboBox, QSpinBox, QLineEdit, QPlainTextEdit {
                background-color: #FFFFFF;
                color: #0F172A;
                border: 1.5px solid #B8C5D6;
                border-radius: 10px;
                padding: 5px 10px;
            }
            QComboBox:hover, QSpinBox:hover, QLineEdit:hover, QPlainTextEdit:hover {
                border: 1.5px solid #D97706;
                background-color: #FFFDF8;
            }
            QComboBox:focus, QSpinBox:focus, QLineEdit:focus, QPlainTextEdit:focus {
                border: 2px solid #D97706;
            }
            QComboBox::drop-down { border: none; background: transparent; width: 22px; }
            QComboBox QAbstractItemView {
                background-color: #FFFFFF;
                color: #0F172A;
                border: 1px solid #CBD5E1;
                border-radius: 9px;
                selection-background-color: rgba(245, 208, 107, 0.34);
                selection-color: #0F172A;
            }
            QTableWidget {
                background-color: #F8FAFC;
                alternate-background-color: #EEF3F9;
                color: #0F172A;
                border: 1.5px solid #CBD5E1;
                border-radius: 12px;
                gridline-color: #DCE4EE;
            }
            QTableWidget::item:hover { background-color: rgba(245, 208, 107, 0.20); }
            QTableWidget::item:selected { background-color: rgba(245, 208, 107, 0.36); color: #0F172A; }
            QHeaderView::section {
                background-color: #E7EEF6;
                color: #78350F;
                border: none;
                border-bottom: 1.5px solid #CBD5E1;
                padding: 7px 6px;
                font-weight: 700;
            }
            QMenu {
                background-color: #FFFFFF;
                color: #0F172A;
                border: 1.5px solid #CBD5E1;
                border-radius: 10px;
                padding: 6px 4px;
            }
            QMenu::item { background: transparent; color: #0F172A; padding: 7px 22px 7px 14px; border-radius: 6px; font-weight: 600; }
            QMenu::item:selected { background-color: rgba(245, 208, 107, 0.34); color: #78350F; }
            QMenu::separator { height: 1px; background: #E2E8F0; margin: 4px 10px; }
        """
    return """
        QComboBox, QSpinBox, QLineEdit, QPlainTextEdit {
            background-color: #101622;
            color: #F8FAFC;
            border: 1.5px solid #2A3549;
            border-radius: 10px;
            padding: 5px 10px;
        }
        QComboBox:hover, QSpinBox:hover, QLineEdit:hover, QPlainTextEdit:hover {
            border: 1.5px solid rgba(245, 208, 107, 0.65);
            background-color: #141C2B;
        }
        QComboBox:focus, QSpinBox:focus, QLineEdit:focus, QPlainTextEdit:focus {
            border: 2px solid #F5D06B;
        }
        QComboBox::drop-down { border: none; background: transparent; width: 22px; }
        QComboBox QAbstractItemView {
            background-color: #111723;
            color: #F8FAFC;
            border: 1px solid rgba(245, 208, 107, 0.48);
            border-radius: 9px;
            selection-background-color: rgba(245, 208, 107, 0.24);
            selection-color: #FEF3C7;
        }
        QTableWidget {
            background-color: #0D121B;
            alternate-background-color: #121825;
            color: #F1F5F9;
            border: 1.5px solid #242E42;
            border-radius: 12px;
            gridline-color: rgba(255, 255, 255, 0.06);
        }
        QTableWidget::item:hover { background-color: rgba(245, 208, 107, 0.14); }
        QTableWidget::item:selected { background-color: rgba(245, 208, 107, 0.24); color: #FFFBEB; }
        QHeaderView::section {
            background-color: #151C2B;
            color: #F5D06B;
            border: none;
            border-bottom: 1.5px solid rgba(245, 208, 107, 0.28);
            padding: 7px 6px;
            font-weight: 700;
        }
        QMenu {
            background-color: #111620;
            color: #F8FAFC;
            border: 1.5px solid rgba(245, 208, 107, 0.52);
            border-radius: 10px;
            padding: 6px 4px;
        }
        QMenu::item { background: transparent; color: #F8FAFC; padding: 7px 22px 7px 14px; border-radius: 6px; font-weight: 600; }
        QMenu::item:selected { background-color: rgba(245, 208, 107, 0.24); color: #FDE68A; }
        QMenu::separator { height: 1px; background: rgba(255, 255, 255, 0.14); margin: 4px 10px; }
    """


def build_glassmorphism_stylesheet(is_light: bool = False) -> str:
    """High-contrast Dual-Mode Frosted Glass QSS (clear Obsidian-Gold Dark + readable frosted white Light)."""
    if is_light:
        return """
            QMainWindow, QDialog { background: transparent; color: #0F172A; }
            QWidget#CentralRoot, QStackedWidget, QScrollArea, QScrollArea > QWidget > QWidget { background: transparent; border: none; }
            QLabel { background: transparent; color: #0F172A; }
            QComboBox, QSpinBox, QLineEdit, QPlainTextEdit {
                background: rgba(255, 255, 255, 0.86);
                color: #0F172A;
                border: 1.5px solid rgba(110, 134, 168, 0.72);
                border-radius: 10px;
                padding: 5px 10px;
            }
            QComboBox:hover, QSpinBox:hover, QLineEdit:hover, QPlainTextEdit:hover {
                background: rgba(255, 255, 255, 0.96);
                border: 1.5px solid rgba(208, 150, 42, 0.88);
            }
            QComboBox:focus, QSpinBox:focus, QLineEdit:focus, QPlainTextEdit:focus {
                background: #FFFFFF;
                border: 2px solid #D97706;
            }
            QComboBox::drop-down { border: none; background: transparent; width: 22px; }
            QComboBox QAbstractItemView {
                background: rgba(252, 254, 255, 0.98);
                color: #0F172A;
                border: 1px solid rgba(110, 134, 168, 0.72);
                border-radius: 10px;
                selection-background-color: rgba(240, 180, 76, 0.34);
                selection-color: #0F172A;
            }
            QPushButton {
                background: rgba(255, 255, 255, 0.80);
                color: #0F172A;
                border: 1px solid rgba(110, 134, 168, 0.70);
                border-radius: 10px;
                padding: 5px 11px;
                font-weight: 700;
            }
            QPushButton:hover {
                background: rgba(255, 247, 218, 0.92);
                border: 1px solid #D97706;
                color: #78350F;
            }
            QTableWidget {
                background: rgba(255, 255, 255, 0.86);
                alternate-background-color: rgba(232, 240, 250, 0.72);
                color: #0F172A;
                border: 1.5px solid rgba(130, 152, 184, 0.72);
                border-radius: 12px;
                gridline-color: rgba(148, 163, 184, 0.28);
            }
            QTableWidget::item:hover { background: rgba(240, 180, 76, 0.24); }
            QTableWidget::item:selected { background: rgba(240, 180, 76, 0.40); color: #0F172A; }
            QHeaderView::section {
                background: rgba(241, 246, 252, 0.94);
                color: #78350F;
                border: none;
                border-bottom: 1.5px solid rgba(148, 168, 198, 0.55);
                padding: 7px 6px;
                font-weight: 700;
            }
            QMenu { background-color: #F8FAFC; color: #0F172A; border: 1.5px solid rgba(110, 134, 168, 0.82); border-radius: 10px; padding: 6px 4px; }
            QMenu::item { background: transparent; color: #0F172A; padding: 7px 22px 7px 14px; border-radius: 6px; font-weight: 600; }
            QMenu::item:selected { background: rgba(245, 208, 107, 0.38); color: #78350F; }
            QMenu::separator { height: 1px; background: rgba(15, 23, 42, 0.14); margin: 4px 10px; }
            QScrollBar:vertical { background: rgba(15, 23, 42, 0.05); width: 8px; border-radius: 4px; }
            QScrollBar::handle:vertical { background: rgba(148, 163, 184, 0.70); border-radius: 4px; min-height: 28px; }
        """
    return """
        QMainWindow, QDialog { background: transparent; color: #F8FAFC; }
        QWidget#CentralRoot, QStackedWidget, QScrollArea, QScrollArea > QWidget > QWidget { background: transparent; border: none; }
        QComboBox, QSpinBox, QLineEdit, QPlainTextEdit {
            background: rgba(10, 14, 22, 0.62);
            color: #F8FAFC;
            border: 1.5px solid rgba(255, 255, 255, 0.22);
            border-radius: 10px;
            padding: 5px 10px;
        }
        QComboBox:hover, QSpinBox:hover, QLineEdit:hover, QPlainTextEdit:hover {
            background: rgba(16, 22, 34, 0.78);
            border: 1.5px solid rgba(245, 208, 107, 0.68);
        }
        QComboBox:focus, QSpinBox:focus, QLineEdit:focus, QPlainTextEdit:focus {
            background: rgba(16, 22, 34, 0.90);
            border: 2px solid #F5D06B;
        }
        QComboBox::drop-down { border: none; background: transparent; width: 22px; }
        QComboBox QAbstractItemView {
            background: rgba(10, 13, 20, 0.97);
            color: #F8FAFC;
            border: 1px solid rgba(245, 208, 107, 0.52);
            border-radius: 10px;
            selection-background-color: rgba(245, 208, 107, 0.26);
        }
        QPushButton {
            background: rgba(255, 255, 255, 0.09);
            color: #F8FAFC;
            border: 1px solid rgba(255, 255, 255, 0.22);
            border-radius: 10px;
            padding: 5px 11px;
            font-weight: 700;
        }
        QPushButton:hover {
            background: rgba(245, 208, 107, 0.18);
            border: 1px solid rgba(245, 208, 107, 0.68);
            color: #FEF3C7;
        }
        QTableWidget {
            background: rgba(10, 12, 18, 0.44);
            alternate-background-color: rgba(255, 255, 255, 0.035);
            color: #F1F5F9;
            border: 1.5px solid rgba(255, 255, 255, 0.18);
            border-radius: 12px;
            gridline-color: rgba(255, 255, 255, 0.07);
        }
        QTableWidget::item:hover { background: rgba(245, 208, 107, 0.16); }
        QTableWidget::item:selected { background: rgba(245, 208, 107, 0.26); color: #FFFBEB; }
        QHeaderView::section {
            background: rgba(18, 22, 32, 0.78);
            color: #F5D06B;
            border: none;
            border-bottom: 1.5px solid rgba(245, 208, 107, 0.30);
            padding: 7px 6px;
            font-weight: 700;
        }
        QMenu { background-color: #10141D; color: #F8FAFC; border: 1.5px solid rgba(245, 208, 107, 0.55); border-radius: 10px; padding: 6px 4px; }
        QMenu::item { background: transparent; color: #F8FAFC; padding: 7px 22px 7px 14px; border-radius: 6px; font-weight: 600; }
        QMenu::item:selected { background: rgba(245, 208, 107, 0.25); color: #FDE68A; }
        QMenu::separator { height: 1px; background: rgba(255, 255, 255, 0.14); margin: 4px 10px; }
        QScrollBar:vertical { background: rgba(255, 255, 255, 0.04); width: 8px; border-radius: 4px; }
        QScrollBar::handle:vertical { background: rgba(245, 208, 107, 0.42); border-radius: 4px; min-height: 28px; }
    """


def _styled_popup_menu(parent_w):
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QMenu
    m = QMenu(parent_w)
    fa = _is_fa(parent_w)
    light = _is_light(parent_w)
    m.setLayoutDirection(Qt.LayoutDirection.RightToLeft if fa else Qt.LayoutDirection.LeftToRight)
    if light:
        m.setStyleSheet(
            "QMenu { background-color: #FFFFFF; color: #0F172A; border: 1.5px solid #B8C5D6; border-radius: 11px; padding: 6px 5px; }"
            "QMenu::item { background: transparent; color: #0F172A; padding: 7px 18px; border-radius: 7px; font-weight: 600; font-size: 12px; }"
            "QMenu::item:selected { background: rgba(245, 208, 107, 0.36); color: #78350F; }"
            "QMenu::separator { height: 1px; background: #E2E8F0; margin: 5px 10px; }"
        )
    else:
        m.setStyleSheet(
            "QMenu { background-color: #111622; color: #F8FAFC; border: 1.5px solid rgba(245, 208, 107, 0.55); border-radius: 11px; padding: 6px 5px; }"
            "QMenu::item { background: transparent; color: #F8FAFC; padding: 7px 18px; border-radius: 7px; font-weight: 600; font-size: 12px; }"
            "QMenu::item:selected { background: rgba(245, 208, 107, 0.25); color: #FDE68A; }"
            "QMenu::separator { height: 1px; background: rgba(255, 255, 255, 0.12); margin: 5px 10px; }"
        )
    return m


class ConfigPickerDialog(QDialog):
    """Theme- & Language-aware single/multi Config Picker for flexible IP cloning."""

    def __init__(self, parent=None, configs=None, multi: bool = False, title: str = ""):
        super().__init__(parent)
        from PySide6.QtCore import Qt
        from PySide6.QtWidgets import QHBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem, QVBoxLayout

        fa = _is_fa(parent)
        light = _is_light(parent)
        self._apply_win_titlebar(light)
        self.setLayoutDirection(Qt.LayoutDirection.RightToLeft if fa else Qt.LayoutDirection.LeftToRight)
        t_txt = title or (_tr(parent, "انتخاب چند کانفیگ هدف", "Select Target Configs") if multi else _tr(parent, "انتخاب یک کانفیگ هدف", "Select Target Config"))
        self.setWindowTitle(t_txt)
        self.resize(540, 420)
        self._multi = bool(multi)
        self._configs = list(configs or [])
        self.selected_uids = []

        if light:
            self.setStyleSheet(
                "QDialog { background: #EEF3F9; color: #0F172A; }"
                "QLabel { color: #1E293B; font-size: 12px; background: transparent; }"
                "QLineEdit { background: #FFFFFF; color: #0F172A; border: 1.5px solid #B8C5D6; border-radius: 9px; padding: 6px 10px; }"
                "QListWidget { background: #FFFFFF; color: #0F172A; border: 1.5px solid #CBD5E1; border-radius: 10px; padding: 4px; font-size: 12px; }"
                "QListWidget::item { padding: 7px 8px; border-radius: 6px; }"
                "QListWidget::item:selected { background: rgba(245,208,107,0.34); color: #78350F; }"
            )
        else:
            self.setStyleSheet(
                "QDialog { background: #0E121B; color: #F1F5F9; }"
                "QLabel { color: #CBD5E1; font-size: 12px; background: transparent; }"
                "QLineEdit { background: #151B28; color: #F8FAFC; border: 1.5px solid #2D3950; border-radius: 9px; padding: 6px 10px; }"
                "QListWidget { background: #101520; color: #F1F5F9; border: 1.5px solid #242F44; border-radius: 10px; padding: 4px; font-size: 12px; }"
                "QListWidget::item { padding: 7px 8px; border-radius: 6px; }"
                "QListWidget::item:selected { background: rgba(245,208,107,0.24); color: #FDE68A; }"
            )

        lay = QVBoxLayout(self); lay.setContentsMargins(14, 12, 14, 12); lay.setSpacing(8)
        hdr = QLabel(t_txt)
        hdr.setStyleSheet(f"color: {'#92400E' if light else '#F5D06B'}; font-size: 13.5px; font-weight: 800;")
        lay.addWidget(hdr)

        self.search_edit = QLineEdit()
        self.search_edit.setPlaceholderText(_tr(parent, "جستجوی نام یا هاست کانفیگ...", "Search config name or host..."))
        lay.addWidget(self.search_edit)

        self.list_w = QListWidget()
        for cfg in self._configs:
            txt = f"{cfg.get('name','Config')}   [{cfg.get('protocol','')} · {cfg.get('host','')}:{cfg.get('port',443)}]"
            it = QListWidgetItem(txt)
            it.setData(Qt.ItemDataRole.UserRole, str(cfg.get("uid") or ""))
            if multi:
                it.setFlags(it.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                it.setCheckState(Qt.CheckState.Unchecked)
            self.list_w.addItem(it)
        lay.addWidget(self.list_w, 1)

        row = QHBoxLayout(); row.setSpacing(8)
        if multi:
            btn_all = ActionPillButton("check", _tr(parent, "انتخاب همه", "Select All"), variant=_NATIVE_GHOST_BTN)
            btn_all.clicked.connect(self._check_all)
            row.addWidget(btn_all)
        btn_ok = ActionPillButton("check", _tr(parent, "تایید و کلون", "Confirm & Clone"), variant=_NATIVE_GOLD_BTN)
        btn_cancel = ActionPillButton("refresh", _tr(parent, "انصراف", "Cancel"), variant=_NATIVE_GHOST_BTN)
        row.addStretch(1); row.addWidget(btn_ok); row.addWidget(btn_cancel)
        lay.addLayout(row)

        self.search_edit.textChanged.connect(self._filter)
        btn_ok.clicked.connect(self._accept_selection)
        btn_cancel.clicked.connect(self.reject)
        if not multi:
            self.list_w.itemDoubleClicked.connect(lambda _it: self._accept_selection())

    def _apply_win_titlebar(self, is_light: bool) -> None:
        if os.name != "nt":
            return
        try:
            import ctypes
            hwnd = int(self.winId())
            val = ctypes.c_int(0 if is_light else 1)
            for attr in (20, 19):
                ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, attr, ctypes.byref(val), ctypes.sizeof(val))
        except Exception:
            pass

    def _filter(self, q: str) -> None:
        ql = str(q or "").strip().lower()
        for i in range(self.list_w.count()):
            it = self.list_w.item(i)
            it.setHidden(bool(ql) and ql not in (it.text() or "").lower())

    def _check_all(self) -> None:
        from PySide6.QtCore import Qt
        for i in range(self.list_w.count()):
            it = self.list_w.item(i)
            if not it.isHidden():
                it.setCheckState(Qt.CheckState.Checked)

    def _accept_selection(self) -> None:
        from PySide6.QtCore import Qt
        uids = []
        if self._multi:
            for i in range(self.list_w.count()):
                it = self.list_w.item(i)
                if it.checkState() == Qt.CheckState.Checked:
                    uids.append(str(it.data(Qt.ItemDataRole.UserRole) or ""))
        else:
            it = self.list_w.currentItem()
            if it is not None:
                uids.append(str(it.data(Qt.ItemDataRole.UserRole) or ""))
        if uids:
            self.selected_uids = [u for u in uids if u]
            self.accept()


class IpDetailsDialog(QDialog):
    """
    Beautified, Tabular, Theme-Synchronized Per-IP Technical Inspector (Dark/Light × Neu/Glass × FA/EN):
      - Hero Summary Card with Endpoint, Datacenter/POP, Ping, DL/UL & Stage badges
      - Native SegmentedControl with 2 structured tables:
          0) مشخصات فنی کامل / Technical Specs (Key | Value table)
          1) هدرهای پاسخ سرور / Server Response Headers (Header | Value table)
      - Direct Copy IP:Port, Copy IP, Copy JSON, Clone & Close actions
    """

    clone_requested = Signal(dict, str)

    def __init__(self, row: dict, parent=None):
        super().__init__(parent)
        from PySide6.QtCore import Qt
        from PySide6.QtGui import QColor, QFont
        from PySide6.QtWidgets import (
            QAbstractItemView, QApplication, QHBoxLayout, QHeaderView,
            QLabel, QStackedWidget, QTableWidget, QTableWidgetItem, QVBoxLayout,
        )

        self._row = dict(row or {})
        self._fa = _is_fa(parent)
        self._light = _is_light(parent)
        self._glass = _is_glass()
        self._apply_win_titlebar(self._light)
        self.setLayoutDirection(Qt.LayoutDirection.RightToLeft if self._fa else Qt.LayoutDirection.LeftToRight)

        ep = str(self._row.get("endpoint") or f"{self._row.get('ip','')}:{self._row.get('port',443)}")
        self.setWindowTitle((f"جزئیات کامل IP — {ep}") if self._fa else f"IP Details — {ep}")
        self.resize(720, 590)

        if self._glass:
            from alan_dpi.ui.animated_widgets import build_window_frosted_backdrops
            build_window_frosted_backdrops(self, is_light=self._light)
            self.setStyleSheet(build_glassmorphism_stylesheet(is_light=self._light))
        elif self._light:
            self.setStyleSheet("QDialog { background: #E9EFF7; color: #0F172A; } QLabel { background: transparent; color: #0F172A; }" + build_neumorphic_widget_polish_qss(True))
        else:
            self.setStyleSheet("QDialog { background: #0C1018; color: #F1F5F9; } QLabel { background: transparent; color: #F1F5F9; }" + build_neumorphic_widget_polish_qss(False))

        fg_main = "#0F172A" if self._light else "#F8FAFC"
        fg_sub = "#475569" if self._light else "#94A3B8"
        fg_gold = "#92400E" if self._light else "#F5D06B"
        fg_em = "#047857" if self._light else "#34D399"
        fg_cy = "#0369A1" if self._light else "#38BDF8"

        lay = QVBoxLayout(self); lay.setContentsMargins(16, 14, 16, 14); lay.setSpacing(10)

        # --- Top Hero Summary Card ---
        hero = NeuCard(self)
        hl = QVBoxLayout(hero); hl.setContentsMargins(16, 12, 16, 12); hl.setSpacing(8)
        top_r = QHBoxLayout(); top_r.setSpacing(10)
        ep_lbl = QLabel(_ltr_iso(ep))
        ep_lbl.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        ep_lbl.setStyleSheet(f"color: {fg_gold}; font-family: 'JetBrains Mono', Consolas, monospace; font-size: 16px; font-weight: 800; background: transparent;")
        dc_lbl = QLabel(_ltr_iso(str(self._row.get("dc_label") or self._row.get("datacenter") or "UNKNOWN")))
        dc_lbl.setStyleSheet(
            f"color: {fg_main}; font-weight: 700; font-size: 12px; padding: 4px 10px; "
            f"background: {'rgba(217,159,38,0.18)' if self._light else 'rgba(245,208,107,0.14)'}; "
            f"border: 1px solid {'rgba(180,120,20,0.45)' if self._light else 'rgba(245,208,107,0.42)'}; border-radius: 8px;"
        )
        top_r.addWidget(ep_lbl); top_r.addStretch(1); top_r.addWidget(dc_lbl)
        hl.addLayout(top_r)

        # 4 metric pills row
        pills = QHBoxLayout(); pills.setSpacing(8)
        r = self._row
        def _pill(title_fa, title_en, val_s, col_hex):
            w = NeuCard(hero)
            pl = QVBoxLayout(w); pl.setContentsMargins(10, 6, 10, 6); pl.setSpacing(2)
            l1 = QLabel(title_fa if self._fa else title_en)
            l1.setStyleSheet(f"color: {fg_sub}; font-size: 10.5px; font-weight: 600; background: transparent;")
            l2 = QLabel(_ltr_iso(val_s))
            l2.setStyleSheet(f"color: {col_hex}; font-family: 'JetBrains Mono', Consolas, monospace; font-size: 12.5px; font-weight: 800; background: transparent;")
            pl.addWidget(l1); pl.addWidget(l2)
            return w

        pills.addWidget(_pill("پینگ / جیتر", "Ping / Jitter", f"{r.get('avg_ms','-')} ms  (±{r.get('jitter_ms',0)})", fg_em if int(r.get('avg_ms',999)) < 260 else fg_gold), 1)
        pills.addWidget(_pill("سرعت دانلود", "Download", f"{r.get('download_kbps',0)} KB/s" if r.get("download_kbps") else "—", fg_cy), 1)
        pills.addWidget(_pill("سرعت آپلود", "Upload", f"{r.get('upload_kbps',0)} KB/s" if r.get("upload_kbps") else "—", fg_em), 1)
        pills.addWidget(_pill("مرحله / پروتکل", "Stage / TLS", f"S{r.get('stage_passed',1)} · {r.get('tls_version') or 'HTTP'}", fg_gold), 1)
        hl.addLayout(pills)
        lay.addWidget(hero)

        # --- Native SegmentedControl + 2 Clean Tables ---
        stk = QStackedWidget(self)
        seg = _make_native_segmented_bar(
            [
                _bidi("مشخصات فنی کامل") if self._fa else "Technical Specs",
                (_bidi(f"هدرهای پاسخ سرور ({len(r.get('resp_headers') or {})})") if self._fa else f"Server Headers ({len(r.get('resp_headers') or {})})"),
            ],
            parent=self,
            on_changed=stk.setCurrentIndex,
        )
        lay.addWidget(seg)
        lay.addWidget(stk, 1)

        # Table 0: Structured Technical Specs
        tbl_spec = QTableWidget(0, 2)
        tbl_spec.setHorizontalHeaderLabels(["شاخص فنی", "مقدار ثبت‌شده"] if self._fa else ["Metric", "Value"])
        tbl_spec.verticalHeader().setVisible(False)
        tbl_spec.verticalHeader().setDefaultSectionSize(31)
        tbl_spec.setAlternatingRowColors(True)
        tbl_spec.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        tbl_spec.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        tbl_spec.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        tbl_spec.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)

        sans_s = ", ".join(r.get("cert_sans") or []) or "—"
        ig_s = ", ".join(r.get("ignored_guards") or []) or ("ندارد" if self._fa else "None")
        spec_rows = [
            (("اندپوینت (IP:Port)", "Endpoint (IP:Port)"), ep),
            (("آدرس IP و نسخه", "IP & Version"), f"{r.get('ip','')} ({r.get('ip_version','IPv4')})"),
            (("دیتاسنتر / POP", "Datacenter / POP"), str(r.get("dc_label") or r.get("datacenter") or "UNKNOWN")),
            (("ساب‌نت / منبع", "Source Subnet"), str(r.get("subnet") or "—")),
            (("پینگ میانگین / TCP / TLS", "Latency (Avg / TCP / TLS)"), f"{r.get('avg_ms','-')} ms  (TCP: {r.get('tcp_ms',0)} ms | TLS: {r.get('tls_ms',0)} ms)"),
            (("جیتر و پکت‌لاس", "Jitter & Loss"), f"±{r.get('jitter_ms',0)} ms  |  Loss: {r.get('loss_pct',0)}% ({r.get('probes_ok',0)}/{r.get('probes_total',0)})"),
            (("سرعت دانلود و حجم", "Download Speed / Bytes"), f"{r.get('download_kbps',0)} KB/s ({r.get('dl_bytes',0)} B)" if r.get("download_kbps") else "—"),
            (("سرعت آپلود و حجم", "Upload Speed / Bytes"), f"{r.get('upload_kbps',0)} KB/s ({r.get('ul_bytes',0)} B)" if r.get("upload_kbps") else "—"),
            (("مرحله تایید و امتیاز", "Stage & Score"), f"Stage {r.get('stage_passed',1)}  |  Score: {r.get('score',0)}"),
            (("فرگمنت / FinalMask", "Fragment / FinalMask"), ("فعال (Fragmented)" if r.get("fragment_used") else "خام (Raw TCP/TLS)") if self._fa else ("Enabled (Fragmented)" if r.get("fragment_used") else "Raw TCP/TLS")),
            (("نسخه TLS و Cipher", "TLS Version & Cipher"), f"{r.get('tls_version') or 'HTTP'}  |  {r.get('cipher_suite') or '—'}"),
            (("کد HTTP و WebSocket", "HTTP Status & WebSocket"), f"HTTP {r.get('http_status',0)}  |  WebSocket: {'OK' if r.get('ws_supported') else 'N/A'}"),
            (("SNI و تطبیق گواهی", "SNI & Cert Match"), f"{r.get('sni') or '—'}  (Match: {bool(r.get('cert_matched'))})"),
            (("موضوع گواهی (CN)", "Certificate Subject (CN)"), str(r.get("cert_subject") or "—")),
            (("صادرکننده گواهی (Issuer)", "Certificate Issuer"), str(r.get("cert_issuer") or "—")),
            (("انقضای گواهی", "Certificate Expiry"), str(r.get("cert_expiry") or "—")),
            (("دامنه‌های SAN گواهی", "Certificate SANs"), sans_s),
            (("قوانین سازگاری خودکار CDN", "Auto CDN Compat Guards"), ig_s),
        ]
        mono_f = QFont("JetBrains Mono", 9); mono_f.setBold(True)
        for (k_fa, k_en), v_str in spec_rows:
            ri = tbl_spec.rowCount(); tbl_spec.insertRow(ri)
            it_k = QTableWidgetItem(k_fa if self._fa else k_en)
            it_k.setForeground(QColor(fg_gold))
            f_k = QFont(self.font()); f_k.setBold(True); it_k.setFont(f_k)
            it_v = QTableWidgetItem(_ltr_iso(v_str))
            it_v.setFont(mono_f); it_v.setForeground(QColor(fg_main))
            tbl_spec.setItem(ri, 0, it_k); tbl_spec.setItem(ri, 1, it_v)
        stk.addWidget(tbl_spec)

        # Table 1: Response Headers
        tbl_hdr = QTableWidget(0, 2)
        tbl_hdr.setHorizontalHeaderLabels(["هدر سرور", "مقدار"] if self._fa else ["Header", "Value"])
        tbl_hdr.verticalHeader().setVisible(False)
        tbl_hdr.verticalHeader().setDefaultSectionSize(30)
        tbl_hdr.setAlternatingRowColors(True)
        tbl_hdr.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        tbl_hdr.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        tbl_hdr.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        hdrs = r.get("resp_headers") or {}
        for hk, hv in sorted(hdrs.items()):
            ri = tbl_hdr.rowCount(); tbl_hdr.insertRow(ri)
            ik = QTableWidgetItem(_ltr_iso(str(hk))); ik.setFont(mono_f); ik.setForeground(QColor(fg_gold))
            iv = QTableWidgetItem(_ltr_iso(str(hv))); iv.setFont(mono_f); iv.setForeground(QColor(fg_main))
            tbl_hdr.setItem(ri, 0, ik); tbl_hdr.setItem(ri, 1, iv)
        stk.addWidget(tbl_hdr)

        self.copy_note = QLabel("")
        self.copy_note.setStyleSheet(f"color: {fg_em}; font-weight: 700; font-size: 11.5px; background: transparent;")
        lay.addWidget(self.copy_note)

        # Bottom Actions
        act = QHBoxLayout(); act.setSpacing(8)
        btn_copy_ep = ActionPillButton("check", _bidi("کپی با پورت (\u2066IP:Port\u2069)") if self._fa else "Copy IP:Port", variant=_NATIVE_GOLD_BTN)
        btn_copy_ip = ActionPillButton("check", _bidi("کپی فقط \u2066IP\u2069") if self._fa else "Copy IP Only", variant=_NATIVE_GHOST_BTN)
        btn_clone_one = ActionPillButton("spark", _bidi("کلون روی کانفیگ...") if self._fa else "Clone to Config...", variant=_NATIVE_GREEN_BTN)
        btn_close = ActionPillButton("refresh", _bidi("بستن") if self._fa else "Close", variant=_NATIVE_GHOST_BTN)
        act.addWidget(btn_copy_ep); act.addWidget(btn_copy_ip); act.addWidget(btn_clone_one); act.addStretch(1); act.addWidget(btn_close)
        lay.addLayout(act)

        def _do_copy(val_s: str):
            QApplication.clipboard().setText(val_s)
            self.copy_note.setText(_bidi(f"کپی شد: {_ltr_iso(val_s)}") if self._fa else f"Copied: {val_s}")

        btn_copy_ep.clicked.connect(lambda: _do_copy(ep))
        btn_copy_ip.clicked.connect(lambda: _do_copy(str(r.get("ip") or "")))
        btn_clone_one.clicked.connect(lambda: self.clone_requested.emit(self._row, "one"))
        btn_close.clicked.connect(self.accept)

    def paintEvent(self, event) -> None:
        if self._glass and hasattr(self, "_alan_glass_raw") and not self._alan_glass_raw.isNull():
            from PySide6.QtGui import QPainter
            p = QPainter(self)
            p.drawPixmap(0, 0, self._alan_glass_raw)
            p.end()
            return
        super().paintEvent(event)

    def _apply_win_titlebar(self, is_light: bool) -> None:
        if os.name != "nt":
            return
        try:
            import ctypes
            hwnd = int(self.winId())
            val = ctypes.c_int(0 if is_light else 1)
            for attr in (20, 19):
                ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, attr, ctypes.byref(val), ctypes.sizeof(val))
        except Exception:
            pass


class EmbeddedProIpScannerWidget(QWidget):
    """
    v1.8.0 Polished Pro IP Scanner (Full Dark/Light × Neu/Glass × FA/EN Synchronization):
      - Strictly validated Ports input (digits + comma ONLY) + Ready Ports Checkbox Grid in SubTab 1
      - Theme-aware crisp 9-column IP table (high-contrast in Light Glass & Light Neu!)
      - Raised, unmistakable FinalMask JSON code editor box
      - Clean BiDi-safe Right-Click Context Menu with Copy & Clone submenus
    """

    subnets_sync_requested = Signal(str)
    subnets_sync_finished = Signal(bool, str, list)
    subnets_reload_local_requested = Signal()
    scan_start_requested = Signal(dict)
    scan_stop_requested = Signal()
    scan_row_ready = Signal(dict)
    scan_progress = Signal(int, int)
    scan_finished = Signal(list)
    clone_endpoints_requested = Signal(list, str)
    send_ip_to_method_lab_requested = Signal(dict)

    READY_PORTS_LIST = (443, 8443, 2053, 2083, 2087, 2096, 80, 8080, 8880, 2052, 2082, 2086, 2095)

    def __init__(self, parent=None):
        super().__init__(parent)
        from PySide6.QtCore import QRegularExpression, Qt
        from PySide6.QtGui import QRegularExpressionValidator
        from PySide6.QtWidgets import (
            QAbstractItemView, QComboBox, QFrame, QGridLayout, QHBoxLayout,
            QHeaderView, QLabel, QLineEdit, QPlainTextEdit, QScrollArea,
            QSpinBox, QStackedWidget, QTableWidget, QVBoxLayout, QWidget,
        )
        from alan_dpi.ui.animated_widgets import StyledCheckBox

        self._file_paths = []
        self._rows = []
        self._dc_checks = {}
        self._dc_list = []
        self._port_checks = {}
        self._syncing_ports = False
        self._i18n_labels = []
        self._i18n_checks = []
        self._i18n_btns = []

        root = QVBoxLayout(self); root.setContentsMargins(0, 4, 0, 0); root.setSpacing(8)

        def _lb(fa_t: str, en_t: str, header: bool = False) -> QLabel:
            l = QLabel(_bidi(fa_t))
            l._is_hdr_lbl = header
            l.setStyleSheet("color: #F5D06B; font-size: 12px; font-weight: 800; background: transparent;" if header else "color: #CBD5E1; font-size: 11.5px; font-weight: 600; background: transparent;")
            self._i18n_labels.append((l, fa_t, en_t, header))
            return l

        def _cb(fa_t: str, en_t: str, checked: bool = False):
            c = StyledCheckBox(_bidi(fa_t))
            c.setChecked(checked)
            self._i18n_checks.append((c, fa_t, en_t))
            return c

        def _btn(icon_s: str, fa_t: str, en_t: str, var_s: str):
            b = ActionPillButton(icon_s, _bidi(fa_t), variant=var_s)
            self._i18n_btns.append((b, fa_t, en_t))
            return b

        self.sub_stack = QStackedWidget(self)
        self.sub_seg = _make_native_segmented_bar(
            [_bidi("اسکن و نتایج زنده"), _bidi("دیتاسنترها و ورودی‌ها"), _bidi("تنظیمات پیشرفته، سرعت و فرگمنت")],
            parent=self,
            on_changed=self.sub_stack.setCurrentIndex,
        )
        root.addWidget(self.sub_seg)
        root.addWidget(self.sub_stack, 1)

        # ==================== SUBTAB 0: Clean Primary Bar + Crisp Theme-Aware 9-Col Table ====================
        pg_scan = QWidget()
        v0 = QVBoxLayout(pg_scan); v0.setContentsMargins(0, 0, 0, 0); v0.setSpacing(8)

        top_card = NeuCard(pg_scan)
        tc = QVBoxLayout(top_card); tc.setContentsMargins(14, 10, 14, 10); tc.setSpacing(8)

        row1 = QHBoxLayout(); row1.setSpacing(8)
        self.dc_summary_lbl = QLabel(_bidi("دیتاسنتر: همه"))
        self.dc_summary_lbl.setStyleSheet(
            "color: #F5D06B; font-size: 11.5px; font-weight: 700; padding: 5px 10px; "
            "background: rgba(245,208,107,0.12); border: 1px solid rgba(245,208,107,0.38); border-radius: 9px;"
        )
        self.btn_pick_dcs_shortcut = _btn("spark", "انتخاب دیتاسنترها", "Select Datacenters", _NATIVE_GHOST_BTN)

        # STRICT Port Validator: ONLY digits and comma (,) allowed!
        self.ports_edit = QLineEdit("443")
        self.ports_edit.setLayoutDirection(Qt.LayoutDirection.LeftToRight)
        self.ports_edit.setValidator(QRegularExpressionValidator(QRegularExpression(r"^[0-9,]*$"), self.ports_edit))
        self.ports_edit.setPlaceholderText("443,8443,2053")
        self.ports_edit.setMinimumWidth(140)

        self.btn_start = _btn("play", "شروع اسکن", "Start Scan", _NATIVE_GOLD_BTN)
        self.btn_stop = _btn("refresh", "توقف (حفظ نتایج)", "Stop (Keep Results)", _NATIVE_GHOST_BTN)
        self.btn_export_menu = _btn("check", "خروجی ▾", "Export ▾", _NATIVE_GHOST_BTN)
        self.btn_clone_menu = _btn("spark", "کلون ▾", "Clone ▾", _NATIVE_GREEN_BTN)
        self.btn_stop.setEnabled(False)

        row1.addWidget(self.dc_summary_lbl)
        row1.addWidget(self.btn_pick_dcs_shortcut)
        row1.addWidget(_lb("پورت‌ها (عدد و ,):", "Ports (0-9 ,):"))
        row1.addWidget(self.ports_edit, 1)
        row1.addWidget(self.btn_start)
        row1.addWidget(self.btn_stop)
        row1.addWidget(self.btn_export_menu)
        row1.addWidget(self.btn_clone_menu)
        tc.addLayout(row1)

        st_bar = QHBoxLayout(); st_bar.setSpacing(10)
        self.status_lbl = QLabel(_bidi("دیتابیس subnets.txt آماده اسکن — روی هر ردیف راست‌کلیک کنید"))
        self.status_lbl.setStyleSheet("color: #34D399; font-size: 11.5px; font-weight: 600; background: transparent;")
        self.chk_autosort = _cb("مرتب‌سازی زنده", "Live Auto-Sort", checked=True)
        self.btn_clear_rows = _btn("refresh", "پاک کردن جدول", "Clear Table", _NATIVE_GHOST_BTN)
        st_bar.addWidget(self.status_lbl, 1)
        st_bar.addWidget(self.chk_autosort)
        st_bar.addWidget(self.btn_clear_rows)
        tc.addLayout(st_bar)
        v0.addWidget(top_card)

        self.table = QTableWidget(0, 9)
        self.table.setHorizontalHeaderLabels(["IP:Port", "دیتاسنتر / POP", "پینگ", "جیتر", "Loss", "↓ DL", "↑ UL", "مرحله / TLS", "جزئیات"])
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setDefaultSectionSize(38)
        self.table.setAlternatingRowColors(True)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        hh = self.table.horizontalHeader()
        hh.setSectionResizeMode(0, QHeaderView.ResizeMode.Interactive)
        self.table.setColumnWidth(0, 185)
        hh.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        for ci in (2, 3, 4, 5, 6, 7):
            hh.setSectionResizeMode(ci, QHeaderView.ResizeMode.ResizeToContents)
        hh.setSectionResizeMode(8, QHeaderView.ResizeMode.Fixed)
        self.table.setColumnWidth(8, 90)
        v0.addWidget(self.table, 1)
        self.sub_stack.addWidget(pg_scan)

        # ==================== SUBTAB 1: Dynamic Datacenters + Ready Ports Checkboxes + Custom Inputs ====================
        pg_dc = QWidget()
        sc_dc = QScrollArea(pg_dc); sc_dc.setWidgetResizable(True); sc_dc.setFrameShape(QFrame.Shape.NoFrame)
        sc_dc.setStyleSheet("QScrollArea { background: transparent; border: none; }")
        dc_inner = QWidget(); dc_inner.setStyleSheet("background: transparent;")
        vd = QVBoxLayout(dc_inner); vd.setContentsMargins(0, 0, 0, 6); vd.setSpacing(10)

        # Card 1: Dynamic Multi-DC Selector
        c_dc = NeuCard(dc_inner)
        dc_v = QVBoxLayout(c_dc); dc_v.setContentsMargins(14, 12, 14, 12); dc_v.setSpacing(8)
        dc_hdr = QHBoxLayout(); dc_hdr.setSpacing(8)
        self.btn_dc_select_all = _btn("check", "انتخاب همه", "Select All", _NATIVE_GHOST_BTN)
        self.btn_dc_clear_all = _btn("refresh", "لغو انتخاب", "Clear All", _NATIVE_GHOST_BTN)
        self.btn_dc_reload_local = _btn("refresh", "بارگذاری مجدد subnets.txt", "Reload subnets.txt", _NATIVE_GOLD_BTN)
        dc_hdr.addWidget(_lb("انتخاب دیتاسنترهای هدف (همگام‌سازی مستقیم با subnets.txt)", "Target Datacenters (Synced with subnets.txt)", header=True), 1)
        dc_hdr.addWidget(self.btn_dc_select_all); dc_hdr.addWidget(self.btn_dc_clear_all); dc_hdr.addWidget(self.btn_dc_reload_local)
        dc_v.addLayout(dc_hdr)

        self.dc_grid_host = QWidget(c_dc)
        self.dc_grid = QGridLayout(self.dc_grid_host); self.dc_grid.setContentsMargins(2, 4, 2, 4); self.dc_grid.setHorizontalSpacing(14); self.dc_grid.setVerticalSpacing(6)
        dc_v.addWidget(self.dc_grid_host)

        url_r = QHBoxLayout(); url_r.setSpacing(8)
        self.subnets_url_edit = QLineEdit("https://raw.githubusercontent.com/DrAlanK/Alan-RIP-Dpi-Windows/refs/heads/main/subnets.txt")
        self.subnets_url_edit.setLayoutDirection(Qt.LayoutDirection.LeftToRight)
        self.btn_sync_subnets = _btn("refresh", "آپدیت آنلاین از لینک", "Online Sync", _NATIVE_GHOST_BTN)
        url_r.addWidget(_lb("لینک subnets.txt:", "subnets.txt URL:")); url_r.addWidget(self.subnets_url_edit, 1); url_r.addWidget(self.btn_sync_subnets)
        dc_v.addLayout(url_r)
        vd.addWidget(c_dc)

        # Card 2: Ready Ports Individual Checkboxes (2-way synced with ports_edit!)
        c_ports = NeuCard(dc_inner)
        pv = QVBoxLayout(c_ports); pv.setContentsMargins(14, 12, 14, 12); pv.setSpacing(8)
        ph = QHBoxLayout(); ph.setSpacing(8)
        ph.addWidget(_lb("پورت‌های آماده (تیک بزنید تا به لیست پورت‌ها اضافه یا حذف شوند)", "Ready Ports (Toggle individually to add/remove)", header=True), 1)
        self.btn_ports_tls = _btn("check", "تیک پورت‌های TLS", "Check TLS Ports", _NATIVE_GHOST_BTN)
        self.btn_ports_clear = _btn("refresh", "فقط 443", "Only 443", _NATIVE_GHOST_BTN)
        ph.addWidget(self.btn_ports_tls); ph.addWidget(self.btn_ports_clear)
        pv.addLayout(ph)

        p_grid = QGridLayout(); p_grid.setHorizontalSpacing(14); p_grid.setVerticalSpacing(6)
        for idx, p_num in enumerate(self.READY_PORTS_LIST):
            tag_t = "TLS" if p_num in (443, 8443, 2053, 2083, 2087, 2096) else "HTTP"
            cb_p = StyledCheckBox(f"{p_num} ({tag_t})")
            cb_p.setChecked(p_num == 443)
            cb_p.toggled.connect(lambda chk, pn=p_num: self._on_ready_port_toggled(pn, chk))
            self._port_checks[p_num] = cb_p
            p_grid.addWidget(cb_p, idx // 5, idx % 5)
        pv.addLayout(p_grid)
        vd.addWidget(c_ports)

        # Card 3: Custom Targets, Files, SNI & IP Version
        c_inp = NeuCard(dc_inner)
        g_in = QGridLayout(c_inp); g_in.setContentsMargins(14, 12, 14, 12); g_in.setHorizontalSpacing(12); g_in.setVerticalSpacing(9)
        g_in.setColumnStretch(1, 1); g_in.setColumnStretch(3, 1)

        self.target_text = QPlainTextEdit(); self.target_text.setLayoutDirection(Qt.LayoutDirection.LeftToRight); self.target_text.setFixedHeight(74)
        self.target_text.setPlaceholderText("IPv4 / IPv6 / CIDR / start-end / Domain (empty = scan checked Datacenters above)")
        self.btn_add_file = _btn("spark", "بارگذاری فایل .txt / .csv", "Load .txt / .csv File", _NATIVE_GREEN_BTN)
        self.btn_clear_files = _btn("refresh", "حذف فایل‌ها", "Clear Files", _NATIVE_GHOST_BTN)
        self.files_lbl = QLabel(_bidi("فایل انتخابی: ندارد"))
        self.files_lbl.setStyleSheet("color: #9CA3AF; font-size: 11px; background: transparent;")
        self.sni_edit = QLineEdit(""); self.sni_edit.setLayoutDirection(Qt.LayoutDirection.LeftToRight); self.sni_edit.setPlaceholderText("Optional SNI / Host")
        self.ip_ver_combo = QComboBox()
        for l_iv, v_iv in (("همه (IPv4 + IPv6)", "all"), ("فقط IPv4", "v4"), ("فقط IPv6", "v6")):
            self.ip_ver_combo.addItem(_bidi(l_iv), v_iv)
        self.chk_resolve_dom = _cb("ریزالو دامنه به هر دو IPv4 و IPv6", "Resolve Domains (Both IPv4 & IPv6)", checked=True)

        g_in.addWidget(_lb("رنج / IP / دامنه دلخواه:", "Custom IP / CIDR / Domain:"), 0, 0); g_in.addWidget(self.target_text, 0, 1, 1, 3)
        g_in.addWidget(_lb("SNI / Host سفارشی:", "Custom SNI / Host:"), 1, 0); g_in.addWidget(self.sni_edit, 1, 1)
        g_in.addWidget(_lb("فیلتر نسخه IP:", "IP Version Filter:"), 1, 2); g_in.addWidget(self.ip_ver_combo, 1, 3)
        f_r = QHBoxLayout(); f_r.setSpacing(8); f_r.addWidget(self.btn_add_file); f_r.addWidget(self.btn_clear_files); f_r.addWidget(self.files_lbl, 1)
        g_in.addLayout(f_r, 2, 0, 1, 2)
        g_in.addWidget(self.chk_resolve_dom, 2, 2, 1, 2)
        vd.addWidget(c_inp)
        vd.addStretch(1)
        sc_dc.setWidget(dc_inner)
        l_pgdc = QVBoxLayout(pg_dc); l_pgdc.setContentsMargins(0, 0, 0, 0); l_pgdc.addWidget(sc_dc)
        self.sub_stack.addWidget(pg_dc)

        # ==================== SUBTAB 2: Pro Settings, DL/UL Sizes & Distinct FinalMask Editor ====================
        pg_adv = QWidget()
        sc_adv = QScrollArea(pg_adv); sc_adv.setWidgetResizable(True); sc_adv.setFrameShape(QFrame.Shape.NoFrame)
        sc_adv.setStyleSheet("QScrollArea { background: transparent; border: none; }")
        adv_inner = QWidget(); adv_inner.setStyleSheet("background: transparent;")
        va = QVBoxLayout(adv_inner); va.setContentsMargins(0, 0, 0, 6); va.setSpacing(10)

        c_perf = NeuCard(adv_inner)
        gp = QGridLayout(c_perf); gp.setContentsMargins(14, 12, 14, 12); gp.setHorizontalSpacing(12); gp.setVerticalSpacing(8)
        gp.setColumnStretch(1, 1); gp.setColumnStretch(3, 1)
        gp.addWidget(_lb("کنترل همزمانی، ضدبلاک ISP و فیلترهای کیفیت", "Concurrency, Anti-Block & Quality Thresholds", header=True), 0, 0, 1, 4)

        self.spin_workers = QSpinBox(); self.spin_workers.setRange(1, 64); self.spin_workers.setValue(16)
        self.spin_timeout = QSpinBox(); self.spin_timeout.setRange(300, 10000); self.spin_timeout.setSingleStep(100); self.spin_timeout.setSuffix(" ms"); self.spin_timeout.setValue(1500)
        self.spin_probes = QSpinBox(); self.spin_probes.setRange(1, 10); self.spin_probes.setValue(2)
        self.spin_delay = QSpinBox(); self.spin_delay.setRange(0, 5000); self.spin_delay.setSingleStep(50); self.spin_delay.setSuffix(" ms"); self.spin_delay.setValue(0)
        self.spin_max_ips = QSpinBox(); self.spin_max_ips.setRange(0, 10000); self.spin_max_ips.setSpecialValueText("∞"); self.spin_max_ips.setValue(0)
        self.spin_max_results = QSpinBox(); self.spin_max_results.setRange(0, 2000); self.spin_max_results.setSpecialValueText("∞"); self.spin_max_results.setValue(0)
        self.spin_max_ping = QSpinBox(); self.spin_max_ping.setRange(0, 5000); self.spin_max_ping.setSingleStep(50); self.spin_max_ping.setSuffix(" ms"); self.spin_max_ping.setSpecialValueText("∞"); self.spin_max_ping.setValue(0)
        self.spin_max_jitter = QSpinBox(); self.spin_max_jitter.setRange(0, 2000); self.spin_max_jitter.setSingleStep(25); self.spin_max_jitter.setSuffix(" ms"); self.spin_max_jitter.setSpecialValueText("∞"); self.spin_max_jitter.setValue(0)
        self.spin_max_loss = QSpinBox(); self.spin_max_loss.setRange(0, 100); self.spin_max_loss.setSuffix(" %"); self.spin_max_loss.setValue(50)
        self.spin_min_dl = QSpinBox(); self.spin_min_dl.setRange(0, 50000); self.spin_min_dl.setSingleStep(50); self.spin_min_dl.setSuffix(" KB/s"); self.spin_min_dl.setSpecialValueText("0"); self.spin_min_dl.setValue(0)
        self.gentle_chk = _cb("حالت Gentle (محدودسازی خودکار ضدبلاک ISP)", "Gentle Mode (ISP Anti-Block Throttle)")
        self.chk_rand_jitter = _cb("تاخیر تصادفی بین پروب‌ها (Anti-Pattern)", "Random Probe Delay Jitter")

        gp.addWidget(_lb("تعداد Worker:", "Workers:"), 1, 0); gp.addWidget(self.spin_workers, 1, 1)
        gp.addWidget(_lb("تایم‌اوت (Timeout):", "Timeout:"), 1, 2); gp.addWidget(self.spin_timeout, 1, 3)
        gp.addWidget(_lb("تعداد Probe هر IP:", "Probes / IP:"), 2, 0); gp.addWidget(self.spin_probes, 2, 1)
        gp.addWidget(_lb("تاخیر بین پروب‌ها:", "Probe Delay:"), 2, 2); gp.addWidget(self.spin_delay, 2, 3)
        gp.addWidget(_lb("سقف کاندیداها:", "Max Candidates:"), 3, 0); gp.addWidget(self.spin_max_ips, 3, 1)
        gp.addWidget(_lb("توقف پس از N سالم:", "Stop After N Hits:"), 3, 2); gp.addWidget(self.spin_max_results, 3, 3)
        gp.addWidget(_lb("حداکثر پینگ مجاز:", "Max Ping:"), 4, 0); gp.addWidget(self.spin_max_ping, 4, 1)
        gp.addWidget(_lb("حداکثر جیتر مجاز:", "Max Jitter:"), 4, 2); gp.addWidget(self.spin_max_jitter, 4, 3)
        gp.addWidget(_lb("حداکثر پکت‌لاس:", "Max Loss:"), 5, 0); gp.addWidget(self.spin_max_loss, 5, 1)
        gp.addWidget(_lb("حداقل سرعت دانلود:", "Min DL Speed:"), 5, 2); gp.addWidget(self.spin_min_dl, 5, 3)
        gp.addWidget(self.gentle_chk, 6, 0, 1, 2); gp.addWidget(self.chk_rand_jitter, 6, 2, 1, 2)
        va.addWidget(c_perf)

        c_spd = NeuCard(adv_inner)
        gs = QGridLayout(c_spd); gs.setContentsMargins(14, 12, 14, 12); gs.setHorizontalSpacing(12); gs.setVerticalSpacing(8)
        gs.setColumnStretch(1, 1); gs.setColumnStretch(3, 1)
        gs.addWidget(_lb("اعتبارسنجی لبه (مرحله ۲) و تست سرعت دانلود / آپلود با حجم دلخواه", "Edge Verification (Stage 2) & Custom DL/UL SpeedTest (Stage 3)", header=True), 0, 0, 1, 4)

        self.chk_cert = _cb("تطبیق گواهی TLS با SNI", "Verify TLS Cert / SNI Match")
        self.chk_colo = _cb("شرط Colo (خودکار روی غیرکلادفلر نادیده گرفته می‌شود)", "Require Colo (Auto-skipped on non-CF)")
        self.chk_ws = _cb("بررسی پشتیبانی WebSocket", "Require WebSocket Support")
        self.chk_enable_dl = _cb("فعال‌سازی تست سرعت دانلود (↓ DL)", "Enable Download SpeedTest (↓ DL)")
        self.chk_enable_ul = _cb("فعال‌سازی تست سرعت آپلود (↑ UL)", "Enable Upload SpeedTest (↑ UL)")
        self.spin_dl_kb = QSpinBox(); self.spin_dl_kb.setRange(16, 32768); self.spin_dl_kb.setSingleStep(64); self.spin_dl_kb.setSuffix(" KB"); self.spin_dl_kb.setValue(256)
        self.spin_ul_kb = QSpinBox(); self.spin_ul_kb.setRange(16, 16384); self.spin_ul_kb.setSingleStep(32); self.spin_ul_kb.setSuffix(" KB"); self.spin_ul_kb.setValue(64)
        self.custom_dl_path_edit = QLineEdit(""); self.custom_dl_path_edit.setLayoutDirection(Qt.LayoutDirection.LeftToRight)
        self.custom_dl_path_edit.setPlaceholderText("Optional custom path (e.g. /__down?bytes=262144)")

        gs.addWidget(self.chk_cert, 1, 0, 1, 2); gs.addWidget(self.chk_ws, 1, 2, 1, 2)
        gs.addWidget(self.chk_colo, 2, 0, 1, 4)
        gs.addWidget(self.chk_enable_dl, 3, 0, 1, 2); gs.addWidget(_lb("حجم تست دانلود:", "Download Test Size:"), 3, 2); gs.addWidget(self.spin_dl_kb, 3, 3)
        gs.addWidget(self.chk_enable_ul, 4, 0, 1, 2); gs.addWidget(_lb("حجم تست آپلود:", "Upload Test Size:"), 4, 2); gs.addWidget(self.spin_ul_kb, 4, 3)
        gs.addWidget(_lb("مسیر دانلود سفارشی:", "Custom Download Path:"), 5, 0); gs.addWidget(self.custom_dl_path_edit, 5, 1, 1, 3)
        va.addWidget(c_spd)

        c_fm = NeuCard(adv_inner)
        gf = QGridLayout(c_fm); gf.setContentsMargins(14, 12, 14, 12); gf.setHorizontalSpacing(12); gf.setVerticalSpacing(8)
        gf.setColumnStretch(1, 1); gf.setColumnStretch(3, 1)
        gf.addWidget(_lb("اسکن همراه با فرگمنت و FinalMask JSON", "Fragment & FinalMask Scanner Engine", header=True), 0, 0, 1, 4)

        self.chk_frag_scan = _cb("فعال‌سازی فرگمنت هنگام اسکن IP", "Enable Fragmentation During IP Scan")
        self.frag_mode_combo = QComboBox()
        self.frag_mode_combo.addItem(_bidi("قالب کامل FinalMask JSON"), "finalmask")
        self.frag_mode_combo.addItem(_bidi("فرگمنت ساده (Packets / Length / Delay)"), "simple")
        self.frag_pkts_edit = QLineEdit("tlshello"); self.frag_pkts_edit.setLayoutDirection(Qt.LayoutDirection.LeftToRight)
        self.frag_len_edit = QLineEdit("10-30"); self.frag_len_edit.setLayoutDirection(Qt.LayoutDirection.LeftToRight)
        self.frag_delay_edit = QLineEdit("5-15"); self.frag_delay_edit.setLayoutDirection(Qt.LayoutDirection.LeftToRight)

        self.finalmask_edit = QPlainTextEdit()
        self.finalmask_edit.setObjectName("FinalMaskJsonEditor")
        self.finalmask_edit.setLayoutDirection(Qt.LayoutDirection.LeftToRight)
        self.finalmask_edit.setFixedHeight(88)
        self.finalmask_edit.setPlaceholderText('{"tcp":[{"type":"fragment","settings":{"packets":"tlshello","length":"10-30","delay":"5-15","maxSplit":64}}]}')
        self.finalmask_edit.setPlainText('{"tcp":[{"type":"fragment","settings":{"packets":"tlshello","length":"10-30","delay":"5-15","maxSplit":64}}]}')
        self.finalmask_edit.setStyleSheet(_code_editor_qss(False, False))

        self.btn_validate_fm = _btn("check", "بررسی صحت FinalMask JSON", "Validate FinalMask JSON", _NATIVE_GREEN_BTN)
        self.fm_status_lbl = QLabel(_bidi("کادر ورودی کد JSON — برای تغییر کلیک کنید"))
        self.fm_status_lbl.setStyleSheet("color: #9CA3AF; font-size: 11px; background: transparent;")

        gf.addWidget(self.chk_frag_scan, 1, 0, 1, 2); gf.addWidget(_lb("حالت فرگمنت:", "Fragment Mode:"), 1, 2); gf.addWidget(self.frag_mode_combo, 1, 3)
        sf_r = QHBoxLayout(); sf_r.setSpacing(6)
        sf_r.addWidget(_lb("Packets:", "Packets:")); sf_r.addWidget(self.frag_pkts_edit)
        sf_r.addWidget(_lb("Length:", "Length:")); sf_r.addWidget(self.frag_len_edit)
        sf_r.addWidget(_lb("Delay:", "Delay:")); sf_r.addWidget(self.frag_delay_edit)
        gf.addLayout(sf_r, 2, 0, 1, 4)
        gf.addWidget(_lb("ورودی کد FinalMask JSON:", "FinalMask JSON Input:"), 3, 0, 1, 4)
        gf.addWidget(self.finalmask_edit, 4, 0, 1, 4)
        gf.addWidget(self.btn_validate_fm, 5, 0, 1, 2); gf.addWidget(self.fm_status_lbl, 5, 2, 1, 2)
        va.addWidget(c_fm)
        va.addStretch(1)
        sc_adv.setWidget(adv_inner)
        l_pgadv = QVBoxLayout(pg_adv); l_pgadv.setContentsMargins(0, 0, 0, 0); l_pgadv.addWidget(sc_adv)
        self.sub_stack.addWidget(pg_adv)

        # ---- Wire Controls ----
        self.ports_edit.textChanged.connect(self._sync_ready_port_checkboxes_from_text)
        self.btn_ports_tls.clicked.connect(lambda: self._apply_port_set([443, 8443, 2053, 2083, 2087, 2096]))
        self.btn_ports_clear.clicked.connect(lambda: self._apply_port_set([443]))
        self.btn_pick_dcs_shortcut.clicked.connect(lambda: (self.sub_stack.setCurrentIndex(1), self.sub_seg.set_current_index(1) if hasattr(self.sub_seg, "set_current_index") else None))
        self.btn_dc_select_all.clicked.connect(lambda: self._set_all_dcs(True))
        self.btn_dc_clear_all.clicked.connect(lambda: self._set_all_dcs(False))
        self.btn_dc_reload_local.clicked.connect(lambda: self.subnets_reload_local_requested.emit())
        self.btn_sync_subnets.clicked.connect(lambda: (self.btn_sync_subnets.setEnabled(False), self.subnets_sync_requested.emit(self.subnets_url_edit.text().strip())))
        self.btn_add_file.clicked.connect(self._on_browse_files)
        self.btn_clear_files.clicked.connect(lambda: (self._file_paths.clear(), self.files_lbl.setText(_tr(self, "فایل انتخابی: ندارد", "Files: None"))))
        self.btn_start.clicked.connect(self._on_start_clicked)
        self.btn_stop.clicked.connect(lambda: self.scan_stop_requested.emit())
        self.btn_clear_rows.clicked.connect(lambda: (self._rows.clear(), self.table.setRowCount(0), self.status_lbl.setText(_tr(self, "جدول نتایج پاک شد.", "Results cleared."))))
        self.btn_export_menu.clicked.connect(self._show_export_menu)
        self.btn_clone_menu.clicked.connect(self._show_bulk_clone_menu)
        self.btn_validate_fm.clicked.connect(self._on_validate_fm)
        self.gentle_chk.toggled.connect(lambda chk: (self.spin_workers.setValue(min(5, self.spin_workers.value())), self.spin_delay.setValue(max(240, self.spin_delay.value()))) if chk else None)
        self.table.customContextMenuRequested.connect(self._show_row_context_menu)
        self.table.cellDoubleClicked.connect(lambda r_i, _c: self._open_details_for_index(r_i))

        self.subnets_sync_finished.connect(self._on_sync_done_ui)
        self.scan_row_ready.connect(self._on_row_ready_ui)
        self.scan_progress.connect(self._on_progress_throttled)
        self.table.cellClicked.connect(self._on_table_cell_clicked)
        self.scan_finished.connect(self._on_scan_done_ui)

    def sync_theme_and_language(self, is_light: bool, is_glass: bool, is_fa: bool) -> None:
        self._ui_is_light = bool(is_light)
        self._ui_is_glass = bool(is_glass)
        self._ui_is_fa = bool(is_fa)
        from PySide6.QtCore import Qt
        self.setLayoutDirection(Qt.LayoutDirection.RightToLeft if is_fa else Qt.LayoutDirection.LeftToRight)

        # 1. Sub-tab labels
        if hasattr(self.sub_seg, "update_labels"):
            try:
                self.sub_seg.update_labels(
                    [_bidi("اسکن و نتایج زنده"), _bidi("دیتاسنترها و ورودی‌ها"), _bidi("تنظیمات پیشرفته، سرعت و فرگمنت")]
                    if is_fa else ["Live Scan & Results", "Datacenters & Inputs", "Advanced, Speed & Fragment"]
                )
            except Exception:
                pass

        # 2. Labels, checkboxes, buttons
        fg_lbl = "#334155" if is_light else "#CBD5E1"
        fg_hdr = "#92400E" if is_light else "#F5D06B"
        for l_w, fa_t, en_t, is_h in self._i18n_labels:
            l_w.setText(_bidi(fa_t) if is_fa else en_t)
            l_w.setStyleSheet(f"color: {fg_hdr if is_h else fg_lbl}; font-size: {'12px' if is_h else '11.5px'}; font-weight: {'800' if is_h else '600'}; background: transparent;")
        for c_w, fa_t, en_t in self._i18n_checks:
            c_w.setText(_bidi(fa_t) if is_fa else en_t)
        for b_w, fa_t, en_t in self._i18n_btns:
            if hasattr(b_w, "set_label_text"):
                b_w.set_label_text(_bidi(fa_t) if is_fa else en_t)

        # 3. Table headers, DC summary badge, status, FinalMask & Target editors
        self.table.setHorizontalHeaderLabels(
            ["IP:Port", "دیتاسنتر / POP", "پینگ", "جیتر", "Loss", "↓ DL", "↑ UL", "مرحله / TLS", "جزئیات"]
            if is_fa else ["IP:Port", "Datacenter / POP", "Ping", "Jitter", "Loss", "↓ DL", "↑ UL", "Stage / TLS", "Details"]
        )
        self.dc_summary_lbl.setStyleSheet(
            f"color: {'#78350F' if is_light else '#F5D06B'}; font-size: 11.5px; font-weight: 700; padding: 5px 10px; "
            f"background: {'rgba(217,159,38,0.18)' if is_light else 'rgba(245,208,107,0.12)'}; "
            f"border: 1px solid {'rgba(180,120,20,0.48)' if is_light else 'rgba(245,208,107,0.38)'}; border-radius: 9px;"
        )
        self.status_lbl.setStyleSheet(f"color: {'#047857' if is_light else '#34D399'}; font-size: 11.5px; font-weight: 600; background: transparent;")
        ed_qss = _code_editor_qss(is_light, is_glass)
        self.finalmask_edit.setStyleSheet(ed_qss)
        self.target_text.setStyleSheet(ed_qss)
        self._update_dc_summary()
        if self._rows:
            self._rerender_table()

    def _apply_port_set(self, port_list: list) -> None:
        self._syncing_ports = True
        try:
            self.ports_edit.setText(",".join(str(p) for p in port_list))
            p_set = set(port_list)
            for p_num, cb in self._port_checks.items():
                cb.blockSignals(True)
                cb.setChecked(p_num in p_set)
                cb.blockSignals(False)
        finally:
            self._syncing_ports = False

    def _on_ready_port_toggled(self, port_num: int, checked: bool) -> None:
        if self._syncing_ports:
            return
        self._syncing_ports = True
        try:
            cur = [int(x) for x in self.ports_edit.text().split(",") if x.strip().isdigit() and 1 <= int(x) <= 65535]
            if checked:
                if port_num not in cur:
                    cur.append(port_num)
            else:
                cur = [p for p in cur if p != port_num]
            self.ports_edit.setText(",".join(str(p) for p in cur) if cur else "")
        finally:
            self._syncing_ports = False

    def _sync_ready_port_checkboxes_from_text(self, txt: str) -> None:
        if self._syncing_ports:
            return
        self._syncing_ports = True
        try:
            cur = {int(x) for x in str(txt or "").split(",") if x.strip().isdigit()}
            for p_num, cb in self._port_checks.items():
                cb.blockSignals(True)
                cb.setChecked(p_num in cur)
                cb.blockSignals(False)
        finally:
            self._syncing_ports = False

    def populate_datacenters(self, dc_list: list) -> None:
        from alan_dpi.ui.animated_widgets import StyledCheckBox
        prev_selected = {k for k, cb in self._dc_checks.items() if cb.isChecked()}
        had_prev = bool(self._dc_checks)

        while self.dc_grid.count():
            it = self.dc_grid.takeAt(0)
            w = it.widget()
            if w is not None:
                w.setParent(None)
                w.deleteLater()
        self._dc_checks.clear()
        self._dc_list = list(dc_list or [])

        for idx, item in enumerate(self._dc_list):
            if not isinstance(item, dict) or not item.get("tag"):
                continue
            tag = str(item["tag"]).upper()
            if tag == "ALL":
                continue
            lbl = str(item.get("label") or tag)
            cnt = int(item.get("cidr_count") or 0)
            cb = StyledCheckBox(_bidi(f"{lbl} ({cnt})"))
            cb.setChecked((tag in prev_selected) if had_prev else (tag == "CLOUDFLARE" or idx == 0))
            cb.toggled.connect(self._update_dc_summary)
            if hasattr(self, '_schedule_prefs_save'):
                cb.toggled.connect(self._schedule_prefs_save)
            self._dc_checks[tag] = cb
            self.dc_grid.addWidget(cb, idx // 4, idx % 4)
        self._update_dc_summary()

    def _set_all_dcs(self, state: bool) -> None:
        for cb in self._dc_checks.values():
            cb.blockSignals(True); cb.setChecked(bool(state)); cb.blockSignals(False)
        self._update_dc_summary()

    def get_selected_datacenters(self) -> list:
        return [tag for tag, cb in self._dc_checks.items() if cb.isChecked()]

    def _update_dc_summary(self) -> None:
        sel = self.get_selected_datacenters()
        tot = len(self._dc_checks)
        fa = _is_fa(self)
        if tot == 0:
            txt = "دیتاسنتر: خالی" if fa else "DC: Empty"
        elif not sel or len(sel) == tot:
            txt = f"دیتاسنتر: همه ({tot})" if fa else f"DC: All ({tot})"
        elif len(sel) <= 2:
            txt = ("دیتاسنتر: " if fa else "DC: ") + " + ".join(sel)
        else:
            txt = f"دیتاسنتر: {len(sel)} مورد" if fa else f"DC: {len(sel)} selected"
        self.dc_summary_lbl.setText(_bidi(txt) if fa else txt)

    def prepare_for_config(self, info: dict) -> None:
        if not isinstance(info, dict): return
        host = str(info.get("host") or "").strip()
        port = int(info.get("port") or 443)
        cdn = str(info.get("cdn_tag") or "").strip().upper()
        if host: self.sni_edit.setText(host)
        self.ports_edit.setText(str(port))
        if cdn and cdn in self._dc_checks:
            for tag, cb in self._dc_checks.items():
                cb.blockSignals(True); cb.setChecked(tag == cdn); cb.blockSignals(False)
            self._update_dc_summary()
            self.status_lbl.setText(_tr(self, f"تنظیم خودکار: CDN={cdn} | SNI={host} | Port={port}", f"Auto-configured: CDN={cdn} | SNI={host} | Port={port}"))

    def load_saved_prefs(self, prefs: dict) -> None:
        import re
        if not isinstance(prefs, dict): return
        self._loading_prefs_guard = True
        try:
            if prefs.get("ports_spec"):
                cleaned = ",".join(re.findall(r"\d+", str(prefs["ports_spec"]))) or "443"
                self.ports_edit.setText(cleaned)
            if "sni_override" in prefs: self.sni_edit.setText(str(prefs["sni_override"] or ""))
            if "resolve_domains" in prefs: self.chk_resolve_dom.setChecked(bool(prefs["resolve_domains"]))
            if "ip_version_filter" in prefs:
                idx = self.ip_ver_combo.findData(str(prefs["ip_version_filter"]))
                if idx >= 0: self.ip_ver_combo.setCurrentIndex(idx)
            if "check_cert" in prefs: self.chk_cert.setChecked(bool(prefs["check_cert"]))
            if "require_colo" in prefs: self.chk_colo.setChecked(bool(prefs["require_colo"]))
            if "require_ws" in prefs: self.chk_ws.setChecked(bool(prefs["require_ws"]))
            if "enable_download" in prefs: self.chk_enable_dl.setChecked(bool(prefs["enable_download"]))
            if "enable_upload" in prefs: self.chk_enable_ul.setChecked(bool(prefs["enable_upload"]))
            if "gentle_mode" in prefs: self.gentle_chk.setChecked(bool(prefs["gentle_mode"]))
            if "random_delay_jitter" in prefs: self.chk_rand_jitter.setChecked(bool(prefs["random_delay_jitter"]))
            if "workers" in prefs: self.spin_workers.setValue(int(prefs["workers"] or 16))
            if "timeout_ms" in prefs: self.spin_timeout.setValue(int(prefs["timeout_ms"] or 1500))
            if "probes_per_ip" in prefs: self.spin_probes.setValue(int(prefs["probes_per_ip"] or 2))
            if "delay_ms" in prefs: self.spin_delay.setValue(int(prefs["delay_ms"] or 0))
            if "max_ips" in prefs: self.spin_max_ips.setValue(int(prefs["max_ips"] or 0))
            if "max_results" in prefs: self.spin_max_results.setValue(int(prefs["max_results"] or 0))
            if "max_latency_ms" in prefs: self.spin_max_ping.setValue(int(prefs["max_latency_ms"] or 0))
            if "max_jitter_ms" in prefs: self.spin_max_jitter.setValue(int(prefs["max_jitter_ms"] or 0))
            if "max_loss_pct" in prefs: self.spin_max_loss.setValue(int(prefs["max_loss_pct"]))
            if "min_dl_kbps" in prefs: self.spin_min_dl.setValue(int(prefs["min_dl_kbps"] or 0))
            if "max_dl_kb" in prefs: self.spin_dl_kb.setValue(int(prefs["max_dl_kb"] or 256))
            if "max_ul_kb" in prefs: self.spin_ul_kb.setValue(int(prefs["max_ul_kb"] or 64))
            if "custom_dl_path" in prefs: self.custom_dl_path_edit.setText(str(prefs["custom_dl_path"] or ""))
            if "fragment_enabled" in prefs: self.chk_frag_scan.setChecked(bool(prefs["fragment_enabled"]))
            if "fragment_mode" in prefs:
                idx = self.frag_mode_combo.findData(str(prefs["fragment_mode"]))
                if idx >= 0: self.frag_mode_combo.setCurrentIndex(idx)
            if prefs.get("finalmask_json"): self.finalmask_edit.setPlainText(str(prefs["finalmask_json"]))
            if prefs.get("simple_frag_packets"): self.frag_pkts_edit.setText(str(prefs["simple_frag_packets"]))
            if prefs.get("simple_frag_length"): self.frag_len_edit.setText(str(prefs["simple_frag_length"]))
            if prefs.get("simple_frag_delay"): self.frag_delay_edit.setText(str(prefs["simple_frag_delay"]))
            saved_dcs = prefs.get("datacenter_tags")
            if isinstance(saved_dcs, list) and saved_dcs and self._dc_checks:
                for tag, cb in self._dc_checks.items():
                    cb.blockSignals(True); cb.setChecked(tag in saved_dcs); cb.blockSignals(False)
                self._update_dc_summary()
            if 'raw_text' in prefs and prefs['raw_text'] is not None:
                self.target_text.setPlainText(str(prefs['raw_text']))
            if 'auto_sort' in prefs:
                self.chk_autosort.setChecked(bool(prefs['auto_sort']))
            if prefs.get('subnets_url'):
                self.subnets_url_edit.setText(str(prefs['subnets_url']))
        finally:
            self._loading_prefs_guard = False

    def _on_sync_done_ui(self, ok: bool, msg: str, dc_list: list) -> None:
        self.btn_sync_subnets.setEnabled(True)
        if isinstance(dc_list, list): self.populate_datacenters(dc_list)
        self.status_lbl.setText(_bidi(msg))

    def _on_browse_files(self) -> None:
        from PySide6.QtWidgets import QFileDialog
        files, _ = QFileDialog.getOpenFileNames(self, "IP List", "", "IP Lists (*.txt *.csv);;All Files (*.*)")
        if files:
            self._file_paths = list(files)
            self.files_lbl.setText(_tr(self, f"{len(files)} فایل انتخاب شد", f"{len(files)} file(s) loaded"))

    def _on_validate_fm(self) -> None:
        from alan_dpi.engine.finalmask import FinalMaskFragmentEngine
        ok, _eng, msg = FinalMaskFragmentEngine.parse_and_validate(self.finalmask_edit.toPlainText().strip())
        light = _is_light(self)
        col = ("#047857" if light else "#34D399") if ok else ("#DC2626" if light else "#F87171")
        self.fm_status_lbl.setStyleSheet(f"color: {col}; font-size: 11px; font-weight: 700; background: transparent;")
        self.fm_status_lbl.setText(_bidi(msg))

    def _on_start_clicked(self) -> None:
        self._ensure_batch_flush_timer(); self._batch_flush_timer.stop(); self._pending_rows.clear()
        self.table.setRowCount(0); self._rows = []
        self.btn_start.setEnabled(False); self.btn_stop.setEnabled(True)
        opts = {
            "raw_text": self.target_text.toPlainText().strip(),
            "file_paths": list(self._file_paths),
            "datacenter_tags": self.get_selected_datacenters(),
            "ports_spec": self.ports_edit.text().strip() or "443",
            "sni_override": self.sni_edit.text().strip(),
            "ip_version_filter": str(self.ip_ver_combo.currentData() or "all"),
            "resolve_domains": bool(self.chk_resolve_dom.isChecked()),
            "workers": int(self.spin_workers.value()),
            "timeout_ms": int(self.spin_timeout.value()),
            "probes_per_ip": int(self.spin_probes.value()),
            "delay_ms": int(self.spin_delay.value()),
            "random_delay_jitter": bool(self.chk_rand_jitter.isChecked()),
            "gentle_mode": bool(self.gentle_chk.isChecked()),
            "max_ips": int(self.spin_max_ips.value()),
            "max_results": int(self.spin_max_results.value()),
            "max_latency_ms": int(self.spin_max_ping.value()),
            "max_jitter_ms": int(self.spin_max_jitter.value()),
            "max_loss_pct": int(self.spin_max_loss.value()),
            "min_dl_kbps": float(self.spin_min_dl.value()),
            "require_colo": bool(self.chk_colo.isChecked()),
            "check_cert": bool(self.chk_cert.isChecked()),
            "require_ws": bool(self.chk_ws.isChecked()),
            "enable_download": bool(self.chk_enable_dl.isChecked()),
            "enable_upload": bool(self.chk_enable_ul.isChecked()),
            "max_dl_kb": int(self.spin_dl_kb.value()),
            "max_ul_kb": int(self.spin_ul_kb.value()),
            "custom_dl_path": self.custom_dl_path_edit.text().strip(),
            "fragment_enabled": bool(self.chk_frag_scan.isChecked()),
            "fragment_mode": str(self.frag_mode_combo.currentData() or "finalmask"),
            "finalmask_json": self.finalmask_edit.toPlainText().strip(),
            "simple_frag_packets": self.frag_pkts_edit.text().strip() or "tlshello",
            "simple_frag_length": self.frag_len_edit.text().strip() or "10-30",
            "simple_frag_delay": self.frag_delay_edit.text().strip() or "5-15",
        }
        self.scan_start_requested.emit(opts)




    def _open_details_for_index(self, idx: int) -> None:
        if not (0 <= idx < len(self._rows)): return
        dlg = IpDetailsDialog(self._rows[idx], parent=self)
        dlg.clone_requested.connect(lambda r_dict, mode_s: self.clone_endpoints_requested.emit([r_dict], mode_s))
        dlg.exec()

    def _show_export_menu(self) -> None:
        from PySide6.QtGui import QCursor
        fa = _is_fa(self)
        if not self._rows:
            self.status_lbl.setText(_tr(self, "هنوز نتیجه‌ای برای خروجی وجود ندارد.", "No scan results to export yet."))
            return
        m = _styled_popup_menu(self)
        m.addAction(_bidi("کپی اینلاین (هر خط یک \u2066IP:Port\u2069)") if fa else "Copy Inline (IP:Port)").triggered.connect(lambda: self._do_copy("inline", True))
        m.addAction(_bidi("کپی اینلاین (فقط \u2066IP\u2069)") if fa else "Copy Inline (IP Only)").triggered.connect(lambda: self._do_copy("inline", False))
        m.addAction(_bidi("کپی جداشده با کاما (\u2066IP:Port\u2069)") if fa else "Copy Comma-Separated (IP:Port)").triggered.connect(lambda: self._do_copy("comma", True))
        m.addAction(_bidi("کپی جداشده با کاما (فقط \u2066IP\u2069)") if fa else "Copy Comma-Separated (IP Only)").triggered.connect(lambda: self._do_copy("comma", False))
        m.addSeparator()
        m.addAction(_bidi("ذخیره فایل \u2066.txt\u2069 اینلاین (\u2066IP:Port\u2069)") if fa else "Save .txt Inline (IP:Port)").triggered.connect(lambda: self._do_save("inline", True))
        m.addAction(_bidi("ذخیره فایل \u2066.txt\u2069 اینلاین (فقط \u2066IP\u2069)") if fa else "Save .txt Inline (IP Only)").triggered.connect(lambda: self._do_save("inline", False))
        m.addAction(_bidi("ذخیره فایل \u2066.txt\u2069 با کاما (\u2066IP:Port\u2069)") if fa else "Save .txt Comma (IP:Port)").triggered.connect(lambda: self._do_save("comma", True))
        m.addAction(_bidi("ذخیره فایل \u2066.txt\u2069 با کاما (فقط \u2066IP\u2069)") if fa else "Save .txt Comma (IP Only)").triggered.connect(lambda: self._do_save("comma", False))
        m.addSeparator()
        m.addAction(_bidi("ذخیره فایل \u2066.csv\u2069 کامل (تمامی ستون‌ها)") if fa else "Save Full .csv (All Columns)").triggered.connect(lambda: self._do_save("csv", True))
        m.exec(QCursor.pos())

    def _do_copy(self, fmt: str, include_port: bool) -> None:
        from PySide6.QtWidgets import QApplication
        from alan_dpi.engine.subnet_scanner import UniversalIpScanner
        QApplication.clipboard().setText(UniversalIpScanner.export_results(self._rows, fmt=fmt, include_port=include_port))
        self.status_lbl.setText(_tr(self, f"{len(self._rows)} نتیجه در کلیپ‌بورد کپی شد.", f"Copied {len(self._rows)} result(s) to clipboard."))

    def _do_save(self, fmt: str, include_port: bool) -> None:
        from PySide6.QtWidgets import QFileDialog
        from alan_dpi.engine.subnet_scanner import UniversalIpScanner
        ext = "csv" if fmt == "csv" else "txt"
        fp, _ = QFileDialog.getSaveFileName(self, "Export Clean IPs", f"clean_ips_{fmt}.{ext}", f"*.{ext}")
        if fp:
            UniversalIpScanner.export_results(self._rows, fmt=fmt, include_port=include_port, file_path=fp)
            self.status_lbl.setText(_tr(self, f"فایل ذخیره شد: {os.path.basename(fp)}", f"Saved: {os.path.basename(fp)}"))

    def _show_bulk_clone_menu(self) -> None:
        from PySide6.QtGui import QCursor
        fa = _is_fa(self)
        if not self._rows:
            self.status_lbl.setText(_tr(self, "هنوز IP سالمی برای کلون وجود ندارد.", "No healthy IPs to clone yet."))
            return
        n = len(self._rows)
        m = _styled_popup_menu(self)
        m.addAction(_bidi(f"کلون همه ({n} مورد) روی کانفیگ فعال") if fa else f"Clone All ({n}) to Active Config").triggered.connect(lambda: self.clone_endpoints_requested.emit(list(self._rows), "active"))
        m.addAction(_bidi(f"کلون همه ({n} مورد) روی یک کانفیگ انتخابی...") if fa else f"Clone All ({n}) to One Config...").triggered.connect(lambda: self.clone_endpoints_requested.emit(list(self._rows), "one"))
        m.addAction(_bidi(f"کلون همه ({n} مورد) روی چند کانفیگ انتخابی...") if fa else f"Clone All ({n}) to Selected Configs...").triggered.connect(lambda: self.clone_endpoints_requested.emit(list(self._rows), "multi"))
        m.addAction(_bidi(f"کلون همه ({n} مورد) روی تمام کانفیگ‌ها") if fa else f"Clone All ({n}) to ALL Configs").triggered.connect(lambda: self.clone_endpoints_requested.emit(list(self._rows), "all"))
        m.exec(QCursor.pos())

    def _show_row_context_menu(self, pos) -> None:
        from PySide6.QtWidgets import QApplication
        idx = self.table.indexAt(pos).row()
        if not (0 <= idx < len(self._rows)): return
        self.table.selectRow(idx)
        row = self._rows[idx]
        ep = str(row.get("endpoint") or "")
        ip_s = str(row.get("ip") or "")
        fa = _is_fa(self)

        m = _styled_popup_menu(self)
        m.addAction(_bidi(f"مشاهده جزئیات کامل  ({_ltr_iso(ep)})") if fa else f"View Full Details  ({ep})").triggered.connect(lambda: self._open_details_for_index(idx))
        m.addSeparator()

        # Clean Copy Submenu (proper BiDi isolation!)
        m_copy = _styled_popup_menu(m)
        m_copy.setTitle(_bidi("کپی آدرس") if fa else "Copy Address")
        m_copy.addAction(_bidi(f"کپی همراه با پورت  ({_ltr_iso(ep)})") if fa else f"Copy with Port  ({ep})").triggered.connect(lambda: (QApplication.clipboard().setText(ep), self.status_lbl.setText(_tr(self, f"کپی شد: {_ltr_iso(ep)}", f"Copied: {ep}"))))
        m_copy.addAction(_bidi(f"کپی فقط آدرس  ({_ltr_iso(ip_s)})") if fa else f"Copy IP Only  ({ip_s})").triggered.connect(lambda: (QApplication.clipboard().setText(ip_s), self.status_lbl.setText(_tr(self, f"کپی شد: {_ltr_iso(ip_s)}", f"Copied: {ip_s}"))))
        m.addMenu(m_copy)

        # Clean Clone Submenu
        m_clone = _styled_popup_menu(m)
        m_clone.setTitle(_bidi("کلون این \u2066IP\u2069 روی کانفیگ‌ها") if fa else "Clone This IP to Configs")
        m_clone.addAction(_bidi("روی کانفیگ فعال") if fa else "Onto Active Config").triggered.connect(lambda: self.clone_endpoints_requested.emit([row], "active"))
        m_clone.addAction(_bidi("انتخاب یک کانفیگ...") if fa else "Pick One Config...").triggered.connect(lambda: self.clone_endpoints_requested.emit([row], "one"))
        m_clone.addAction(_bidi("انتخاب چند کانفیگ...") if fa else "Pick Multiple Configs...").triggered.connect(lambda: self.clone_endpoints_requested.emit([row], "multi"))
        m_clone.addAction(_bidi("روی تمام کانفیگ‌های لیست") if fa else "Onto ALL Configs").triggered.connect(lambda: self.clone_endpoints_requested.emit([row], "all"))
        m.addMenu(m_clone)

        m.addSeparator()
        m.addAction(_bidi("ارسال این \u2066IP\u2069 به آزمایشگاه متد") if fa else "Send This IP to Method Lab").triggered.connect(lambda: self.send_ip_to_method_lab_requested.emit(dict(row)))
        m.exec(self.table.viewport().mapToGlobal(pos))

    def collect_prefs_dict(self) -> dict:
        return {
            "raw_text": self.target_text.toPlainText().strip(),
            "datacenter_tags": self.get_selected_datacenters(),
            "ports_spec": self.ports_edit.text().strip() or "443",
            "sni_override": self.sni_edit.text().strip(),
            "ip_version_filter": str(self.ip_ver_combo.currentData() or "all"),
            "resolve_domains": bool(self.chk_resolve_dom.isChecked()),
            "workers": int(self.spin_workers.value()),
            "timeout_ms": int(self.spin_timeout.value()),
            "probes_per_ip": int(self.spin_probes.value()),
            "delay_ms": int(self.spin_delay.value()),
            "random_delay_jitter": bool(self.chk_rand_jitter.isChecked()),
            "gentle_mode": bool(self.gentle_chk.isChecked()),
            "max_ips": int(self.spin_max_ips.value()),
            "max_results": int(self.spin_max_results.value()),
            "max_latency_ms": int(self.spin_max_ping.value()),
            "max_jitter_ms": int(self.spin_max_jitter.value()),
            "max_loss_pct": int(self.spin_max_loss.value()),
            "min_dl_kbps": float(self.spin_min_dl.value()),
            "require_colo": bool(self.chk_colo.isChecked()),
            "check_cert": bool(self.chk_cert.isChecked()),
            "require_ws": bool(self.chk_ws.isChecked()),
            "enable_download": bool(self.chk_enable_dl.isChecked()),
            "enable_upload": bool(self.chk_enable_ul.isChecked()),
            "max_dl_kb": int(self.spin_dl_kb.value()),
            "max_ul_kb": int(self.spin_ul_kb.value()),
            "custom_dl_path": self.custom_dl_path_edit.text().strip(),
            "fragment_enabled": bool(self.chk_frag_scan.isChecked()),
            "fragment_mode": str(self.frag_mode_combo.currentData() or "finalmask"),
            "finalmask_json": self.finalmask_edit.toPlainText().strip(),
            "simple_frag_packets": self.frag_pkts_edit.text().strip() or "tlshello",
            "simple_frag_length": self.frag_len_edit.text().strip() or "10-30",
            "simple_frag_delay": self.frag_delay_edit.text().strip() or "5-15",
            "auto_sort": bool(self.chk_autosort.isChecked()),
            "subnets_url": self.subnets_url_edit.text().strip(),
        }

    def enable_auto_persist_prefs(self, save_cb) -> None:
        from PySide6.QtCore import QTimer
        self._prefs_save_cb = save_cb
        if getattr(self, "_ip_auto_persist_wired", False):
            return
        self._ip_auto_persist_wired = True
        self._prefs_timer = QTimer(self)
        self._prefs_timer.setSingleShot(True)
        self._prefs_timer.setInterval(260)

        def _flush():
            if getattr(self, "_loading_prefs_guard", False):
                return
            cb = getattr(self, "_prefs_save_cb", None)
            if callable(cb):
                try:
                    cb(self.collect_prefs_dict())
                except Exception:
                    pass

        self._prefs_timer.timeout.connect(_flush)

        def _sched(*_a):
            if not getattr(self, "_loading_prefs_guard", False):
                self._prefs_timer.start()

        self._schedule_prefs_save = _sched
        for w in (
            self.ports_edit, self.sni_edit, self.custom_dl_path_edit, self.subnets_url_edit,
            self.frag_pkts_edit, self.frag_len_edit, self.frag_delay_edit,
        ):
            w.textChanged.connect(_sched)
        for w in (self.target_text, self.finalmask_edit):
            w.textChanged.connect(_sched)
        for w in (self.ip_ver_combo, self.frag_mode_combo):
            w.currentIndexChanged.connect(_sched)
        for w in (
            self.spin_workers, self.spin_timeout, self.spin_probes, self.spin_delay,
            self.spin_max_ips, self.spin_max_results, self.spin_max_ping, self.spin_max_jitter,
            self.spin_max_loss, self.spin_min_dl, self.spin_dl_kb, self.spin_ul_kb,
        ):
            w.valueChanged.connect(_sched)
        for w in (
            self.chk_resolve_dom, self.gentle_chk, self.chk_rand_jitter, self.chk_cert,
            self.chk_colo, self.chk_ws, self.chk_enable_dl, self.chk_enable_ul,
            self.chk_frag_scan, self.chk_autosort,
        ):
            w.toggled.connect(_sched)
        for cb_p in self._port_checks.values():
            cb_p.toggled.connect(_sched)
        for cb_d in self._dc_checks.values():
            cb_d.toggled.connect(_sched)

    def _ensure_batch_flush_timer(self) -> None:
        if hasattr(self, "_batch_flush_timer"):
            return
        from PySide6.QtCore import QTimer
        self._pending_rows = []
        self._last_prog_ts = 0.0
        t = QTimer(self)
        t.setSingleShot(True)
        t.setInterval(180)
        t.timeout.connect(self._flush_pending_rows_ui)
        self._batch_flush_timer = t

    def _on_progress_throttled(self, d: int, t_tot: int) -> None:
        import time
        self._ensure_batch_flush_timer()
        now = time.monotonic()
        if (now - self._last_prog_ts) >= 0.14 or d >= t_tot:
            self._last_prog_ts = now
            cnt = len(self._rows) + len(self._pending_rows)
            self.status_lbl.setText(_tr(self, f"پیشرفت اسکن: {d} از {t_tot}  |  سالم: {cnt}", f"Scan progress: {d}/{t_tot}  |  Healthy: {cnt}"))

    def _on_row_ready_ui(self, row: dict) -> None:
        self._ensure_batch_flush_timer()
        self._pending_rows.append(dict(row))
        if not self._batch_flush_timer.isActive():
            self._batch_flush_timer.start()

    def _flush_pending_rows_ui(self) -> None:
        if not getattr(self, "_pending_rows", None):
            return
        self._rows.extend(self._pending_rows)
        self._pending_rows.clear()
        if self.chk_autosort.isChecked():
            self._rows.sort(key=lambda r: (-r.get("stage_passed", 0), -r.get("score", -9999), r.get("avg_ms", 9999)))
        self._rerender_table()

    def _on_scan_done_ui(self, ranked: list) -> None:
        self._ensure_batch_flush_timer()
        self._batch_flush_timer.stop()
        self._pending_rows.clear()
        self.btn_start.setEnabled(True)
        self.btn_stop.setEnabled(False)
        if isinstance(ranked, list) and ranked:
            self._rows = list(ranked)
        elif self._rows and self.chk_autosort.isChecked():
            self._rows.sort(key=lambda r: (-r.get("stage_passed", 0), -r.get("score", -9999), r.get("avg_ms", 9999)))
        self._rerender_table()
        self.status_lbl.setText(_tr(self, f"پایان اسکن — {len(self._rows)} اندپوینت سالم (آماده بررسی جزئیات، خروجی و کلون)", f"Scan finished — {len(self._rows)} healthy endpoints ready."))

    def _on_table_cell_clicked(self, row_i: int, col_i: int) -> None:
        if col_i == 8 and 0 <= row_i < len(self._rows):
            self._open_details_for_index(row_i)

    def _rerender_table(self) -> None:
        """
        Crash-proof, ZERO-child-widget table renderer:
          - NEVER creates/destroys QPushButtons via setCellWidget() (eliminates PySide6 C++ segfault mid-scan!).
          - Column 8 is a crisp clickable QTableWidgetItem pill handled by cellClicked.
        """
        from PySide6.QtCore import Qt
        from PySide6.QtGui import QBrush, QColor, QFont
        from PySide6.QtWidgets import QTableWidgetItem

        light = _is_light(self)
        fa = _is_fa(self)
        c_ip = QColor("#0F172A" if light else "#F8FAFC")
        c_dc = QColor("#92400E" if light else "#F5D06B")
        c_ok = QColor("#047857" if light else "#34D399")
        c_mid = QColor("#B45309" if light else "#F5D06B")
        c_bad = QColor("#DC2626" if light else "#F87171")
        c_dl = QColor("#0369A1" if light else "#38BDF8")
        c_dim = QColor("#334155" if light else "#CBD5E1")
        c_det_fg = QColor("#78350F" if light else "#F5D06B")
        c_det_bg = QBrush(QColor(217, 159, 38, 42) if light else QColor(245, 208, 107, 30))

        mono_f = QFont("JetBrains Mono", 9)
        mono_f.setBold(True)
        det_f = QFont(self.font())
        det_f.setBold(True)
        det_label = "جزئیات ↗" if fa else "Details ↗"

        prev_upd = self.table.updatesEnabled()
        self.table.setUpdatesEnabled(False)
        self.table.blockSignals(True)
        try:
            n_rows = len(self._rows)
            self.table.setRowCount(n_rows)
            for idx, row in enumerate(self._rows):
                avg_ms = int(row.get("avg_ms", -1))
                jit_ms = int(row.get("jitter_ms", 0))
                loss_p = int(row.get("loss_pct", 0))
                dl_v = row.get("download_kbps") or 0
                ul_v = row.get("upload_kbps") or 0
                st_n = int(row.get("stage_passed", 1))
                frag_mark = " · FM" if row.get("fragment_used") else ""

                vals = (
                    _ltr_iso(str(row.get("endpoint") or "")),
                    _ltr_iso(str(row.get("dc_label") or row.get("datacenter") or "")),
                    _ltr_iso(f"{avg_ms} ms") if avg_ms >= 0 else "—",
                    _ltr_iso(f"±{jit_ms} ms"),
                    _ltr_iso(f"{loss_p}%"),
                    _ltr_iso(f"{dl_v} KB/s") if dl_v else "—",
                    _ltr_iso(f"{ul_v} KB/s") if ul_v else "—",
                    _ltr_iso(f"S{st_n} | {row.get('tls_version') or ('HTTP' if not row.get('tls_ok') else 'TLS')}{frag_mark}"),
                    det_label,
                )
                for ci, v in enumerate(vals):
                    it = self.table.item(idx, ci)
                    if it is None:
                        it = QTableWidgetItem(v)
                        self.table.setItem(idx, ci, it)
                    else:
                        it.setText(v)
                    it.setTextAlignment(int(Qt.AlignmentFlag.AlignCenter))
                    if ci == 8:
                        it.setFont(det_f)
                        it.setForeground(c_det_fg)
                        it.setBackground(c_det_bg)
                        continue
                    it.setFont(mono_f)
                    if ci == 0: it.setForeground(c_ip)
                    elif ci == 1: it.setForeground(c_dc)
                    elif ci == 2 and avg_ms >= 0: it.setForeground(c_ok if avg_ms < 260 else (c_mid if avg_ms < 520 else c_bad))
                    elif ci in (3, 4): it.setForeground(c_dim)
                    elif ci == 5 and dl_v: it.setForeground(c_dl)
                    elif ci == 6 and ul_v: it.setForeground(c_ok)
                    elif ci == 7: it.setForeground(c_ok if st_n >= 3 else (c_mid if st_n == 2 else c_dim))
                    else: it.setForeground(c_dim)
        finally:
            self.table.blockSignals(False)
            self.table.setUpdatesEnabled(prev_upd)


