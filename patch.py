import os
import sys

BASE_DIR = os.path.dirname(os.path.abspath(__file__))


def fix_vector_icon_button_call():
    path = os.path.join(BASE_DIR, "alan_dpi", "ui", "pages.py")
    with open(path, "r", encoding="utf-8-sig") as fh:
        src = fh.read()

    old_call = 'page.btn_home_e2e_ping = VectorIconButton("refresh", ping_card)'
    new_call = 'page.btn_home_e2e_ping = VectorIconButton("refresh", 24)'

    if old_call in src:
        src = src.replace(old_call, new_call, 1)
    elif new_call not in src:
        raise RuntimeError("Target VectorIconButton call not found in pages.py")

    compile(src, path, "exec")
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(src)
    print("[OK] pages.py fixed: VectorIconButton('refresh', 24) signature corrected.")


def verify_layout_cleanliness():
    if BASE_DIR not in sys.path:
        sys.path.insert(0, BASE_DIR)

    from PySide6.QtWidgets import QApplication
    from alan_dpi.ui.pages import HomeLocationHubDialog, HomePage, LabPage

    app = QApplication.instance() or QApplication([])

    hp = HomePage()
    assert not hasattr(hp, "home_3tab_hub"), "Bloated bottom card still attached to HomePage!"
    assert hasattr(hp, "btn_open_home_hub") and hasattr(hp, "btn_home_e2e_ping")
    assert hp.btn_open_home_hub.parentWidget() is not hp, "Hub button must sit inside control NeuCard!"
    hp.home_e2e_ping_finished.emit(112)
    app.processEvents()
    if getattr(hp, "_e2e_ping_value_lbl", None) is not None:
        assert hp._e2e_ping_value_lbl.text() == "112 ms"
        hp.reset_home_e2e_ping_ui()
        assert hp._e2e_ping_value_lbl.text() == "---"
    print(f"[PASS] HomePage layout verified (Hub button parent='{type(hp.btn_open_home_hub.parentWidget()).__name__}', E2E ping inline).")

    dlg = HomeLocationHubDialog(None)
    assert dlg.hub_tabs.count() == 3
    dlg.close()
    print("[PASS] HomeLocationHubDialog 3-tab modal verified.")

    lp = LabPage()
    top_item = lp.layout().itemAt(0)
    top_has_scanner = False
    if top_item is not None:
        if top_item.widget() is lp.btn_open_universal_ip_scanner:
            top_has_scanner = True
        elif top_item.layout() is not None:
            for i in range(top_item.layout().count()):
                if top_item.layout().itemAt(i).widget() is lp.btn_open_universal_ip_scanner:
                    top_has_scanner = True
    assert not top_has_scanner, "Scanner button is still in LabPage top header!"
    print(f"[PASS] LabPage top header clean (Scanner button parent='{type(lp.btn_open_universal_ip_scanner.parentWidget()).__name__}').")


if __name__ == "__main__":
    fix_vector_icon_button_call()
    verify_layout_cleanliness()