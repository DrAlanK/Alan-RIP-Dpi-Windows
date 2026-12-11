import os
import shutil
import sys

DIST_DIR = os.path.abspath(sys.argv[1] if len(sys.argv) > 1 else os.path.join("dist", "Alan-RIP-Dpi"))
KEEP_NETWORK = False
KEEP_SVG = False


def dir_size_mb(path: str) -> float:
    total = 0
    for r, _d, fs in os.walk(path):
        for f in fs:
            fp = os.path.join(r, f)
            try:
                total += os.path.getsize(fp)
            except OSError:
                pass
    return total / (1024.0 * 1024.0)


def main() -> None:
    if not os.path.isdir(DIST_DIR):
        print(f"[ERROR] dist directory not found: {DIST_DIR}")
        sys.exit(1)

    before_mb = dir_size_mb(DIST_DIR)
    removed_files = 0
    removed_dirs = 0

    drop_dll_prefixes = [
        "opengl32sw", "d3dcompiler_47", "qt6pdf", "qt6qml", "qt6quick",
        "qt6virtualkeyboard", "qt6webengine", "qt6multimedia", "qt6designer",
        "qt6sql", "qt63d", "qt6charts", "qt6dbus", "qt6opengl", "qt6printsupport",
        "qt6labs", "qt6shadertools", "qt6positioning", "qt6sensors", "qt6serialport",
        "qt6bluetooth", "qt6nfc", "qt6remoteobjects", "qt6scxml", "qt6statemachine",
        "qt6test", "qt6webchannel", "qt6websockets", "qt6xml", "qt6concurrent",
    ]
    if not KEEP_NETWORK:
        drop_dll_prefixes.append("qt6network")
    if not KEEP_SVG:
        drop_dll_prefixes.append("qt6svg")

    drop_dir_names = {
        "translations", "qml", "qmltooling", "sqldrivers", "tls",
        "networkinformation", "generic", "platforminputcontexts",
        "assetimporters", "renderers", "sceneparsers", "geoservices",
        "multimedia", "position", "printsupport", "designer", "canbus",
        "sensors", "webview", "__pycache__",
    }
    if not KEEP_SVG:
        drop_dir_names.add("iconengines")

    keep_imageformats = {"qico.dll", "qpng.dll", "qjpeg.dll"}

    for root, dirs, files in os.walk(DIST_DIR, topdown=True):
        # 1. Remove heavy unused subdirectories
        for d in list(dirs):
            if d.lower() in drop_dir_names:
                dp = os.path.join(root, d)
                shutil.rmtree(dp, ignore_errors=True)
                dirs.remove(d)
                removed_dirs += 1

        in_imgfmt = os.path.basename(root).lower() == "imageformats"
        for fn in files:
            low = fn.lower()
            fp = os.path.join(root, fn)
            should_drop = False

            if in_imgfmt and low.endswith(".dll") and low not in keep_imageformats:
                should_drop = True
            elif low.endswith((".pyi", ".pdb", ".lib", ".exp", ".ilk", ".h", ".hpp")):
                should_drop = True
            elif low.endswith(".dll") and any(low.startswith(pref) for pref in drop_dll_prefixes):
                should_drop = True

            if should_drop:
                try:
                    os.remove(fp)
                    removed_files += 1
                except OSError:
                    pass

    after_mb = dir_size_mb(DIST_DIR)
    saved_mb = max(0.0, before_mb - after_mb)
    print(f"[PRUNE] Before: {before_mb:.1f} MB -> After: {after_mb:.1f} MB (Saved {saved_mb:.1f} MB | -{removed_files} files, -{removed_dirs} dirs)")


if __name__ == "__main__":
    main()
