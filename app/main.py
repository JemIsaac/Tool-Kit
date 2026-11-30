"""Toolkit – entry point."""
from __future__ import annotations

import sys

from PySide6.QtWidgets import QApplication

from toolkit import APP_ID, APP_NAME, ORG_NAME, __version__


def main() -> int:
    if sys.platform.startswith("win"):
        try:  # own taskbar icon instead of the Python one
            import ctypes
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(f"{ORG_NAME}.{APP_ID}")
        except Exception:
            pass
    from toolkit import migrate
    migrate.run()                     # one-time move of settings from the app's earlier names
    import os
    from toolkit.settings import settings
    if "QT_SCALE_FACTOR" not in os.environ:   # whole-app size (Settings › Interface size); a bit compact by default
        try:
            f = float(settings.get("ui_scale"))
        except (TypeError, ValueError):
            f = 0.9
        if 0.6 <= f <= 1.6 and abs(f - 1.0) > 0.01:
            os.environ["QT_SCALE_FACTOR"] = f"{f:g}"
    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    app.setOrganizationName(ORG_NAME)
    app.setApplicationVersion(__version__)

    from toolkit.ui import theme
    from toolkit.ui.main_window import MainWindow

    theme.apply(app)
    w = MainWindow()
    w.show()
    # links passed on the command line (e.g. "Open with")
    for arg in sys.argv[1:]:
        w.add_from_text(arg)
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
