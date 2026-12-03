import base64
import os
import threading
import time
import unittest
from io import BytesIO
from unittest.mock import Mock, patch

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from PIL import Image
from PySide6.QtCore import QCoreApplication, QEvent, Qt
from PySide6.QtWidgets import QApplication
from config import Config
from preview import PreviewDialog
from ui import PrintiumWindow


def document():
    output = BytesIO(); Image.new('RGB', (100, 150), 'white').save(output, 'PNG')
    page = base64.b64encode(output.getvalue()).decode()
    return {'pages': [page, page]}


class PreviewTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def wait_for(self, condition):
        deadline = time.monotonic() + 3
        while not condition() and time.monotonic() < deadline:
            self.app.processEvents(); time.sleep(.01)
        self.assertTrue(condition())

    def create_dialog(self):
        dialog = PreviewDialog(None, 'Preview'); dialog.show()
        self.addCleanup(lambda: dialog.close() if not dialog.cancel.is_set() else None)
        return dialog

    def test_loading_navigation_zoom_and_bounded_screen_geometry(self):
        dialog = self.create_dialog()
        self.assertEqual(dialog.counter.text(), 'Loading preview…')
        self.assertTrue(dialog.windowFlags() & Qt.WindowType.WindowMaximizeButtonHint)
        self.app.processEvents()
        self.assertLessEqual(dialog.width(), dialog.screen().availableGeometry().width())
        self.assertLessEqual(dialog.height(), dialog.screen().availableGeometry().height())
        dialog.set_document(document())
        self.wait_for(lambda: len(dialog.scene.items()) == 1)
        self.assertEqual(dialog.page_number.value(), 1)
        self.assertFalse(dialog.controls[0].isEnabled())
        dialog.page_number.setValue(2)
        self.wait_for(lambda: 1 in dialog.cache)
        self.assertEqual(dialog.index, 1)
        self.assertFalse(dialog.controls[1].isEnabled())
        dialog.set_zoom(1); dialog.zoom(1.25)
        self.assertEqual(dialog.zoom_number.value(), 125)
        dialog.resize(dialog.width() - 20, dialog.height() - 20); self.app.processEvents()
        self.assertEqual(dialog.zoom_number.value(), 125, 'manual zoom survives resize')
        dialog.fit('width'); self.assertEqual(dialog.fit_mode, 'width')
        dialog.showMaximized(); self.app.processEvents(); self.assertTrue(dialog.isMaximized())
        dialog.showNormal(); self.app.processEvents(); self.assertFalse(dialog.isMaximized())
        dialog.reject()
        self.assertTrue(dialog.cancel.is_set(), 'Escape/reject also cancels decoding')

    def test_decode_runs_off_ui_thread_and_close_discards_its_result(self):
        dialog = self.create_dialog()
        entered, release = threading.Event(), threading.Event()
        original = base64.b64decode
        threads = []
        def decode(*args, **kwargs):
            threads.append(threading.get_ident()); entered.set(); release.wait(2)
            return original(*args, **kwargs)
        with patch('preview.base64.b64decode', side_effect=decode):
            dialog.set_document(document()); self.wait_for(entered.is_set)
            self.assertNotEqual(threads[0], threading.get_ident())
            dialog.close(); self.assertTrue(dialog.cancel.is_set()); release.set()

    def create_window(self):
        window = PrintiumWindow(Config(), settings={}, auto_resume=False)
        window.client = Mock(); window.connected = True
        self.addCleanup(window.close)
        return window

    def test_closed_request_does_not_block_reopen_or_replace_newer_preview(self):
        window = self.create_window()
        entered, release = threading.Event(), threading.Event()
        self.addCleanup(release.set)
        def fetch(job_id, cancel):
            if job_id == 'first': entered.set(); release.wait(2)
            return document()
        window.client.preview_document.side_effect = fetch
        with patch.object(window, 'selected_job', return_value={'id': 'first', 'title': 'First'}):
            window.preview(); first = window.preview_dialog
        self.wait_for(entered.is_set)
        self.assertFalse(window.busy)
        first.close(); self.assertIsNone(window.preview_dialog)
        with patch.object(window, 'selected_job', return_value={'id': 'second', 'title': 'Second'}):
            window.preview(); second = window.preview_dialog
        self.wait_for(lambda: not window.events.empty()); window.drain()
        self.assertEqual(window.preview_cache[0], 'second')
        window.events.put(('preview_loaded', (window.client, first.cancel, 'first', {'pages': ['stale']})))
        window.events.put(('preview_failed', (window.client, first.cancel, RuntimeError('stale error'))))
        release.set(); self.app.processEvents(); window.drain()
        self.assertIs(window.preview_dialog, second)
        self.assertEqual(window.preview_cache[0], 'second')
        second.close()
        with patch.object(window, 'selected_job', return_value={'id': 'second', 'title': 'Second'}):
            window.preview()
        self.assertEqual(window.client.preview_document.call_count, 2, 'cached reopen avoids another download')
        self.assertEqual(len(window.preview_dialog.pages), 2)


    def test_stale_poll_cannot_undo_a_newer_receipt_or_an_unconfirmed_local_outcome(self):
        window = self.create_window()
        base = dict(id='job', title='Invoice', state='claimed', createdAt=time.time(), updatedAt=1,
                    claimToken='token', pages=1, widthMm=148, heightMm=210, detail='')
        window.events.put(('job_update', dict(base, state='submitted', updatedAt=2)))
        window.events.put(('jobs', [base])); window.drain()
        self.assertEqual(window.jobs['job']['state'], 'submitted')
        window.events.put(('jobs', [])); window.drain()
        self.assertEqual(window.jobs['job']['state'], 'submitted')
        window.events.put(('job_update', dict(base, state='failed', localOutcome=True)))
        window.events.put(('jobs', [dict(base, updatedAt=3)])); window.drain()
        self.assertEqual(window.jobs['job']['state'], 'failed')
        window.events.put(('jobs', [dict(base, state='queued', claimToken='', updatedAt=4)])); window.drain()
        self.assertEqual(window.jobs['job']['state'], 'queued')


if __name__ == '__main__':
    unittest.main()
