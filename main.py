import os
import sys

from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import QApplication

from core import win


def main():
    # citirea directă a discului cere drepturi de administrator; fără ele rămâne doar Coșul
    if not win.is_admin() and "--fara-admin" not in sys.argv and win.relaunch_as_admin(__file__, ["--fara-admin"]):
        return 0
    from ui.window import MainWindow
    QApplication.setAttribute(Qt.AA_EnableHighDpiScaling)
    QApplication.setAttribute(Qt.AA_UseHighDpiPixmaps)
    app = QApplication(sys.argv)
    app.setApplicationName("Recovery Files")
    window = MainWindow()
    window.show()
    return app.exec_()


if __name__ == "__main__":
    os.chdir(os.path.dirname(os.path.abspath(__file__)))
    sys.exit(main())
