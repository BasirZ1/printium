import queue
import threading
import time
from datetime import datetime
from uuid import uuid4

import win32print
from PySide6.QtCore import Qt, QTimer, QUrl
from PySide6.QtGui import QAction, QColor, QDesktopServices, QIcon
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QComboBox, QDialog, QDialogButtonBox,
                               QFrame, QHBoxLayout, QHeaderView, QLabel, QLineEdit, QMainWindow,
                               QMessageBox, QPlainTextEdit, QPushButton, QScrollArea, QSizePolicy, QStackedWidget,
                               QTableWidget, QTableWidgetItem, QToolButton, QVBoxLayout, QWidget)

from client import ApiError, Client
from config import load_config, valid_server_code
from i18n import translate
from printing import DATA_DIR, load_settings, render_pdf, save_settings
from theme import stylesheet
from worker import Worker
from preview import PreviewDialog


class PrintiumWindow(QMainWindow):
    def __init__(self, config=None, settings=None, auto_resume=True):
        super().__init__()
        self.config = config or load_config()
        self.settings = dict(load_settings() if settings is None else settings)
        self.settings.setdefault("clientId", str(uuid4()))
        self.language = self.settings.get("language", self.config.language)
        self.dark = self.settings.get("dark", False)
        self.settings['loadedPaper'] = {}
        self.events = queue.Queue()
        self.worker = None
        self.client = None
        self.user = None
        self.jobs = {}
        self.preview_dialog = None
        self.preview_cache = None
        self.busy = False
        self.connected = False
        self.closing = False
        self.signing_out = False
        self.paper_warning = ''
        self.setWindowTitle(self.config.app_name)
        self.setWindowIcon(QIcon(str(self.config.resource(self.config.icon))))
        self.resize(1040, 680)
        self.setMinimumSize(760, 560)
        self.pages = QStackedWidget()
        self.setCentralWidget(self.pages)
        self.build_pages()
        self.timer = QTimer(self); self.timer.timeout.connect(self.drain); self.timer.start(100)
        if auto_resume:
            QTimer.singleShot(0, self.restore_session)

    def t(self, key):
        return translate(self.language, key)

    def label(self, text, name=None, wrap=False):
        label = QLabel(text)
        if name: label.setObjectName(name)
        label.setWordWrap(wrap)
        label.setTextFormat(Qt.TextFormat.PlainText)
        label.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        return label

    def button(self, text, callback, primary=False):
        button = QPushButton(text)
        if primary: button.setObjectName("primary")
        button.setCursor(Qt.CursorShape.PointingHandCursor)
        button.clicked.connect(callback)
        return button

    def theme_button(self):
        button = QToolButton(); button.setObjectName("iconButton")
        button.setText("☀" if self.dark else "☾"); button.setToolTip(self.t("theme")); button.setAccessibleName(self.t("theme"))
        button.clicked.connect(self.toggle_theme)
        return button

    def brand(self, layout):
        icon = QLabel(); icon.setPixmap(self.windowIcon().pixmap(28, 28)); layout.addWidget(icon)
        layout.addWidget(self.label(self.config.app_name, "brand"))

    def build_pages(self):
        self.setLayoutDirection(Qt.LayoutDirection.RightToLeft if self.language in ("fa", "ps") else Qt.LayoutDirection.LeftToRight)
        QApplication.instance().setStyleSheet(stylesheet(self.dark, self.config.resource("assets/chevron.svg").as_posix()))
        self.login_page = QWidget(); self.login_page.setObjectName("page")
        login_layout = QVBoxLayout(self.login_page); login_layout.setContentsMargins(0, 0, 0, 0)
        scroll = QScrollArea(); scroll.setWidgetResizable(True); scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setStyleSheet("QScrollArea { background: transparent; border: none; }")
        content = QWidget(); content.setObjectName("page"); scroll.setWidget(content); login_layout.addWidget(scroll)
        outer = QVBoxLayout(content); outer.setContentsMargins(24, 18, 24, 24)
        controls = QHBoxLayout(); controls.addStretch()
        languages = QComboBox(); languages.setAccessibleName(self.t("language"))
        for name, code in (("English", "en"), ("دری", "fa"), ("پښتو", "ps")): languages.addItem(name, code)
        languages.setCurrentIndex(max(0, languages.findData(self.language)))
        languages.currentIndexChanged.connect(lambda _: self.change_language(languages.currentData()))
        controls.addWidget(languages); controls.addWidget(self.theme_button()); outer.addLayout(controls)
        outer.addStretch()
        center = QHBoxLayout(); center.addStretch()
        card = QFrame(); card.setObjectName("card"); card.setFixedWidth(410)
        form = QVBoxLayout(card); form.setContentsMargins(30, 27, 30, 27); form.setSpacing(10)
        brand = QHBoxLayout(); self.brand(brand); brand.addStretch(); form.addLayout(brand); form.addSpacing(12)
        form.addWidget(self.label(self.t("welcome"), "heading"))
        form.addWidget(self.label(self.t("description"), "muted", True)); form.addSpacing(10)
        self.server_code = QLineEdit(self.config.server_code or self.settings.get("tenant", ""), card)
        self.server_code.setObjectName("serverCode"); self.server_code.setMaxLength(50)
        self.server_code.setLayoutDirection(Qt.LayoutDirection.LeftToRight)
        self.server_code.setAccessibleName(self.t("server_code"))
        if self.config.server_code:
            form.addWidget(self.label(f"{self.t('workspace')}: {self.config.gallery_name or self.config.server_code}", "badge"))
            self.server_code.hide()
        else:
            form.addWidget(self.label(self.t("server_code"))); form.addWidget(self.server_code)
            form.addWidget(self.label(self.t("server_hint"), "muted", True))
        form.addWidget(self.label(self.t("username")))
        self.username = QLineEdit(self.settings.get("username", "")); self.username.setObjectName("username")
        self.username.setAccessibleName(self.t("username")); self.username.setMaxLength(128); form.addWidget(self.username)
        form.addWidget(self.label(self.t("password")))
        self.password = QLineEdit(); self.password.setObjectName("password"); self.password.setMaxLength(128)
        self.password.setEchoMode(QLineEdit.EchoMode.Password); self.password.setAccessibleName(self.t("password"))
        self.show_password = QAction(self.t("show_password"), self.password)
        self.show_password.setCheckable(True); self.show_password.setIcon(QIcon(str(self.config.resource("assets/eye.svg"))))
        self.show_password.toggled.connect(self.toggle_password)
        self.password.addAction(self.show_password, QLineEdit.ActionPosition.TrailingPosition)
        form.addWidget(self.password)
        self.login_error = self.label("", "error", True); self.login_error.setMinimumHeight(18); form.addWidget(self.login_error)
        self.login_button = self.button(self.t("sign_in"), self.sign_in, True); self.login_button.setDefault(True)
        form.addWidget(self.login_button)
        self.password.returnPressed.connect(self.sign_in); self.username.returnPressed.connect(self.sign_in)
        form.addSpacing(6); form.addWidget(self.label(self.t("login_note"), "muted", True))
        center.addWidget(card); center.addStretch(); outer.addLayout(center); outer.addStretch()
        self.pages.addWidget(self.login_page)
        self.build_workspace()
        self.pages.setCurrentWidget(self.workspace if self.user else self.login_page)

    def build_workspace(self):
        self.workspace = QWidget(); self.workspace.setObjectName("page")
        layout = QVBoxLayout(self.workspace); layout.setContentsMargins(20, 14, 20, 14); layout.setSpacing(14)
        header = QHBoxLayout(); self.brand(header)
        self.workspace_badge = self.label("", "badge"); header.addWidget(self.workspace_badge); header.addStretch()
        self.account = self.label("", "muted"); header.addWidget(self.account)
        self.paper_button = self.button('Paper: ' + (' / '.join(self.settings.get('loadedPaper', {}).values()) or 'Not confirmed'), self.paper_dialog)
        header.addWidget(self.paper_button)
        header.addWidget(self.theme_button())
        self.printer_button = self.button(self.t("printers"), self.printer_dialog); header.addWidget(self.printer_button)
        self.logout_button = self.button(self.t("sign_out"), self.sign_out); header.addWidget(self.logout_button)
        layout.addLayout(header)
        toolbar = QHBoxLayout()
        self.start_button = self.button(self.t("start"), self.toggle_printing, True); self.start_button.setEnabled(False)
        toolbar.addWidget(self.start_button)
        self.counts = self.label("", "muted"); toolbar.addWidget(self.counts); toolbar.addStretch()
        self.filter = QComboBox()
        for key in ("all", "queued", "attention", "submitted"): self.filter.addItem(self.t(key), key)
        self.filter.currentIndexChanged.connect(self.render_jobs); toolbar.addWidget(self.filter)
        layout.addLayout(toolbar)
        card = QFrame(); card.setObjectName("tableCard"); card_layout = QVBoxLayout(card); card_layout.setContentsMargins(1, 1, 1, 1)
        self.table = QTableWidget(0, 5); self.table.setObjectName("jobs")
        self.table.setHorizontalHeaderLabels([self.t(key) for key in ("document", "pages", "paper", "status", "created")])
        self.table.verticalHeader().hide(); self.table.verticalHeader().setDefaultSectionSize(44)
        self.table.setShowGrid(False); self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        for column, width in ((1, 65), (2, 125), (3, 175), (4, 135)): self.table.setColumnWidth(column, width)
        self.table.itemSelectionChanged.connect(self.selection)
        self.empty = self.label(f"{self.t('empty')}\n\n{self.t('empty_hint')}", "muted", True)
        self.empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.queue_stack = QStackedWidget(); self.queue_stack.addWidget(self.table); self.queue_stack.addWidget(self.empty)
        card_layout.addWidget(self.queue_stack); layout.addWidget(card, 1)
        actions = QHBoxLayout()
        self.preview_button = self.button(self.t("preview"), self.preview); self.preview_button.setEnabled(False)
        self.retry_button = self.button(self.t("retry"), self.retry); self.retry_button.setEnabled(False)
        actions.addWidget(self.preview_button); actions.addWidget(self.retry_button)
        self.cancel_button = self.button(self.t('cancel_job'), self.cancel_job); self.cancel_button.setEnabled(False)
        actions.addWidget(self.cancel_button); actions.addStretch()
        self.activity_toggle = self.button(self.t("activity"), self.toggle_activity); actions.addWidget(self.activity_toggle)
        actions.addWidget(self.label(self.t("history"), "muted")); layout.addLayout(actions)
        self.detail = self.label(self.t("select"), "muted", True); layout.addWidget(self.detail)
        self.activity = QPlainTextEdit(); self.activity.setReadOnly(True); self.activity.setMaximumBlockCount(200)
        self.activity.setMaximumHeight(100); self.activity.hide(); layout.addWidget(self.activity)
        self.status = self.label(self.t("paused"), "status", True); layout.addWidget(self.status)
        self.status.setToolTip(self.t("submitted_hint"))
        self.pages.addWidget(self.workspace)
        self.render_jobs()

    def toggle_password(self, show):
        self.password.setEchoMode(QLineEdit.EchoMode.Normal if show else QLineEdit.EchoMode.Password)
        self.show_password.setText(self.t("hide_password" if show else "show_password"))

    def change_language(self, language):
        if self.busy: return
        self.settings.update(language=language, username=self.username.text(), tenant=self.config.server_code or self.server_code.text().strip().lower())
        self.language = language; save_settings(self.settings)
        old = [self.pages.widget(index) for index in range(self.pages.count())]
        for page in old: self.pages.removeWidget(page); page.deleteLater()
        self.build_pages()

    def toggle_theme(self):
        self.dark = not self.dark; self.settings["dark"] = self.dark; save_settings(self.settings)
        QApplication.instance().setStyleSheet(stylesheet(self.dark, self.config.resource("assets/chevron.svg").as_posix()))
        for button in self.findChildren(QToolButton):
            if button.objectName() == "iconButton": button.setText("☀" if self.dark else "☾")

    def error_text(self, error):
        detail = str(error)
        keys = {"invalid_tenant_code": "invalid_code", "tenant_not_found": "not_found", "tenant_not_active": "inactive",
                "printium_authority_required": "authority", "Insufficient permissions": "authority",
                "printium_update_required": "update_required"}
        if detail in keys: return self.t(keys[detail])
        if isinstance(error, ApiError) and error.status in (404, 410): return self.t('expired')
        if isinstance(error, ApiError) and error.status == 409: return self.t('job_changed')
        if isinstance(error, ValueError) or isinstance(error, ApiError) and error.status in (413, 422): return self.t('invalid_document')
        if isinstance(error, ApiError) and error.status in (401, 403):
            return self.t("credentials" if error.status == 401 else "authority")
        return self.t("network")

    def set_busy(self, busy):
        self.busy = busy
        for control in (self.username, self.password, self.server_code, self.login_button): control.setEnabled(not busy)
        self.login_button.setText(self.t("signing_in" if busy else "sign_in"))
        self.logout_button.setEnabled(not busy); self.selection()

    def sign_in(self):
        if self.busy: return
        code = self.config.server_code or self.server_code.text().strip().lower()
        if not valid_server_code(code): self.login_error.setText(self.t("invalid_code")); self.server_code.setFocus(); return
        username, password = self.username.text().strip(), self.password.text()
        if not username or not password: self.login_error.setText(self.t("required")); return
        self.login_error.clear(); self.set_busy(True)
        self.authenticate(code, username, password)

    def authenticate(self, code, username="", password="", resume=False):
        def run():
            client = None
            try:
                client = Client(self.config.api_url, code)
                if resume:
                    client.load_tokens()
                    client.initial_jobs = client.request('GET', 'printium/queue')
                    user = {'tenant': code, 'username': client.tokens.get('username') or self.settings.get('username', ''), 'level': client.tokens.get('level')}
                else:
                    user = client.login(username, password)
                self.events.put(("signed_in", (client, user, code, username)))
            except Exception as error:
                self.events.put(("auth_failed", (error, resume)))
            finally:
                if client: client.close_thread_session()
        threading.Thread(target=run, daemon=True).start()

    def restore_session(self):
        code = self.config.server_code or self.settings.get("tenant", "")
        if not valid_server_code(code): return
        self.set_busy(True); self.authenticate(code, resume=True)

    def start_worker(self, client, user, code, username):
        if self.preview_dialog: self.preview_dialog.close()
        self.preview_cache = None
        self.client, self.user = client, user
        self.settings.update(tenant=code, username=username or user["username"])
        # Runtime settings retain only user choices. Deployment addresses are owned by .env/the build.
        self.settings.pop("server", None)
        save_settings(self.settings)
        self.password.clear(); self.set_busy(False)
        self.workspace_badge.setText(self.config.gallery_name or code)
        self.account.setText(user["username"])
        self.pages.setCurrentWidget(self.workspace)
        self.worker = Worker(client, self.settings, self.events); self.worker.thread.start()

    def toggle_printing(self):
        if not self.worker or not self.connected: return
        if self.worker.paused.is_set():
            if not all(self.worker.settings.get(key) for key in ("invoicePrinter", "labelPrinter")):
                self.printer_dialog()
                if not all(self.worker.settings.get(key) for key in ("invoicePrinter", "labelPrinter")): return
            self.worker.paused.clear(); self.worker.wake.set(); self.start_button.setText(self.t("pause")); self.status.setText(self.t("ready"))
        else:
            self.worker.paused.set(); self.start_button.setText(self.t("start")); self.status.setText(self.t("paused"))

    def printer_dialog(self):
        if self.worker and (not self.worker.paused.is_set() or self.worker.dispatch_lock.locked()):
            QMessageBox.information(self, self.t("printers"), self.t("settings_busy")); return
        dialog = QDialog(self); dialog.setWindowTitle(self.t("printers")); dialog.setMinimumWidth(420)
        layout = QVBoxLayout(dialog); layout.setContentsMargins(24, 22, 24, 22); layout.setSpacing(12)
        combos = {}
        for key, title in (("invoicePrinter", "invoices"), ("labelPrinter", "labels")):
            layout.addWidget(self.label(self.t(title))); combos[key] = QComboBox(); layout.addWidget(combos[key])
        hint = self.label(self.t("printer_hint"), "muted", True); layout.addWidget(hint)

        def refresh():
            try:
                names = sorted(item[2] for item in win32print.EnumPrinters(win32print.PRINTER_ENUM_LOCAL | win32print.PRINTER_ENUM_CONNECTIONS))
                for key, combo in combos.items():
                    selected = combo.currentText() or self.settings.get(key, "")
                    combo.clear(); combo.addItem(self.t("choose"), ""); combo.addItems(names)
                    index = combo.findText(selected); combo.setCurrentIndex(max(0, index))
            except Exception:
                hint.setText(self.t("printer_required"))
        refresh_button = self.button(self.t("refresh"), refresh); layout.addWidget(refresh_button)
        buttons = QDialogButtonBox(); save = buttons.addButton(self.t("save"), QDialogButtonBox.ButtonRole.AcceptRole)
        save.setObjectName("primary"); buttons.addButton(self.t("cancel"), QDialogButtonBox.ButtonRole.RejectRole)
        buttons.rejected.connect(dialog.reject); layout.addWidget(buttons)

        def accept():
            selected = {key: combo.currentText() if combo.currentIndex() > 0 else "" for key, combo in combos.items()}
            if not all(selected.values()): hint.setText(self.t("printer_required")); return
            worker = self.worker
            if worker and not worker.dispatch_lock.acquire(blocking=False): hint.setText(self.t("settings_busy")); return
            try:
                self.settings.update(selected); save_settings(self.settings)
                if worker: worker.settings.update(selected)
            finally:
                if worker: worker.dispatch_lock.release()
            dialog.accept()
        save.clicked.connect(accept); refresh(); dialog.exec()

    def paper_dialog(self):
        worker = self.worker
        if worker and (not worker.paused.is_set() or worker.dispatch_lock.locked()):
            QMessageBox.information(self, "Paper in feed", self.t("settings_busy")); return
        dialog = QDialog(self); dialog.setWindowTitle("Paper in feed")
        layout = QVBoxLayout(dialog)
        layout.addWidget(self.label("Confirm the paper actually loaded in each printer. Confirm again after every restart.", "muted", True))
        fields = {}
        for printer in sorted({self.settings.get("invoicePrinter", ""), self.settings.get("labelPrinter", "")} - {""}):
            layout.addWidget(self.label(printer))
            field = QComboBox(); field.addItems(["Not confirmed", "A4", "A5"])
            field.setCurrentText(self.settings.get("loadedPaper", {}).get(printer, "Not confirmed"))
            fields[printer] = field; layout.addWidget(field)
        layout.addWidget(self.label("Attention feedback"))
        feedback = QComboBox(); feedback.addItems(["Silent", "Beep", "Voice"])
        feedback.setCurrentText(self.settings.get("feedback", "Beep")); layout.addWidget(feedback)
        def confirm():
            if worker and not worker.dispatch_lock.acquire(blocking=False): return
            try:
                self.settings["loadedPaper"] = {name: field.currentText() for name, field in fields.items()}
                self.settings['feedback'] = feedback.currentText()
                self.paper_warning = ''
                self.paper_button.setText('Paper: ' + (' / '.join(self.settings['loadedPaper'].values()) or 'Not confirmed'))
                self.paper_button.setToolTip(' | '.join(name + ': ' + size for name, size in self.settings['loadedPaper'].items()))
                if worker: worker.blocked_paper.clear()
                if worker: worker.settings["loadedPaper"] = dict(self.settings["loadedPaper"]); worker.wake.set()
                save_settings(self.settings)
            finally:
                if worker: worker.dispatch_lock.release()
            dialog.accept()
        layout.addWidget(self.button("Confirm loaded paper", confirm, True))
        dialog.exec()
    def selected_job(self):
        row = self.table.currentRow()
        item = self.table.item(row, 0) if row >= 0 else None
        return self.jobs.get(item.data(Qt.ItemDataRole.UserRole)) if item else None

    def render_jobs(self):
        previous = self.selected_job() if hasattr(self, "table") else None
        filtered = self.filter.currentData()
        jobs = sorted(self.jobs.values(), key=lambda job: job["createdAt"], reverse=True)
        signature = (filtered, self.language, tuple(tuple(job.get(key) for key in
                     ('id', 'title', 'pages', 'widthMm', 'heightMm', 'state', 'createdAt', 'detail')) for job in jobs))
        if getattr(self, '_table_signature', None) == signature:
            self.selection(); return
        self._table_signature = signature
        self.table.blockSignals(True); self.table.setRowCount(0)
        for job in jobs:
            if filtered == "attention" and job["state"] not in ("failed", "review"): continue
            if filtered in ("queued", "submitted") and job["state"] != filtered: continue
            row = self.table.rowCount(); self.table.insertRow(row)
            values = (job["title"], str(job["pages"]), f"{job['widthMm']:g} × {job['heightMm']:g}",
                      self.t(job['state']), datetime.fromtimestamp(job["createdAt"]).strftime("%d %b · %H:%M"))
            for column, value in enumerate(values):
                item = QTableWidgetItem(value); item.setData(Qt.ItemDataRole.UserRole, job["id"])
                if column == 3:
                    item.setForeground(QColor({"submitted": "#36a378", "failed": "#df6074", "review": "#d69a3d"}.get(job["state"], "#8195c2")))
                self.table.setItem(row, column, item)
            if previous and previous["id"] == job["id"]: self.table.selectRow(row)
        self.table.blockSignals(False)
        self.queue_stack.setCurrentWidget(self.table if self.table.rowCount() else self.empty)
        self.counts.setText(self.t("count").format(queued=sum(job["state"] == "queued" for job in jobs),
                                                   attention=sum(job["state"] in ("failed", "review") for job in jobs)))
        self.selection()

    def selection(self):
        if not hasattr(self, "preview_button"): return
        job = self.selected_job(); allowed = bool(job and self.connected and not self.busy)
        if hasattr(self, 'cancel_button'): self.cancel_button.setEnabled(bool(allowed and job['state'] in ('queued', 'failed', 'review')))
        self.preview_button.setEnabled(allowed); self.retry_button.setEnabled(bool(allowed and job["state"] in ("failed", "review")))
        self.detail.setText(f"{job['title']} · {self.t(job['state'])}\n{job['detail']}" if job else self.t("select"))

    def background_action(self, callback):
        if self.busy or not self.connected: return
        self.set_busy(True)
        def run():
            try: self.events.put(("action_done", callback()))
            except Exception as error: self.events.put(("action_failed", error))
        threading.Thread(target=run, daemon=True).start()

    def preview(self):
        job = self.selected_job()
        if not job or self.busy or not self.connected: return
        if self.preview_dialog: self.preview_dialog.close()
        dialog = PreviewDialog(self, job['title'])
        self.preview_dialog = dialog
        def closed():
            dialog.cancel.set()
            if self.preview_dialog is dialog: self.preview_dialog = None
        dialog.finished.connect(closed)
        dialog.show()
        if self.preview_cache and self.preview_cache[0] == job['id']:
            dialog.set_document(self.preview_cache[1]); return
        client, cancel, events = self.client, dialog.cancel, self.events
        def fetch():
            try:
                document = client.preview_document(job['id'], cancel)
                if document is not None and not cancel.is_set():
                    events.put(('preview_loaded', (client, cancel, job['id'], document)))
            except Exception as error:
                if not cancel.is_set(): events.put(('preview_failed', (client, cancel, error)))
            finally:
                client.close_thread_session()
        threading.Thread(target=fetch, daemon=True).start()

    def cancel_job(self):
        job = self.selected_job()
        if not job: return
        def cancel():
            self.client.request("POST", f"printium/jobs/{job['id']}/cancel", {})
            return ("cancel", job['id'])
        self.background_action(cancel)

    def retry(self):
        job = self.selected_job()
        if not job: return
        if QMessageBox.question(self, self.t("retry_title"), self.t("retry_hint"),
                                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                                QMessageBox.StandardButton.No) != QMessageBox.StandardButton.Yes: return
        def requeue():
            self.client.request("POST", f"printium/jobs/{job['id']}/retry", {})
            return ("retry", job["title"])
        self.background_action(requeue)

    def toggle_activity(self):
        self.activity.setVisible(not self.activity.isVisible())

    def log(self, text):
        if "http" in text.lower() or "ConnectionPool" in text: text = self.t("network")
        self.activity.appendPlainText(f"{datetime.now():%H:%M:%S}  {text}")

    def sign_out(self):
        if self.busy: return
        self.signing_out = True; self.logout_button.setEnabled(False); self.start_button.setEnabled(False)
        if self.worker:
            self.worker.paused.set(); self.worker.stop.set(); self.worker.wake.set(); self.status.setText(self.t("finishing"))
        else: self.finish_sign_out()

    def finish_sign_out(self):
        if self.client: self.client.logout()
        self.client = self.user = None; self.connected = False; self.signing_out = False
        self.jobs = {}
        if self.preview_dialog: self.preview_dialog.close()
        self.preview_cache = None
        self.preview_dialog = None; self.render_jobs(); self.password.clear(); self.set_busy(False)
        self.pages.setCurrentWidget(self.login_page)

    def drain(self):
        try:
            while True:
                kind, value = self.events.get_nowait()
                if kind == "signed_in":
                    if self.closing: self.set_busy(False); continue
                    self.start_worker(*value)
                elif kind == "auth_failed":
                    error, resume = value; self.set_busy(False)
                    self.login_error.setText("" if resume else self.error_text(error))
                elif kind == "connected":
                    self.connected = True; self.start_button.setEnabled(True); self.status.setText(self.t("paused")); self.selection()
                elif kind == 'paper_clear': self.paper_warning = ''
                elif kind == "paper_wait":
                    message = self.t('load_paper').format(size=value) if value != 'Custom' else self.t('custom_media')
                    self.paper_warning = message
                    self.status.setText(message)
                    self.log(message)
                    mode = self.settings.get("feedback", "Beep")
                    if mode == "Beep":
                        QApplication.beep()
                    elif mode == "Voice":
                        def speak(text=message):
                            import pythoncom
                            pythoncom.CoInitialize()
                            try:
                                import win32com.client
                                win32com.client.Dispatch("SAPI.SpVoice").Speak(text)
                            except Exception:
                                pass
                            finally:
                                pythoncom.CoUninitialize()
                        threading.Thread(target=speak, daemon=True).start()
                elif kind == 'job_update':
                    if isinstance(value, dict) and value.get('id'):
                        self.jobs[value['id']] = {**self.jobs.get(value['id'], {}), **value}
                        self.render_jobs()
                elif kind == "jobs":
                    # Retain a small local receipt list; polling transfers active work only.
                    terminal = sorted((job for job in self.jobs.values() if job['state'] in ('submitted', 'cancelled')
                                       and job['createdAt'] > time.time() - 86400), key=lambda job: job['createdAt'])[-100:]
                    updated = {job['id']: job for job in terminal}
                    for job in value:
                        previous = self.jobs.get(job['id'])
                        # A poll can finish after a newer result acknowledgement; do not rewind its receipt.
                        local = previous and previous.get('localOutcome') and previous.get('claimToken') == job.get('claimToken')
                        newer = previous and previous.get('updatedAt', 0) > job.get('updatedAt', 0)
                        updated[job['id']] = previous if local or newer else job
                    if updated != self.jobs: self.jobs = updated; self.render_jobs()
                elif kind == "status":
                    key = "paused" if value == "Paused" else "ready" if value.startswith("Connected") else "claimed" if value.startswith("Submitting") else "reconnecting"
                    self.status.setText(self.t(key) if key == 'claimed' else self.paper_warning or self.t(key))
                elif kind == "log": self.log(value)
                elif kind == "disconnected":
                    self.login_error.setText(self.t("authority" if "authority" in value or "permissions" in value else "credentials"))
                    self.log(self.t("network"))
                elif kind == "stopped":
                    self.worker = None; self.connected = False; self.start_button.setEnabled(False)
                    if self.signing_out: self.finish_sign_out()
                    elif not self.closing:
                        self.user = None; self.pages.setCurrentWidget(self.login_page); self.set_busy(False)
                elif kind == 'preview_loaded':
                    client, cancel, job_id, document = value
                    if client is self.client and not cancel.is_set() and self.preview_dialog and self.preview_dialog.cancel is cancel:
                        self.preview_cache = (job_id, document)
                        try: self.preview_dialog.set_document(document)
                        except Exception: self.preview_dialog.show_error(self.t('preview_failed'))
                elif kind == 'preview_failed':
                    client, cancel, error = value
                    if client is self.client and not cancel.is_set() and self.preview_dialog and self.preview_dialog.cancel is cancel:
                        self.preview_dialog.show_error(self.error_text(error))
                elif kind in ("action_done", "action_failed"):
                    self.set_busy(False)
                    if kind == "action_failed":
                        message = self.error_text(value)
                        self.status.setText(message)
                    elif value[0] == 'cancel':
                        if value[1] in self.jobs: self.jobs[value[1]]['state'] = 'cancelled'
                        self.render_jobs()
                    else: self.log(value[1])
        except queue.Empty:
            pass
        if self.closing and not self.worker and not self.busy: self.close()

    def closeEvent(self, event):
        self.closing = True
        if self.preview_dialog: self.preview_dialog.close()
        if self.worker or self.busy:
            if self.worker: self.worker.paused.set(); self.worker.stop.set(); self.worker.wake.set()
            self.status.setText(self.t("finishing")); event.ignore()
        else:
            self.timer.stop()
            event.accept()
