import json
import os
import time
from dataclasses import dataclass
from typing import Optional

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QColor, QPalette
from PySide6.QtWidgets import (
    QComboBox,
    QLabel,
    QMenu,
    QPlainTextEdit,
    QPushButton,
    QSystemTrayIcon,
    QTableWidget,
    QWidget,
)


@dataclass
class ThemeTokens:
    style_theme: str       # "neumorphic" | "glassmorphism"
    is_light: bool
    bg_window: str
    bg_surface: str
    bg_input: str
    bg_input_hover: str
    bg_input_focus: str
    bg_code: str
    bg_popup: str
    bg_popup_sel: str
    bg_table: str
    bg_table_alt: str
    bg_header: str
    border_subtle: str
    border_strong: str
    border_focus: str
    text_primary: str
    text_secondary: str
    text_muted: str
    accent: str
    accent_text: str
    emerald: str
    cyan: str
    danger: str
    sep: str
    scroll_track: str
    scroll_thumb: str


@dataclass
class ThemeState:
    style_theme: str      # "neumorphic" | "glassmorphism"
    is_light: bool        # True = Day/Light, False = Night/Dark
    is_fa: bool           # True = Persian (RTL), False = English (LTR)
    palette: object       # Native ThemePalette from alan_dpi.ui.theme
    tokens: ThemeTokens


# ==================== 1. CENTRALIZED DESIGN TOKENS (SINGLE SOURCE OF TRUTH) ====================

def get_tokens(style_theme: str, is_light: bool) -> ThemeTokens:
    is_glass = (str(style_theme or "").strip().lower() == "glassmorphism")
    if is_glass:
        if is_light:
            return ThemeTokens(
                style_theme="glassmorphism", is_light=True,
                bg_window="transparent",
                bg_surface="rgba(255, 255, 255, 0.72)",
                bg_input="rgba(255, 255, 255, 0.78)",
                bg_input_hover="rgba(255, 255, 255, 0.92)",
                bg_input_focus="rgba(255, 255, 255, 0.96)",
                bg_code="rgba(255, 255, 255, 0.76)",
                bg_popup="#F8FAFD",
                bg_popup_sel="#F3E6C4",
                bg_table="rgba(255, 255, 255, 0.84)",
                bg_table_alt="rgba(232, 240, 250, 0.68)",
                bg_header="rgba(241, 246, 252, 0.92)",
                border_subtle="rgba(130, 152, 184, 0.52)",
                border_strong="rgba(110, 134, 168, 0.72)",
                border_focus="#C88A1E",
                text_primary="#0F172A",
                text_secondary="#334155",
                text_muted="#64748B",
                accent="#C88A1E",
                accent_text="#78350F",
                emerald="#047857",
                cyan="#0369A1",
                danger="#DC2626",
                sep="rgba(15, 23, 42, 0.12)",
                scroll_track="rgba(15, 23, 42, 0.05)",
                scroll_thumb="rgba(148, 163, 184, 0.70)",
            )
        return ThemeTokens(
            style_theme="glassmorphism", is_light=False,
            bg_window="transparent",
            bg_surface="rgba(255, 255, 255, 0.06)",
            bg_input="rgba(14, 18, 28, 0.44)",
            bg_input_hover="rgba(22, 28, 42, 0.62)",
            bg_input_focus="rgba(16, 22, 34, 0.74)",
            bg_code="rgba(10, 14, 22, 0.40)",
            bg_popup="#121620",
            bg_popup_sel="#292316",
            bg_table="rgba(10, 12, 18, 0.42)",
            bg_table_alt="rgba(255, 255, 255, 0.032)",
            bg_header="rgba(18, 22, 32, 0.74)",
            border_subtle="rgba(255, 255, 255, 0.17)",
            border_strong="rgba(245, 208, 107, 0.46)",
            border_focus="rgba(245, 208, 107, 0.86)",
            text_primary="#F8FAFC",
            text_secondary="#CBD5E1",
            text_muted="#94A3B8",
            accent="#E5BE66",
            accent_text="#FDE68A",
            emerald="#34D399",
            cyan="#38BDF8",
            danger="#F87171",
            sep="rgba(255, 255, 255, 0.11)",
            scroll_track="rgba(255, 255, 255, 0.04)",
            scroll_thumb="rgba(245, 208, 107, 0.42)",
        )
    # Neumorphic tokens
    if is_light:
        return ThemeTokens(
            style_theme="neumorphic", is_light=True,
            bg_window="#E9EFF7",
            bg_surface="#EEF3FA",
            bg_input="#F6F9FD",
            bg_input_hover="#FFFFFF",
            bg_input_focus="#FFFFFF",
            bg_code="#F4F7FC",
            bg_popup="#FFFFFF",
            bg_popup_sel="#F6EAC9",
            bg_table="#F8FAFC",
            bg_table_alt="#EEF3F9",
            bg_header="#E6EDF6",
            border_subtle="#CBD5E1",
            border_strong="#B0C0D4",
            border_focus="#C88A1E",
            text_primary="#0F172A",
            text_secondary="#334155",
            text_muted="#64748B",
            accent="#C88A1E",
            accent_text="#78350F",
            emerald="#047857",
            cyan="#0369A1",
            danger="#DC2626",
            sep="#DDE5F0",
            scroll_track="#E2E8F0",
            scroll_thumb="#94A3B8",
        )
    return ThemeTokens(
        style_theme="neumorphic", is_light=False,
        bg_window="#0E131D",
        bg_surface="#131926",
        bg_input="#101622",
        bg_input_hover="#151D2D",
        bg_input_focus="#141C2B",
        bg_code="#0B101A",
        bg_popup="#121826",
        bg_popup_sel="#262116",
        bg_table="#0D121B",
        bg_table_alt="#121825",
        bg_header="#151C2B",
        border_subtle="#242F44",
        border_strong="#34435E",
        border_focus="#E5BE66",
        text_primary="#F8FAFC",
        text_secondary="#CBD5E1",
        text_muted="#94A3B8",
        accent="#E5BE66",
        accent_text="#FDE68A",
        emerald="#34D399",
        cyan="#38BDF8",
        danger="#F87171",
        sep="rgba(255, 255, 255, 0.10)",
        scroll_track="rgba(255, 255, 255, 0.04)",
        scroll_thumb="rgba(229, 190, 102, 0.42)",
    )


# ==================== 2. REUSABLE UI STYLING PRIMITIVES (USED ACROSS ENTIRE APP) ====================

def style_code_editor(editor: QPlainTextEdit, tokens: ThemeTokens, is_fa: bool = True) -> None:
    """Unified FinalMask JSON & code editor box — adapts seamlessly to Neo/Glass x Dark/Light."""
    editor.setLayoutDirection(Qt.LayoutDirection.LeftToRight)
    _qss = (
        f"QPlainTextEdit {{"
        f"  background-color: {tokens.bg_code};"
        f"  color: {tokens.text_primary};"
        f"  border: 1.5px solid {tokens.border_subtle};"
        f"  border-radius: 11px;"
        f"  padding: 8px 11px;"
        f"  font-family: 'JetBrains Mono', 'Consolas', monospace;"
        f"  font-size: 11.5px;"
        f"  selection-background-color: {tokens.bg_popup_sel};"
        f"  selection-color: {tokens.accent_text};"
        f"}}"
        f"QPlainTextEdit:hover {{ border: 1.5px solid {tokens.border_strong}; background-color: {tokens.bg_input_hover}; }}"
        f"QPlainTextEdit:focus {{ border: 1.5px solid {tokens.border_focus}; background-color: {tokens.bg_input_focus}; }}"
    )
    if editor.styleSheet() != _qss:
        editor.setStyleSheet(_qss)


def style_combo_box(combo: QComboBox, tokens: ThemeTokens, is_fa: bool = True, is_outbound: bool = False) -> None:
    """
    Unified ComboBox + Popup View styler (used for Theme Selector, Final Outbound, DNS/IP combos).
    Eliminates ugly thick yellow outlines, harsh black DWM popups, and flat neon selection slabs.
    """
    combo.setLayoutDirection(Qt.LayoutDirection.RightToLeft if is_fa else Qt.LayoutDirection.LeftToRight)
    pad = "6px 12px" if is_outbound else "5px 11px"
    min_h = "30px" if is_outbound else "28px"
    rad = "11px" if is_outbound else "10px"
    combo.setStyleSheet(
        f"QComboBox {{"
        f"  background-color: {tokens.bg_input};"
        f"  color: {tokens.text_primary};"
        f"  border: 1.2px solid {tokens.border_subtle};"
        f"  border-radius: {rad};"
        f"  padding: {pad};"
        f"  min-height: {min_h};"
        f"  font-weight: 600;"
        f"}}"
        f"QComboBox:hover {{ background-color: {tokens.bg_input_hover}; border: 1.2px solid {tokens.border_strong}; }}"
        f"QComboBox:focus, QComboBox:on {{ background-color: {tokens.bg_input_focus}; border: 1.4px solid {tokens.border_focus}; }}"
        f"QComboBox::drop-down {{ border: none; background: transparent; width: 24px; }}"
    )

    # Popup list view + popup frame (100% opaque crisp surface with smooth thin scrollbar & refined selection pill)
    item_h = "32px" if is_outbound else "28px"
    view_qss = (
        f"QListView, QAbstractItemView {{"
        f"  background-color: {tokens.bg_popup};"
        f"  color: {tokens.text_primary};"
        f"  border: 1.2px solid {tokens.border_strong};"
        f"  border-radius: 11px;"
        f"  padding: 5px;"
        f"  outline: none;"
        f"}}"
        f"QListView::item, QAbstractItemView::item {{"
        f"  background-color: transparent;"
        f"  color: {tokens.text_primary};"
        f"  padding: 6px 11px;"
        f"  margin: 1px 2px;"
        f"  border-radius: 8px;"
        f"  min-height: {item_h};"
        f"  font-weight: 600;"
        f"}}"
        f"QListView::item:hover, QAbstractItemView::item:hover {{"
        f"  background-color: {tokens.bg_popup_sel};"
        f"  color: {tokens.accent_text};"
        f"}}"
        f"QListView::item:selected, QAbstractItemView::item:selected {{"
        f"  background-color: {tokens.bg_popup_sel};"
        f"  color: {tokens.accent_text};"
        f"  border: 1px solid {tokens.border_strong};"
        f"}}"
        f"QScrollBar:vertical {{ background: {tokens.scroll_track}; width: 6px; border-radius: 3px; margin: 4px 2px; }}"
        f"QScrollBar::handle:vertical {{ background: {tokens.scroll_thumb}; border-radius: 3px; min-height: 24px; }}"
        f"QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height: 0px; }}"
    )
    frame_qss = f"background-color: {tokens.bg_popup}; border: 1.2px solid {tokens.border_strong}; border-radius: 11px;"

    try:
        vw = combo.view()
        if vw is not None:
            vw.setLayoutDirection(Qt.LayoutDirection.RightToLeft if is_fa else Qt.LayoutDirection.LeftToRight)
            vpal = vw.palette()
            vpal.setColor(QPalette.ColorRole.Base, QColor(tokens.bg_popup))
            vpal.setColor(QPalette.ColorRole.Window, QColor(tokens.bg_popup))
            vpal.setColor(QPalette.ColorRole.Text, QColor(tokens.text_primary))
            vpal.setColor(QPalette.ColorRole.WindowText, QColor(tokens.text_primary))
            vpal.setColor(QPalette.ColorRole.Highlight, QColor(tokens.bg_popup_sel))
            vpal.setColor(QPalette.ColorRole.HighlightedText, QColor(tokens.accent_text))
            vw.setPalette(vpal)
            vw.setAutoFillBackground(True)
            vw.setStyleSheet(view_qss)
            cont = vw.parentWidget()
            if cont is not None and cont is not combo:
                cpal = cont.palette()
                cpal.setColor(QPalette.ColorRole.Window, QColor(tokens.bg_popup))
                cpal.setColor(QPalette.ColorRole.Base, QColor(tokens.bg_popup))
                cont.setPalette(cpal)
                cont.setAutoFillBackground(True)
                cont.setStyleSheet(frame_qss)
    except Exception:
        pass


def style_table_widget(table: QTableWidget, tokens: ThemeTokens, is_fa: bool = True) -> None:
    table.setLayoutDirection(Qt.LayoutDirection.RightToLeft if is_fa else Qt.LayoutDirection.LeftToRight)
    table.setStyleSheet(
        f"QTableWidget {{ background-color: {tokens.bg_table}; alternate-background-color: {tokens.bg_table_alt}; "
        f"color: {tokens.text_primary}; border: 1.2px solid {tokens.border_subtle}; border-radius: 12px; gridline-color: {tokens.sep}; }}"
        f"QTableWidget::item:hover {{ background-color: {tokens.bg_popup_sel}; }}"
        f"QTableWidget::item:selected {{ background-color: {tokens.bg_popup_sel}; color: {tokens.accent_text}; }}"
        f"QHeaderView::section {{ background-color: {tokens.bg_header}; color: {tokens.accent_text}; border: none; "
        f"border-bottom: 1.2px solid {tokens.border_subtle}; padding: 7px 6px; font-weight: 700; }}"
    )


def style_popup_menu(menu: QMenu, tokens: ThemeTokens, is_fa: bool = True) -> None:
    menu.setLayoutDirection(Qt.LayoutDirection.RightToLeft if is_fa else Qt.LayoutDirection.LeftToRight)
    pal = menu.palette()
    pal.setColor(QPalette.ColorRole.Window, QColor(tokens.bg_popup))
    pal.setColor(QPalette.ColorRole.Base, QColor(tokens.bg_popup))
    pal.setColor(QPalette.ColorRole.WindowText, QColor(tokens.text_primary))
    pal.setColor(QPalette.ColorRole.Text, QColor(tokens.text_primary))
    pal.setColor(QPalette.ColorRole.ButtonText, QColor(tokens.text_primary))
    menu.setPalette(pal)
    menu.setStyleSheet(
        f"QMenu {{ background-color: {tokens.bg_popup}; color: {tokens.text_primary}; border: 1.2px solid {tokens.border_strong}; border-radius: 11px; padding: 6px 5px; }} "
        f"QMenu::item {{ background-color: transparent; color: {tokens.text_primary}; padding: 7px 20px 7px 14px; border-radius: 7px; font-weight: 600; font-size: 12px; }} "
        f"QMenu::item:selected {{ background-color: {tokens.bg_popup_sel}; color: {tokens.accent_text}; }} "
        f"QMenu::item:disabled {{ color: {tokens.text_muted}; }} "
        f"QMenu::separator {{ height: 1px; background: {tokens.sep}; margin: 5px 10px; }}"
    )


def style_badge_pill(label: QLabel, tokens: ThemeTokens, kind: str = "accent") -> None:
    fg = tokens.emerald if kind == "emerald" else (tokens.cyan if kind == "cyan" else tokens.accent_text)
    bg = tokens.bg_surface if tokens.style_theme == "glassmorphism" else tokens.bg_input
    label.setStyleSheet(
        f"background-color: {bg}; color: {fg}; border: 1px solid {tokens.border_subtle}; "
        f"border-radius: 9px; padding: 3px 10px; font-weight: 700;"
    )


# ==================== 3. NATIVE PALETTE & GLOBAL QSS ====================

def _palette_matches_lightness(pal, is_light: bool) -> bool:
    if hasattr(pal, "is_dark") and isinstance(getattr(pal, "is_dark"), bool):
        return pal.is_dark == (not is_light)
    for k in ("canvas", "bg", "window_bg", "surface", "base_bg", "background", "bg_primary"):
        cv = getattr(pal, k, None)
        if isinstance(cv, str) and cv.startswith("#"):
            return (QColor(cv).lightness() > 130) == bool(is_light)
    return True


def resolve_native_palette(is_light: bool):
    try:
        from alan_dpi.ui import theme as _th
        mode_str = "light" if is_light else "dark"
        for fn_name in ("get_palette", "build_palette", "create_palette", "palette_for_mode"):
            fn = getattr(_th, fn_name, None)
            if callable(fn):
                for arg in (mode_str, not is_light, is_light):
                    try:
                        cand = fn(arg)
                        if cand is not None and _palette_matches_lightness(cand, is_light):
                            return cand
                    except TypeError:
                        continue
        const_names = (
            ("LIGHT_PALETTE", "DAY_PALETTE", "LIGHT_THEME", "PALETTE_LIGHT", "LIGHT")
            if is_light else
            ("DARK_PALETTE", "NIGHT_PALETTE", "DARK_THEME", "PALETTE_DARK", "DARK")
        )
        for nm in const_names:
            cand = getattr(_th, nm, None)
            if cand is not None:
                return cand
        for _k, v in vars(_th).items():
            if hasattr(v, "is_dark") and isinstance(getattr(v, "is_dark"), bool):
                if getattr(v, "is_dark") == (not is_light):
                    return v
    except Exception:
        pass
    return None


def _build_native_stylesheet(pal, is_light: bool) -> str:
    try:
        from alan_dpi.ui.theme import build_stylesheet as _bs
        if pal is not None:
            try:
                res = _bs(pal)
                if isinstance(res, str):
                    return res
            except TypeError:
                pass
        for arg in ("light" if is_light else "dark", not is_light):
            try:
                res = _bs(arg)
                if isinstance(res, str):
                    return res
            except TypeError:
                continue
        res = _bs()
        return res if isinstance(res, str) else ""
    except Exception:
        return ""


def _build_unified_qss(state: ThemeState) -> str:
    from alan_dpi.ui.pages import build_glassmorphism_stylesheet, build_neumorphic_widget_polish_qss
    tk = state.tokens
    common = (
        "QLabel { background: transparent; }\n"
        f"QSpinBox, QLineEdit {{ background-color: {tk.bg_input}; color: {tk.text_primary}; "
        f"border: 1.2px solid {tk.border_subtle}; border-radius: 10px; padding: 5px 10px; }}\n"
        f"QSpinBox:hover, QLineEdit:hover {{ background-color: {tk.bg_input_hover}; border: 1.2px solid {tk.border_strong}; }}\n"
        f"QSpinBox:focus, QLineEdit:focus {{ background-color: {tk.bg_input_focus}; border: 1.4px solid {tk.border_focus}; }}\n"
    )
    if state.style_theme == "glassmorphism":
        return build_glassmorphism_stylesheet(is_light=state.is_light) + "\n" + common
    native_qss = _build_native_stylesheet(state.palette, state.is_light)
    scoped_root = (
        f"QMainWindow {{ background-color: {tk.bg_window}; color: {tk.text_primary}; }}\n"
        f"QWidget#AlanCentralCanvas {{ background-color: {tk.bg_window}; }}\n"
    )
    return scoped_root + native_qss + "\n" + build_neumorphic_widget_polish_qss(is_light=state.is_light) + "\n" + common


# ==================== 4. DEDICATED PER-LAYER APPLY FUNCTIONS ====================

def apply_window_and_backdrops(win, state: ThemeState) -> None:
    from alan_dpi.ui.animated_widgets import (
        build_window_frosted_backdrops,
        set_glass_light_mode,
        set_global_ui_visual_style,
    )
    if state.palette is not None:
        for attr in ("_palette", "palette_obj", "palette_theme", "current_palette"):
            if hasattr(win, attr):
                try:
                    setattr(win, attr, state.palette)
                except Exception:
                    pass

    set_glass_light_mode(state.is_light, win)
    set_global_ui_visual_style(state.style_theme, win)

    cw = win.centralWidget() if hasattr(win, "centralWidget") else None
    if cw is not None:
        if not cw.objectName():
            cw.setObjectName("AlanCentralCanvas")
        if state.style_theme == "glassmorphism":
            cw.setStyleSheet(f"QWidget#{cw.objectName()} {{ background: transparent; }}")
        else:
            cw.setStyleSheet(f"QWidget#{cw.objectName()} {{ background-color: {state.tokens.bg_window}; }}")

    if state.style_theme == "glassmorphism":
        win._alan_glass_cached_key = None
        build_window_frosted_backdrops(win, is_light=state.is_light)

    win.setStyleSheet(_build_unified_qss(state))


def apply_cards_and_containers(win, state: ThemeState) -> None:
    pal = state.palette
    if pal is None:
        return
    for w in win.findChildren(QWidget):
        if w is win:
            continue
        for m_name in ("apply_theme", "apply_palette", "set_theme", "set_palette", "update_theme", "update_palette", "set_theme_palette"):
            fn = getattr(w, m_name, None)
            if callable(fn):
                try:
                    fn(pal)
                    break
                except TypeError:
                    try:
                        fn("light" if state.is_light else "dark")
                        break
                    except Exception:
                        pass
                except Exception:
                    pass
        for p_attr in ("_palette", "palette_obj", "_theme_palette", "_pal", "_theme"):
            cur_v = getattr(w, p_attr, None)
            if cur_v is not None and not isinstance(cur_v, (str, bool, int, float, QPalette)):
                if hasattr(cur_v, "is_dark") or hasattr(cur_v, "surface") or hasattr(cur_v, "bg") or hasattr(cur_v, "canvas"):
                    try:
                        setattr(w, p_attr, pal)
                    except Exception:
                        pass
        w.update()


def apply_inputs_and_combos(win, state: ThemeState) -> None:
    tk = state.tokens
    hp = getattr(win, "home_page", None)
    for cb in win.findChildren(QComboBox):
        is_out = bool(hp is not None and hp.isAncestorOf(cb))
        style_combo_box(cb, tk, is_fa=state.is_fa, is_outbound=is_out)

    for ed in win.findChildren(QPlainTextEdit):
        if ed.isReadOnly() and "log" in (ed.objectName() or "").lower():
            continue
        style_code_editor(ed, tk, is_fa=state.is_fa)


def apply_buttons_and_tabs(win, state: ThemeState) -> None:
    tk = state.tokens
    btn_qss = (
        f"QPushButton {{ background-color: {tk.bg_input}; color: {tk.text_primary}; "
        f"border: 1.1px solid {tk.border_subtle}; border-radius: 10px; font-weight: 700; }}"
        f"QPushButton:hover {{ background-color: {tk.bg_popup_sel}; border: 1.2px solid {tk.border_focus}; color: {tk.accent_text}; }}"
    )
    brand_qss = f"color: {tk.text_primary}; font-weight: 800; background: transparent;"

    for w in win.findChildren(QWidget):
        if type(w).__name__ == "TopBrandHeaderBar":
            for ch in w.findChildren(QWidget):
                if isinstance(ch, QPushButton) and type(ch) is QPushButton:
                    ch.setStyleSheet(btn_qss)
                elif isinstance(ch, QLabel):
                    txt = (ch.text() or "").strip()
                    if "Alan-RIP-Dpi" in txt:
                        ch.setStyleSheet(brand_qss)
                    elif txt and (txt.startswith("v1.") or txt.upper() in ("EN", "FA") or "border" in (ch.styleSheet() or "")):
                        style_badge_pill(ch, tk, kind="accent")

    hp = getattr(win, "home_page", None)
    if hp is not None:
        if hasattr(hp, "btn_open_home_hub") and hasattr(hp.btn_open_home_hub, "set_label_text"):
            hp.btn_open_home_hub.set_label_text("\u200fمرکز مخزن و سرعت" if state.is_fa else "Repo & Speed Hub")
        for lbl in hp.findChildren(QLabel):
            txt = (lbl.text() or "").strip().upper()
            if txt in ("OFF", "ON", "AUTO", "MANUAL", "ADMIN"):
                style_badge_pill(lbl, tk, kind="accent")

    cp = getattr(win, "configs_page", None)
    if cp is not None:
        if hasattr(cp, "btn_open_dns_profiles") and hasattr(cp.btn_open_dns_profiles, "set_label_text"):
            cp.btn_open_dns_profiles.set_label_text("\u200fپروفایل‌های DNS" if state.is_fa else "DNS Profiles")
        if hasattr(cp, "btn_send_cfg_to_lab") and hasattr(cp.btn_send_cfg_to_lab, "set_label_text"):
            cp.btn_send_cfg_to_lab.set_label_text("\u200fارسال به آزمایشگاه ▾" if state.is_fa else "Send to Lab ▾")


def apply_labels_and_text(win, state: ThemeState) -> None:
    for lbl in win.findChildren(QLabel):
        if lbl.autoFillBackground():
            txt = (lbl.text() or "").strip().upper()
            q = lbl.styleSheet() or ""
            if not (txt in ("OFF", "ON", "AUTO", "MANUAL", "ADMIN") or txt.startswith("V1.") or "border:" in q or "border-radius:" in q):
                lbl.setAutoFillBackground(False)


def apply_tables_and_menus(win, state: ThemeState) -> None:
    tk = state.tokens
    menus = list(win.findChildren(QMenu))
    trays = list(win.findChildren(QSystemTrayIcon))
    for _v in list(vars(win).values()):
        if isinstance(_v, QSystemTrayIcon) and _v not in trays:
            trays.append(_v)
        elif isinstance(_v, QMenu) and _v not in menus:
            menus.append(_v)
    for _tr in trays:
        _cm = _tr.contextMenu()
        if _cm is not None and _cm not in menus:
            menus.append(_cm)

    for _m in menus:
        try:
            style_popup_menu(_m, tk, is_fa=state.is_fa)
            if not getattr(_m, "_orch_tray_hooked", False):
                _m._orch_tray_hooked = True
                _m.aboutToShow.connect(lambda _w=win: ThemeOrchestrator.refresh_menus_only(_w))
        except Exception:
            pass


def apply_language_and_direction(win, state: ThemeState) -> None:
    is_glass = (state.style_theme == "glassmorphism")
    for attr in ("routing_page", "settings_page", "lab_page"):
        pg = getattr(win, attr, None)
        if pg is not None and hasattr(pg, "sync_theme_and_language"):
            try:
                pg.sync_theme_and_language(state.is_light, is_glass, state.is_fa)
            except Exception:
                pass


# ==================== 5. CENTRAL ORCHESTRATOR FACADE (ZERO RESET PERSISTENCE) ====================

class ThemeOrchestrator:
    """
    Bulletproof single-source Theme & Language Orchestrator (v1.8.0):
      - Deterministic repo-root `configs/ui_state.json` + mirrored `settings.json`
      - Boot-guard lock prevents late startup timers/signals from overwriting saved Glassmorphism/Day/Lang
      - Saves explicitly on every user change AND on closeEvent
    """

    @staticmethod
    def _configs_dir(win=None) -> str:
        # Always anchor deterministically to <project_root>/configs so read & write NEVER diverge!
        root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
        cfg = os.path.join(root, "configs")
        if win is not None:
            ctrl = getattr(win, "controller", None)
            if ctrl is not None and hasattr(ctrl, "engine"):
                rp = getattr(ctrl.engine, "repo_path", "")
                if rp and os.path.isdir(os.path.dirname(os.path.abspath(rp))):
                    return os.path.dirname(os.path.abspath(rp))
        return cfg

    @classmethod
    def _state_file(cls, win=None) -> str:
        return os.path.join(cls._configs_dir(win), "ui_state.json")

    @classmethod
    def read_persisted_state(cls, win=None) -> dict:
        out = {}
        fp = cls._state_file(win)
        if os.path.isfile(fp):
            try:
                with open(fp, "r", encoding="utf-8-sig") as fh:
                    obj = json.load(fh)
                if isinstance(obj, dict):
                    out.update(obj)
            except Exception:
                pass
        if win is not None:
            ctrl = getattr(win, "controller", None)
            if ctrl is not None and hasattr(ctrl, "engine"):
                st = ctrl.engine.settings
                if not out.get("ui_style_theme") and getattr(st, "ui_style_theme", ""):
                    out["ui_style_theme"] = str(st.ui_style_theme)
        return out

    @classmethod
    def save_state(cls, win, state: ThemeState, force: bool = False) -> None:
        if not force:
            if getattr(win, "_orch_restoring", False):
                return
            guard_until = float(getattr(win, "_orch_boot_guard_until", 0.0) or 0.0)
            if time.monotonic() < guard_until:
                return
        fp = cls._state_file(win)
        data = {
            "ui_style_theme": state.style_theme,
            "is_light": bool(state.is_light),
            "language": "fa" if state.is_fa else "en",
        }
        try:
            os.makedirs(os.path.dirname(fp), exist_ok=True)
            tmp = fp + ".tmp"
            with open(tmp, "w", encoding="utf-8") as fh:
                json.dump(data, fh, indent=2, ensure_ascii=False)
            os.replace(tmp, fp)
        except Exception:
            pass
        ctrl = getattr(win, "controller", None)
        if ctrl is not None and hasattr(ctrl, "engine"):
            try:
                st = ctrl.engine.settings
                st.ui_style_theme = data["ui_style_theme"]
                if hasattr(st, "language"):
                    st.language = data["language"]
                if hasattr(st, "dark_mode"):
                    st.dark_mode = not data["is_light"]
                for _sm in ("_save_settings", "save_settings", "_persist_settings", "persist_settings"):
                    _fn = getattr(ctrl.engine, _sm, None)
                    if callable(_fn):
                        _fn()
                        break
            except Exception:
                pass

    @classmethod
    def save_current_state(cls, win) -> None:
        from alan_dpi.ui.animated_widgets import get_global_ui_visual_style, is_app_persian, is_glass_light_mode
        eff_style = str(getattr(win, "_orch_active_style", "") or get_global_ui_visual_style() or "neumorphic")
        eff_light = bool(getattr(win, "_orch_active_light", is_glass_light_mode(win)))
        eff_fa = bool(getattr(win, "_orch_active_fa", is_app_persian(win)))
        st = ThemeState(
            style_theme=eff_style,
            is_light=eff_light,
            is_fa=eff_fa,
            palette=None,
            tokens=get_tokens(eff_style, eff_light),
        )
        cls.save_state(win, st, force=True)

    @classmethod
    def refresh_menus_only(cls, win) -> None:
        from alan_dpi.ui.animated_widgets import get_global_ui_visual_style, is_app_persian, is_glass_light_mode
        eff_style = str(getattr(win, "_orch_active_style", "") or get_global_ui_visual_style() or "neumorphic")
        eff_light = is_glass_light_mode(win)
        eff_fa = is_app_persian(win)
        st = ThemeState(
            style_theme=eff_style,
            is_light=eff_light,
            is_fa=eff_fa,
            palette=None,
            tokens=get_tokens(eff_style, eff_light),
        )
        apply_tables_and_menus(win, st)

    @classmethod
    def apply_all(
        cls,
        win,
        style_theme: Optional[str] = None,
        is_light: Optional[bool] = None,
        is_fa: Optional[bool] = None,
        persist: bool = True,
        user_initiated: bool = False,
    ) -> ThemeState:
        from alan_dpi.ui.animated_widgets import get_global_ui_visual_style, is_app_persian, is_glass_light_mode

        if getattr(win, "_orch_applying", False):
            eff_s = str(style_theme or getattr(win, "_orch_active_style", "") or get_global_ui_visual_style())
            eff_l = is_glass_light_mode(win) if is_light is None else bool(is_light)
            eff_f = is_app_persian(win) if is_fa is None else bool(is_fa)
            return ThemeState(eff_s, eff_l, eff_f, resolve_native_palette(eff_l), get_tokens(eff_s, eff_l))

        win._orch_applying = True
        try:
            eff_style = str(style_theme or getattr(win, "_orch_active_style", "") or get_global_ui_visual_style() or "neumorphic").strip().lower()
            if eff_style not in ("neumorphic", "glassmorphism"):
                eff_style = "neumorphic"
            eff_light = is_glass_light_mode(win) if is_light is None else bool(is_light)
            eff_fa = is_app_persian(win) if is_fa is None else bool(is_fa)
            pal = resolve_native_palette(eff_light)
            tokens = get_tokens(eff_style, eff_light)
            state = ThemeState(style_theme=eff_style, is_light=eff_light, is_fa=eff_fa, palette=pal, tokens=tokens)

            win._orch_active_style = eff_style
            win._orch_active_light = eff_light
            win._orch_active_fa = eff_fa

            prev_upd = win.updatesEnabled()
            win.setUpdatesEnabled(False)
            try:
                apply_window_and_backdrops(win, state)
                apply_cards_and_containers(win, state)
                apply_inputs_and_combos(win, state)
                apply_buttons_and_tabs(win, state)
                apply_labels_and_text(win, state)
                apply_tables_and_menus(win, state)
                apply_language_and_direction(win, state)

                rp = getattr(win, "routing_page", None) or getattr(win, "settings_page", None)
                if rp is not None and hasattr(rp, "pro_theme_combo"):
                    idx = rp.pro_theme_combo.findData(eff_style)
                    if idx >= 0 and rp.pro_theme_combo.currentIndex() != idx:
                        rp.pro_theme_combo.blockSignals(True)
                        rp.pro_theme_combo.setCurrentIndex(idx)
                        rp.pro_theme_combo.blockSignals(False)
            finally:
                win.setUpdatesEnabled(prev_upd)

            if persist and (user_initiated or time.monotonic() >= float(getattr(win, "_orch_boot_guard_until", 0.0) or 0.0)):
                cls.save_state(win, state, force=bool(user_initiated))

            win.update()
            return state
        finally:
            win._orch_applying = False

    @classmethod
    def restore_on_boot(cls, win, day_toggle_name: str = "", lang_toggle_name: str = "") -> ThemeState:
        """
        Restores saved Glassmorphism/Neumorphic + Day/Night + FA/EN synchronously on boot
        AND locks boot-guard for 2.0s so late startup timers CANNOT reset the theme!
        """
        from alan_dpi.ui.animated_widgets import is_app_persian, is_glass_light_mode

        win._orch_restoring = True
        win._orch_boot_guard_until = time.monotonic() + 2.0
        try:
            saved = cls.read_persisted_state(win)
            target_style = str(saved.get("ui_style_theme") or "neumorphic").strip().lower()
            if target_style not in ("neumorphic", "glassmorphism"):
                target_style = "neumorphic"
            target_light = saved.get("is_light")
            target_lang = str(saved.get("language") or "").strip().lower()

            if target_lang in ("fa", "en"):
                want_fa = (target_lang == "fa")
                if is_app_persian(win) != want_fa:
                    fn_l = getattr(win, lang_toggle_name, None) if lang_toggle_name else None
                    if callable(fn_l):
                        try:
                            fn_l()
                        except Exception:
                            pass

            if isinstance(target_light, bool) and is_glass_light_mode(win) != target_light:
                fn_d = getattr(win, day_toggle_name, None) if day_toggle_name else None
                if callable(fn_d):
                    try:
                        fn_d()
                    except Exception:
                        pass
                # Also sync window boolean flags directly if native toggle didn't flip them
                for attr in ("_is_dark", "is_dark", "_dark_mode", "dark_mode"):
                    if hasattr(win, attr) and isinstance(getattr(win, attr), bool):
                        setattr(win, attr, not target_light)

            eff_light = bool(target_light) if isinstance(target_light, bool) else is_glass_light_mode(win)
            eff_fa = (target_lang == "fa") if target_lang in ("fa", "en") else is_app_persian(win)
            win._orch_boot_target = (target_style, eff_light, eff_fa)
            win._orch_active_style = target_style
            win._orch_active_light = eff_light
            win._orch_active_fa = eff_fa

            ctrl = getattr(win, "controller", None)
            if ctrl is not None and hasattr(ctrl, "engine"):
                try:
                    ctrl.engine.settings.ui_style_theme = target_style
                    if hasattr(ctrl.engine.settings, "language"):
                        ctrl.engine.settings.language = "fa" if eff_fa else "en"
                    if hasattr(ctrl.engine.settings, "dark_mode"):
                        ctrl.engine.settings.dark_mode = not eff_light
                except Exception:
                    pass

            st = cls.apply_all(win, style_theme=target_style, is_light=eff_light, is_fa=eff_fa, persist=False)
            # Arm boot-guard AFTER synchronous boot apply completes so slow first-paint never expires it!
            win._orch_boot_guard_until = time.monotonic() + 3.5

            def _post_boot_assert():
                bt = getattr(win, "_orch_boot_target", None)
                if isinstance(bt, tuple) and len(bt) == 3:
                    win._orch_restoring = True
                    try:
                        cls.apply_all(win, style_theme=bt[0], is_light=bt[1], is_fa=bt[2], persist=False)
                        win._orch_boot_guard_until = time.monotonic() + 1.5
                    finally:
                        win._orch_restoring = False

            QTimer.singleShot(280, _post_boot_assert)
            return st
        finally:
            win._orch_restoring = False
