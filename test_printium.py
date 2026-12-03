import base64
import queue
import tempfile
import unittest
from io import BytesIO
from pathlib import Path
from unittest.mock import Mock, patch
from uuid import uuid4

from PIL import Image

from client import Client, ApiError
from printing import Journal, render_pdf, print_document
from worker import Worker


def document():
    output = BytesIO(); Image.new("RGB", (30, 40), "white").save(output, "PNG")
    return dict(requestId=str(uuid4()), title="Test", kind="labels", pages=[base64.b64encode(output.getvalue()).decode()],
                encoding="png-pages-v1", widthMm=54, heightMm=85.6, marginMm=2, orientation="portrait", scale="actual", copies=1)


class RenderingTests(unittest.TestCase):
    def test_pdf_uses_supplied_dimensions_margins_and_page_order(self):
        values = document(); values["pages"] *= 2
        with patch("printing.canvas.Canvas") as factory:
            render_pdf(values, Path("unused.pdf"))
            pdf = factory.return_value
            width, height = factory.call_args.kwargs["pagesize"]
            self.assertAlmostEqual(width, 54 * 72 / 25.4)
            self.assertAlmostEqual(height, 85.6 * 72 / 25.4)
            self.assertEqual(pdf.showPage.call_count, 2)
            args = pdf.drawImage.call_args.args
            self.assertAlmostEqual(args[1], 2 * 72 / 25.4)
            self.assertAlmostEqual(args[3], 50 * 72 / 25.4)

    def test_rejects_unknown_encoding(self):
        values = document(); values["encoding"] = "html"
        with self.assertRaises(ValueError): render_pdf(values, "unused.pdf")

    def test_actual_pdf_is_generated(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "test.pdf"; render_pdf(document(), path)
            self.assertTrue(path.read_bytes().startswith(b"%PDF"))

    def test_wrong_driver_media_fails_before_dispatch(self):
        import win32gui, win32print, win32ui
        dc = Mock(); dc.GetDeviceCaps.side_effect = lambda cap: {88: 254, 90: 254, 110: 2100, 111: 2970}[cap]
        before = Mock()
        with patch.object(win32print, "OpenPrinter"), patch.object(win32print, "ClosePrinter"), \
             patch.object(win32print, "GetPrinter", return_value={"pDevMode": Mock(Fields=0), "pPortName": "TEST:"}), \
             patch.object(win32print, "DeviceCapabilities", return_value=[]), \
             patch.object(win32print, "DocumentProperties"), patch.object(win32gui, "CreateDC"), \
             patch.object(win32ui, "CreateDCFromHandle", return_value=dc):
            with self.assertRaisesRegex(ValueError, "did not accept"):
                print_document("Test printer", document(), before)
        before.assert_not_called(); dc.StartDoc.assert_not_called(); dc.DeleteDC.assert_called_once()

    def test_standard_paper_uses_driver_id_without_custom_overrides(self):
        import pywintypes
        import win32con, win32gui, win32print, win32ui
        for width, height, resolutions, expected in (
                (148, 210, [], None), (210, 148, [], None),
                (148, 210, pywintypes.error(1, "DeviceCapabilities", "Unavailable"), None),
                (148, 210, [{"xdpi": 300, "ydpi": 300}, {"xdpi": 1200, "ydpi": 600},
                            {"xdpi": 600, "ydpi": 600}], (1200, 600)),
                (210, 148, [{"xdpi": 600, "ydpi": 1200}, {"xdpi": 300, "ydpi": 300}], (600, 1200))):
            values = document(); values.update(widthMm=width, heightMm=height)
            mode = Mock(Fields=win32con.DM_PAPERWIDTH | win32con.DM_PAPERLENGTH | win32con.DM_FORMNAME
                        | win32con.DM_YRESOLUTION)
            dc = Mock()
            dc.GetDeviceCaps.side_effect = lambda cap: {88: 254, 90: 254, 110: width * 10,
                                                       111: height * 10, 112: 0, 113: 0}[cap]
            with patch.object(win32print, "OpenPrinter"), patch.object(win32print, "ClosePrinter"), \
                 patch.object(win32print, "GetPrinter", return_value={"pDevMode": mode, "pPortName": "TEST:"}), \
                 patch.object(win32print, "DeviceCapabilities", side_effect=[[{"x": 2100, "y": 2970}, {"x": 1480, "y": 2100}], [9, 11], resolutions]), \
                 patch.object(win32print, "DocumentProperties"), patch.object(win32gui, "CreateDC"), \
                 patch.object(win32ui, "CreateDCFromHandle", return_value=dc), patch("PIL.ImageWin.Dib"):
                print_document("Test printer", values)
            self.assertEqual(mode.PaperSize, 11)
            self.assertEqual(mode.Color, win32con.DMCOLOR_COLOR)
            self.assertEqual(mode.PrintQuality, expected[0] if expected else win32con.DMRES_HIGH)
            if expected: self.assertEqual(mode.YResolution, expected[1])
            self.assertTrue(mode.Fields & win32con.DM_COLOR)
            self.assertTrue(mode.Fields & win32con.DM_PRINTQUALITY)
            self.assertEqual(bool(mode.Fields & win32con.DM_YRESOLUTION), expected is not None)
            self.assertEqual(mode.Orientation, 2 if width > height else 1)
            self.assertTrue(mode.Fields & win32con.DM_PAPERSIZE)
            self.assertFalse(mode.Fields & (win32con.DM_PAPERWIDTH | win32con.DM_PAPERLENGTH | win32con.DM_FORMNAME))
            dc.EndDoc.assert_called_once()

    def test_native_print_places_content_at_actual_size_and_submits_all_copies(self):
        import win32gui, win32print, win32ui
        values = document(); values["copies"] = 2
        dc = Mock(); dc.GetDeviceCaps.side_effect = lambda cap: {88: 254, 90: 254, 110: 540, 111: 856, 112: 10, 113: 12}[cap]
        before = Mock()
        with patch.object(win32print, "OpenPrinter"), patch.object(win32print, "ClosePrinter"), \
             patch.object(win32print, "GetPrinter", return_value={"pDevMode": Mock(Fields=0), "pPortName": "TEST:"}), \
             patch.object(win32print, "DeviceCapabilities", return_value=[]), \
             patch.object(win32print, "DocumentProperties"), patch.object(win32gui, "CreateDC"), \
             patch.object(win32ui, "CreateDCFromHandle", return_value=dc), patch("PIL.ImageWin.Dib") as dib:
            print_document("Test printer", values, before)
        before.assert_called_once(); self.assertEqual(dc.StartPage.call_count, 2)
        self.assertEqual(dib.call_count, 1, "repeated copies should reuse a bounded bitmap")
        self.assertEqual(dib.return_value.draw.call_args.args[1], (10, 8, 510, 824))
        dc.EndDoc.assert_called_once()


class RecoveryTests(unittest.TestCase):
    def setUp(self):
        gate = patch('worker.paper_ready', return_value=True)
        gate.start(); self.addCleanup(gate.stop)
        self.temp = tempfile.TemporaryDirectory(); self.addCleanup(self.temp.cleanup)
        self.client = Mock(server="https://example.test", tenant="pmtest")
        with patch("worker.Journal", return_value=Journal(Path(self.temp.name) / "journal.sqlite3")):
            self.worker = Worker(self.client, dict(clientId=str(uuid4()), invoicePrinter="Invoice", labelPrinter="Tags"), queue.Queue())
        self.document = document(); self.job = dict(id=self.document["requestId"], title="Test", state="queued")
        self.client.request.return_value = {"document": self.document}

    def test_success_records_submission_and_acknowledges_without_reprint(self):
        with patch("worker.print_document") as output:
            self.worker.process(self.job)
            self.worker.recover()
        output.assert_called_once()
        self.assertEqual(self.worker.journal.get(self.worker.scope, self.job["id"])["state"], "acknowledged")
        self.assertEqual(self.client.request.call_args.args[2]["state"], "submitted")

    def test_lost_acknowledgement_is_retried_without_printing_again(self):
        self.client.request.side_effect = [{"document": self.document}, ConnectionError("lost reply"), {}]
        with patch("worker.print_document") as output:
            with self.assertRaises(ConnectionError): self.worker.process(self.job)
            self.worker.recover()
        output.assert_called_once()
        self.assertEqual(self.client.request.call_args.args[2]["state"], "submitted")

    def test_interrupted_dispatch_is_reviewed_without_automatic_reprint(self):
        self.worker.journal.put(self.worker.scope, self.job["id"], "token", "dispatching")
        with patch("worker.print_document") as output:
            self.worker.recover()
        output.assert_not_called(); self.assertEqual(self.client.request.call_args.args[2]["state"], "review")

    def test_failure_before_dispatch_is_failed_but_after_dispatch_needs_review(self):
        for dispatched in (False, True):
            def fail(printer, packet, before):
                if dispatched: before()
                raise OSError("driver error")
            with patch("worker.print_document", side_effect=fail): self.worker.process(self.job)
            self.assertEqual(self.client.request.call_args.args[2]["state"], "review" if dispatched else "failed")


class AuthenticationTests(unittest.TestCase):
    def test_remote_http_and_embedded_credentials_are_rejected(self):
        for url in ("http://example.test", "https://user:secret@example.test", "https://example.test?token=x"):
            with self.assertRaises(ValueError): Client(url, "pmtest")
        Client("http://127.0.0.1:8000", "pmtest")

    def test_refresh_reuses_persisted_recovery_key_after_lost_response(self):
        saved = {}
        client = Client("https://example.test", "pmtest")
        client.tokens = {"accessToken": "old", "refreshToken": "refresh"}
        with patch("client.keyring.set_password", side_effect=lambda service, user, value: saved.update(value=value)), \
             patch.object(client, "request", side_effect=ConnectionError):
            with self.assertRaises(ConnectionError): client.refresh()
        import json
        original = json.loads(saved["value"])
        self.assertTrue(original["recoveryKey"])
        recovered = Client("https://example.test", "pmtest"); recovered.tokens = original
        with patch.object(recovered, "save_tokens"), patch.object(recovered, "request", return_value={"accessToken": "new", "refreshToken": "new-refresh"}) as request:
            recovered.refresh()
        self.assertEqual(request.call_args.args[2]["idempotencyKey"], original["recoveryKey"])


if __name__ == "__main__":
    unittest.main()
