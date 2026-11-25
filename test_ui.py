import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QCoreApplication, QEvent
from PySide6.QtWidgets import QApplication, QLineEdit

from config import Config, load_config, valid_server_code
from ui import PrintiumWindow


class ConfigTests(unittest.TestCase):
    def test_server_code_uses_the_same_contract_as_parda_manager(self):
        for code in ("pmtest", "pm0rifa_zurmati", "pm12"):
            self.assertTrue(valid_server_code(code))
        for code in ("test", "pm", "PMTEST", "pm-other", "pm" + "a" * 49):
            self.assertFalse(valid_server_code(code))

    def test_development_env_supports_general_and_gallery_builds(self):
        with tempfile.TemporaryDirectory() as folder:
            env = Path(folder) / ".env"
            env.write_text("PRINTIUM_API_URL=https://example.test\nPRINTIUM_SERVER_CODE=pmtest\nPRINTIUM_GALLERY_NAME=Sample Gallery\n", encoding="utf-8")
            with patch.dict(os.environ, {}, clear=True):
                config = load_config(env)
            self.assertEqual(config.server_code, "pmtest")
            self.assertEqual(config.api_url, "https://example.test")
            self.assertEqual(config.gallery_name, "Sample Gallery")

    def test_frozen_client_ignores_sidecar_env_and_environment_tenant_overrides(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            values = dict(api_url="https://example.test", server_code="pmfixed", app_name="Printium",
                          gallery_name="Fixed Gallery", icon="assets/printium.svg", language="fa")
            (root / "build-config.json").write_text(json.dumps(values), encoding="utf-8")
            (root / ".env").write_text("PRINTIUM_SERVER_CODE=pmother", encoding="utf-8")
            with patch("config.ROOT", root), patch("config.sys.frozen", True, create=True), \
                 patch.dict(os.environ, {"PRINTIUM_SERVER_CODE": "pmoverride"}):
                self.assertEqual(load_config().server_code, "pmfixed")


class LoginTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.application = QApplication.instance() or QApplication([])

    def create_window(self, **values):
        window = PrintiumWindow(Config(**values), settings={}, auto_resume=False)
        window.show(); self.application.processEvents()
        def cleanup():
            window.close()
            window.deleteLater()
            QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        self.addCleanup(cleanup)
        return window

    def test_general_login_has_server_code_and_never_exposes_api_fields(self):
        window = self.create_window()
        self.assertTrue(window.server_code.isVisible())
        self.assertEqual({field.objectName() for field in window.findChildren(QLineEdit)}, {"serverCode", "username", "password"})
        self.assertFalse(window.windowIcon().isNull())

    def test_gallery_build_hides_code_and_login_cannot_override_it(self):
        window = self.create_window(server_code="pmfixed", gallery_name="Sample Gallery")
        self.assertFalse(window.server_code.isVisible())
        window.server_code.setText("pmother")
        window.username.setText("actor"); window.password.setText("example-password")
        with patch.object(window, "authenticate") as authenticate:
            window.sign_in()
        self.assertEqual(authenticate.call_args.args[0], "pmfixed")
        window.set_busy(False)

    def test_validation_prevents_requests_and_password_visibility_can_toggle(self):
        window = self.create_window()
        window.server_code.setText("bad-code")
        with patch.object(window, "authenticate") as authenticate:
            window.sign_in()
        authenticate.assert_not_called()
        self.assertTrue(window.login_error.text())
        window.show_password.setChecked(True)
        self.assertEqual(window.password.echoMode(), QLineEdit.EchoMode.Normal)
        window.show_password.setChecked(False)
        self.assertEqual(window.password.echoMode(), QLineEdit.EchoMode.Password)

    def test_successful_login_opens_workspace_without_persisting_infrastructure_or_password(self):
        window = self.create_window()
        window.settings["server"] = "https://old.example.test"
        window.password.setText("example-password")
        with patch("ui.Worker") as worker, patch("ui.save_settings") as save:
            window.start_worker(object(), {"tenant": "pmtest", "username": "actor", "level": 3}, "pmtest", "actor")
        self.assertEqual(window.pages.currentWidget(), window.workspace)
        self.assertEqual(window.password.text(), "")
        self.assertNotIn("server", save.call_args.args[0])
        self.assertNotIn("password", save.call_args.args[0])
        worker.return_value.thread.start.assert_called_once()
        window.worker = None

    def test_rtl_login_and_compact_workspace_fit_small_window(self):
        window = self.create_window(language="fa")
        self.assertEqual(window.layoutDirection().name, "RightToLeft")
        window.resize(800, 580)
        window.jobs = {"sample": dict(id="sample", title="Sample", pages=2, widthMm=148, heightMm=210,
                                     copies=1, state="queued", createdAt=1, detail="")}
        window.render_jobs()
        window.pages.setCurrentWidget(window.workspace)
        window.activity.show(); self.application.processEvents()
        for widget in (window.table, window.status, window.preview_button, window.activity):
            position = widget.mapTo(window.workspace, widget.rect().bottomRight())
            self.assertLessEqual(position.y(), window.workspace.height())
            self.assertLessEqual(position.x(), window.workspace.width())


if __name__ == "__main__":
    unittest.main()
