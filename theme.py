def stylesheet(dark, chevron):
    colors = dict(bg="#151b28", card="#1e2737", text="#e6edf9", muted="#a0aec4", line="#334158",
                  hover="#28364d", selected="#2b426f") if dark else dict(
        bg="#f4f6fb", card="#ffffff", text="#202c43", muted="#758197", line="#e3e8f1", hover="#f0f4fd", selected="#eaf0ff")
    return """
        QWidget { color: %(text)s; font-family: 'Segoe UI'; font-size: 13px; }
        QMainWindow, QWidget#page { background: %(bg)s; }
        QFrame#card, QFrame#tableCard { background: %(card)s; border: 1px solid %(line)s; border-radius: 14px; }
        QLabel { background: transparent; }
        QLabel#brand { font-size: 15px; font-weight: 650; }
        QLabel#heading { font-size: 25px; font-weight: 650; }
        QLabel#muted, QLabel#status { color: %(muted)s; }
        QLabel#error { color: #dd5365; }
        QLabel#badge { border: 1px solid %(line)s; border-radius: 7px; padding: 7px 10px; color: %(muted)s; }
        QLineEdit, QComboBox { background: %(card)s; border: 1px solid %(line)s; border-radius: 8px; padding: 10px 12px; min-height: 19px; selection-background-color: #315cdd; }
        QLineEdit:focus, QComboBox:focus { border: 1px solid #6080e7; }
        QLineEdit:disabled { color: %(muted)s; }
        QComboBox::drop-down { border: none; width: 30px; }
        QComboBox::down-arrow { image: url('%(chevron)s'); width: 16px; height: 16px; }
        QComboBox QAbstractItemView { background: %(card)s; color: %(text)s; border: 1px solid %(line)s; selection-background-color: %(selected)s; padding: 5px; outline: 0; }
        QPushButton, QToolButton { background: %(card)s; border: 1px solid %(line)s; border-radius: 8px; padding: 9px 14px; min-height: 19px; }
        QPushButton:hover, QToolButton:hover { background: %(hover)s; }
        QPushButton:disabled, QToolButton:disabled { color: %(muted)s; background: %(bg)s; }
        QPushButton#primary { background: #315cdd; color: white; border: 1px solid #315cdd; font-weight: 600; }
        QPushButton#primary:hover { background: #254cc5; }
        QPushButton#primary:disabled { background: #8496cb; border-color: #8496cb; color: #eef2ff; }
        QToolButton#iconButton { border: none; background: transparent; font-size: 18px; padding: 5px; }
        QTableWidget { background: %(card)s; alternate-background-color: %(card)s; border: none; gridline-color: %(line)s; outline: 0; selection-background-color: %(selected)s; selection-color: %(text)s; }
        QTableWidget::item { padding: 9px; border-bottom: 1px solid %(line)s; }
        QHeaderView::section { background: %(card)s; color: %(muted)s; border: none; border-bottom: 1px solid %(line)s; padding: 11px 9px; font-weight: 500; }
        QPlainTextEdit { background: %(card)s; border: 1px solid %(line)s; border-radius: 8px; padding: 8px; font-size: 12px; }
        QDialog { background: %(bg)s; }
        QScrollBar:vertical { background: transparent; width: 9px; margin: 2px; }
        QScrollBar::handle:vertical { background: %(line)s; border-radius: 3px; min-height: 24px; }
        QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; }
        QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical { background: none; }
        QToolTip { background: %(card)s; color: %(text)s; border: 1px solid %(line)s; padding: 5px; }
    """ % {**colors, "chevron": chevron}
