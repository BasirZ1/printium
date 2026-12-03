import ctypes
import sys

from PySide6.QtCore import QLockFile, QTimer
from PySide6.QtGui import QFont
from PySide6.QtWidgets import QApplication, QMessageBox

from config import load_config
from printing import DATA_DIR
from ui import PrintiumWindow


def main():
    application = QApplication(sys.argv)
    application.setApplicationName("Printium")
    application.setOrganizationName("Basirsoft")
    application.setFont(QFont("Segoe UI", 10))
    try:
        config = load_config()
    except Exception:
        QMessageBox.critical(None, "Printium", "Printium's deployment configuration is invalid. Contact the installer.")
        return 1
    smoke_test = "--smoke-test" in sys.argv
    # All instances using the same attempt journal must share one process lock, even across Windows sessions.
    lock = None
    if not smoke_test:
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        lock = QLockFile(str(DATA_DIR / "printium.lock"))
        if not lock.tryLock(100):
            QMessageBox.information(None, config.app_name, "Printium is already running.")
            return 0
    if sys.platform == "win32":
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("Basirsoft.Printium")
    window = PrintiumWindow(config, settings={} if smoke_test else None, auto_resume=not smoke_test)
    if smoke_test and window.windowIcon().pixmap(32, 32).isNull():
        return 1
    window.show()
    if smoke_test:
        # Packaging checks must exercise the real window without using a saved account or printer.
        QTimer.singleShot(500, window.close)
    result = application.exec()
    if lock:
        lock.unlock()
    return result


if __name__ == "__main__":
    import multiprocessing
    multiprocessing.freeze_support()
    sys.exit(main())
