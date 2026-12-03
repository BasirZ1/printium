import base64
import queue
import threading

from i18n import translate
from collections import OrderedDict

from PySide6.QtCore import QByteArray, QBuffer, QIODevice, Qt, QTimer
from PySide6.QtGui import QImageReader, QPixmap, QPainter, QShortcut, QKeySequence
from PySide6.QtWidgets import (QApplication, QDialog, QGraphicsScene, QGraphicsView,
                               QHBoxLayout, QLabel, QToolButton, QSpinBox, QVBoxLayout)


class PreviewView(QGraphicsView):
    def wheelEvent(self, event):
        if event.modifiers() & Qt.KeyboardModifier.ControlModifier:
            self.window().zoom(1.2 if event.angleDelta().y() > 0 else 1 / 1.2)
            event.accept()
        else:
            super().wheelEvent(event)


class PreviewDialog(QDialog):
    def __init__(self, parent, title):
        super().__init__(parent)
        self.t = parent.t if parent and hasattr(parent, 't') else lambda key: translate('en', key)
        self.setWindowTitle(title)
        self.setWindowFlag(Qt.WindowType.WindowContextHelpButtonHint, False)
        self.setWindowFlag(Qt.WindowType.WindowMinMaxButtonsHint, True)
        available = (parent.screen() if parent else QApplication.primaryScreen()).availableGeometry()
        width, height = min(1000, int(available.width() * .85)), min(900, int(available.height() * .85))
        self.setMinimumSize(min(480, width), min(360, height))
        self.resize(width, height)
        self.move(available.center() - self.rect().center())
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.cancel = threading.Event()
        self.pages = []; self.index = 0; self.generation = 0; self.fit_mode = 'page'
        self.cache = OrderedDict()
        self.requests = queue.Queue(); self.results = queue.Queue()
        threading.Thread(target=self.decode_pages, daemon=True).start()
        layout = QVBoxLayout(self)
        toolbar = QHBoxLayout(); toolbar.setSpacing(6)
        self.controls = []
        for text, tip, action in [('‹', self.t('previous_page'), lambda: self.page(-1)),
                                  ('›', self.t('next_page'), lambda: self.page(1))]:
            button = QToolButton(); button.setText(text); button.setToolTip(tip); button.clicked.connect(action)
            self.controls.append(button); toolbar.addWidget(button)
        self.page_number = QSpinBox(); self.page_number.setPrefix(self.t('page_label') + ' '); self.page_number.setRange(1, 1)
        self.page_number.valueChanged.connect(lambda value: self.go_to(value - 1))
        toolbar.addWidget(self.page_number)
        self.counter = QLabel(self.t('loading_preview')); toolbar.addWidget(self.counter)
        toolbar.addStretch()
        self.zoom_number = QSpinBox(); self.zoom_number.setRange(5, 500); self.zoom_number.setSuffix('%')
        self.zoom_number.setValue(100); self.zoom_number.setKeyboardTracking(False)
        self.zoom_number.valueChanged.connect(lambda value: self.set_zoom(value / 100))
        for text, tip, action in [('−', self.t('zoom_out'), lambda: self.zoom(.8)),
                                  ('+', self.t('zoom_in'), lambda: self.zoom(1.25))]:
            button = QToolButton(); button.setText(text); button.setToolTip(tip); button.clicked.connect(action)
            self.controls.append(button); toolbar.addWidget(button)
        toolbar.addWidget(self.zoom_number)
        for text, tip, action in [(self.t('fit_page'), self.t('fit_page'), self.fit),
                                  (self.t('fit_width'), self.t('fit_width'), lambda: self.fit('width'))]:
            button = QToolButton(); button.setText(text); button.setToolTip(tip); button.clicked.connect(action)
            self.controls.append(button); toolbar.addWidget(button)
        self.actual_button = QToolButton(); self.actual_button.setText('1:1'); self.actual_button.setToolTip(self.t('actual_pixels'))
        self.actual_button.clicked.connect(lambda: self.set_zoom(1)); toolbar.addWidget(self.actual_button)
        layout.addLayout(toolbar)
        self.scene = QGraphicsScene(self)
        self.view = PreviewView(self.scene)
        self.view.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        self.view.setDragMode(QGraphicsView.DragMode.ScrollHandDrag)
        self.view.setTransformationAnchor(QGraphicsView.ViewportAnchor.AnchorUnderMouse)
        self.view.setBackgroundBrush(Qt.GlobalColor.darkGray)
        layout.addWidget(self.view, 1)
        self.status = QLabel(self.t('downloading_preview')); layout.addWidget(self.status)
        for key, action in [('Left', lambda: self.page(-1)), ('Right', lambda: self.page(1)),
                            ('Home', lambda: self.go_to(0)), ('End', lambda: self.go_to(len(self.pages) - 1)),
                            ('Ctrl++', lambda: self.zoom(1.25)), ('Ctrl+-', lambda: self.zoom(.8)),
                            ('Ctrl+0', self.fit), ('Ctrl+1', lambda: self.set_zoom(1))]:
            shortcut = QShortcut(QKeySequence(key), self); shortcut.activated.connect(action)
        self.set_controls(False)
        self.timer = QTimer(self); self.timer.timeout.connect(self.drain); self.timer.start(30)
        self.finished.connect(self.stop_loading)

    def set_controls(self, enabled):
        for button in self.controls: button.setEnabled(enabled)
        self.page_number.setEnabled(enabled); self.zoom_number.setEnabled(enabled); self.actual_button.setEnabled(enabled)

    def set_document(self, document):
        if not document.get('pages'): raise ValueError('Empty preview document')
        self.pages = document['pages']; self.index = 0
        self.page_loader = document.get('loadPage')
        self.page_cleanup = document.get('closePages')
        self.page_number.setRange(1, len(self.pages)); self.set_controls(True)
        self.show_page()

    def show_page(self):
        self.generation += 1
        self.counter.setText(f'/ {len(self.pages)}')
        self.page_number.blockSignals(True); self.page_number.setValue(self.index + 1); self.page_number.blockSignals(False)
        self.controls[0].setEnabled(self.index > 0)
        self.controls[1].setEnabled(self.index + 1 < len(self.pages))
        if self.index in self.cache:
            self.display_image(self.cache[self.index]); return
        self.status.setText(self.t('loading_page').format(page=self.index + 1))
        self.requests.put((self.generation, self.index, self.pages[self.index]))

    def decode_pages(self):
        try:
            while not self.cancel.is_set():
                request = self.requests.get()
                if request is None: return
                generation, index, encoded = request
                if generation != self.generation: continue
                try:
                    raw = self.page_loader(index, self.cancel) if getattr(self, 'page_loader', None) else encoded
                    if self.cancel.is_set(): return
                    data = QByteArray(raw if isinstance(raw, bytes) else base64.b64decode(raw, validate=True))
                    buffer = QBuffer(data); buffer.open(QIODevice.OpenModeFlag.ReadOnly)
                    reader = QImageReader(buffer, b'PNG')
                    size = reader.size()
                    # Preview pixels are bounded; original print pages remain untouched.
                    if max(size.width(), size.height()) > 3072:
                        reader.setScaledSize(size.scaled(3072, 3072, Qt.AspectRatioMode.KeepAspectRatio))
                    image = reader.read()
                    if image.isNull(): raise ValueError(self.t('preview_failed'))
                    self.results.put((generation, index, image, None))
                except Exception as error:
                    self.results.put((generation, index, None, str(error)))
        finally:
            cleanup = getattr(self, 'page_cleanup', None)
            if cleanup: cleanup()

    def drain(self):
        try:
            while True:
                generation, index, image, error = self.results.get_nowait()
                if generation != self.generation or self.cancel.is_set(): continue
                if error: self.show_error(error); continue
                self.cache[index] = image; self.cache.move_to_end(index)
                while len(self.cache) > 2: self.cache.popitem(last=False)
                self.display_image(image)
        except queue.Empty:
            pass

    def display_image(self, image):
        self.scene.clear(); self.scene.addPixmap(QPixmap.fromImage(image))
        self.scene.setSceneRect(self.scene.itemsBoundingRect())
        self.status.setText(self.t('pan_hint'))
        if self.fit_mode: self.fit(self.fit_mode)

    def go_to(self, index):
        if self.pages and 0 <= index < len(self.pages) and index != self.index:
            self.index = index; self.show_page()

    def page(self, offset):
        self.go_to(self.index + offset)

    def update_zoom(self):
        self.zoom_number.blockSignals(True)
        self.zoom_number.setValue(round(self.view.transform().m11() * 100))
        self.zoom_number.blockSignals(False)

    def set_zoom(self, scale):
        if self.scene.sceneRect().isEmpty(): return
        self.fit_mode = None
        self.view.resetTransform(); self.view.scale(max(.05, min(5, scale)), max(.05, min(5, scale)))
        self.update_zoom()

    def zoom(self, factor):
        self.set_zoom(self.view.transform().m11() * factor)

    def fit(self, mode='page'):
        # clicked(bool) must not replace the fit mode.
        self.fit_mode = 'width' if mode == 'width' else 'page'
        rect = self.scene.sceneRect()
        if rect.isEmpty(): return
        if self.fit_mode == 'width':
            self.view.resetTransform()
            scale = max(.05, (self.view.viewport().width() - 8) / rect.width())
            self.view.scale(scale, scale)
        else:
            self.view.fitInView(rect, Qt.AspectRatioMode.KeepAspectRatio)
        self.update_zoom()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self.pages and self.fit_mode: self.fit(self.fit_mode)

    def show_error(self, message):
        self.status.setText(message)
        if not self.pages: self.counter.setText(self.t('preview_failed'))

    def stop_loading(self):
        self.cancel.set(); self.requests.put(None); self.timer.stop()

    def closeEvent(self, event):
        self.stop_loading()
        super().closeEvent(event)
