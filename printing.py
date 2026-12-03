import base64
import json
import os
import sqlite3
import time
import threading
from contextlib import closing
from io import BytesIO
from pathlib import Path

from PIL import Image
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen import canvas


DATA_DIR = Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "Printium"


def render_pdf(document, destination):
    if document.get("encoding") not in ("png-pages-v1", "png-pages-v2") or document.get("scale") != "actual":
        raise ValueError("This document encoding or scale is not supported. Update Printium.")
    width, height, margin = (float(document[key]) * 72 / 25.4 for key in ("widthMm", "heightMm", "marginMm"))
    if not (10 * 72 / 25.4 <= min(width, height) and max(width, height) <= 594 * 72 / 25.4
            and 0 <= margin < min(width, height) / 2):
        raise ValueError("Invalid document paper dimensions.")
    if not document["pages"] or len(document["pages"]) > 1000:
        raise ValueError("Invalid document page count.")
    pdf = canvas.Canvas(str(destination), pagesize=(width, height))
    for page in document["pages"]:
        raw = (page if isinstance(page, bytes) else base64.b64decode(page, validate=True))
        with Image.open(BytesIO(raw)) as image:
            if image.format != "PNG" or image.width * image.height > 40_000_000:
                raise ValueError("Invalid PNG page.")
            # The frontend already laid out the page; only place its content inside the supplied margins.
            pdf.drawImage(ImageReader(image), margin, margin, width - 2 * margin, height - 2 * margin, mask="auto")
        pdf.showPage()
    pdf.save()


def print_document(printer, document, before_dispatch=lambda: None):
    import pywintypes
    import win32con
    import win32gui
    import win32print
    import win32ui
    from PIL import ImageWin

    if not printer:
        raise ValueError("Select a Windows printer first.")
    copies = document.get("copies", 1)
    if type(copies) is not int or not 1 <= copies <= 100:
        raise ValueError("Invalid copy count.")
    width, height, margin = (float(document[key]) for key in ("widthMm", "heightMm", "marginMm"))
    handle = win32print.OpenPrinter(printer)
    dc = None
    started = False
    bitmaps = {}; bitmap_bytes = 0
    try:
        info = win32print.GetPrinter(handle, 2)
        mode = info["pDevMode"]
        paper_width, paper_length = round(min(width, height) * 10), round(max(width, height) * 10)
        sizes = win32print.DeviceCapabilities(printer, info["pPortName"], win32con.DC_PAPERSIZE)
        ids = win32print.DeviceCapabilities(printer, info["pPortName"], win32con.DC_PAPERS)
        paper_id = next((candidate for candidate, size in zip(ids, sizes)
                         if abs(size["x"] - paper_width) <= 1 and abs(size["y"] - paper_length) <= 1), None)
        # Physical drivers can reject custom dimensions for their own standard paper sizes.
        mode.Fields &= ~(win32con.DM_PAPERSIZE | win32con.DM_PAPERWIDTH | win32con.DM_PAPERLENGTH
                         | win32con.DM_FORMNAME)
        mode.PaperSize = paper_id or 0
        if paper_id is not None:
            mode.Fields |= win32con.DM_PAPERSIZE
        else:
            mode.PaperWidth = paper_width
            mode.PaperLength = paper_length
            mode.Fields |= win32con.DM_PAPERWIDTH | win32con.DM_PAPERLENGTH
        mode.Orientation = 2 if width > height else 1
        mode.Copies = 1
        mode.Duplex = 1
        mode.Color = win32con.DMCOLOR_COLOR
        # Prefer an explicit supported DPI pair; some drivers ignore the generic High preset.
        try:
            resolutions = win32print.DeviceCapabilities(printer, info["pPortName"], win32con.DC_ENUMRESOLUTIONS)
        except pywintypes.error:
            resolutions = []
        resolution = max((value for value in resolutions
                          if 0 < value["xdpi"] <= 32767 and 0 < value["ydpi"] <= 32767),
                         key=lambda value: (value["xdpi"] * value["ydpi"], min(value.values())), default=None)
        mode.Fields &= ~win32con.DM_YRESOLUTION
        mode.PrintQuality = win32con.DMRES_HIGH
        if resolution is not None:
            mode.PrintQuality = resolution["xdpi"]
            mode.YResolution = resolution["ydpi"]
            mode.Fields |= win32con.DM_YRESOLUTION
        mode.Fields |= (win32con.DM_ORIENTATION | win32con.DM_COPIES | win32con.DM_DUPLEX
                        | win32con.DM_COLOR | win32con.DM_PRINTQUALITY)
        win32print.DocumentProperties(0, handle, printer, mode, mode, win32con.DM_IN_BUFFER | win32con.DM_OUT_BUFFER)
        dc = win32ui.CreateDCFromHandle(win32gui.CreateDC("WINSPOOL", printer, mode))
        dpi_x, dpi_y = dc.GetDeviceCaps(88), dc.GetDeviceCaps(90)
        physical_width, physical_height = dc.GetDeviceCaps(110), dc.GetDeviceCaps(111)
        if abs(physical_width * 25.4 / dpi_x - width) > 1 or abs(physical_height * 25.4 / dpi_y - height) > 1:
            raise ValueError(f"{printer} did not accept {width:g} × {height:g} mm paper. Check the driver or use Print offline.")
        offset_x, offset_y = dc.GetDeviceCaps(112), dc.GetDeviceCaps(113)
        box = (round(margin * dpi_x / 25.4) - offset_x, round(margin * dpi_y / 25.4) - offset_y,
               round((width - margin) * dpi_x / 25.4) - offset_x,
               round((height - margin) * dpi_y / 25.4) - offset_y)
        # Persist the uncertainty boundary before Windows receives any document bytes.
        before_dispatch()
        dc.StartDoc(document["title"])
        started = True
        for _ in range(copies):
            for index, page in enumerate(document['pages']):
                bitmap = bitmaps.get(index)
                if bitmap is None:
                    raw = page if isinstance(page, bytes) else base64.b64decode(page, validate=True)
                    with Image.open(BytesIO(raw)) as source:
                        with source.convert('RGB') as image:
                            bitmap = ImageWin.Dib(image)
                            size = image.width * image.height * 3
                            # Repeated copies reuse small bitmaps without retaining an unbounded document.
                            if copies > 1 and bitmap_bytes + size <= 32 * 1024 * 1024:
                                bitmaps[index] = bitmap; bitmap_bytes += size
                dc.StartPage()
                bitmap.draw(dc.GetHandleOutput(), box)
                dc.EndPage()
        dc.EndDoc()
        started = False
    except Exception:
        if dc and started:
            dc.AbortDoc()
        raise
    finally:
        bitmaps.clear()
        if dc:
            dc.DeleteDC()
        win32print.ClosePrinter(handle)


class Journal:
    def __init__(self, path=None):
        self.path = path or DATA_DIR / "jobs.sqlite3"
        Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("CREATE TABLE IF NOT EXISTS attempts (scope TEXT, id TEXT, token TEXT, state TEXT, detail TEXT, PRIMARY KEY(scope, id))")
            columns = {row[1] for row in db.execute('PRAGMA table_info(attempts)')}
            if 'updated_at' not in columns: db.execute('ALTER TABLE attempts ADD COLUMN updated_at REAL NOT NULL DEFAULT 0')
            db.execute('UPDATE attempts SET updated_at=? WHERE updated_at=0', (time.time(),))
            db.execute("CREATE INDEX IF NOT EXISTS pending_attempts ON attempts(scope) WHERE state != 'acknowledged'")
            db.execute('DELETE FROM attempts WHERE updated_at < ?', (time.time() - 86400,))
        self.last_cleanup = time.monotonic()
        self.pending_cache = {}; self.cache_lock = threading.RLock()

    def get(self, scope, job_id):
        with closing(sqlite3.connect(self.path)) as db, db:
            row = db.execute("SELECT token, state, detail FROM attempts WHERE scope=? AND id=?", (scope, job_id)).fetchone()
        return dict(zip(("token", "state", "detail"), row)) if row else None

    def put(self, scope, job_id, token, state, detail=""):
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("INSERT OR REPLACE INTO attempts(scope,id,token,state,detail,updated_at) VALUES (?, ?, ?, ?, ?, ?)", (scope, job_id, token, state, detail, time.time()))
        with self.cache_lock: self.pending_cache.pop(scope, None)

    def pending(self, scope):
        with self.cache_lock:
            if time.monotonic() - self.last_cleanup > 3600:
                with closing(sqlite3.connect(self.path)) as db, db:
                    db.execute('DELETE FROM attempts WHERE updated_at < ?', (time.time() - 86400,))
                self.last_cleanup = time.monotonic(); self.pending_cache.clear()
            if scope not in self.pending_cache:
                with closing(sqlite3.connect(self.path)) as db:
                    rows = db.execute("SELECT id, token, state, detail FROM attempts WHERE scope=? AND state != 'acknowledged'", (scope,)).fetchall()
                self.pending_cache[scope] = [dict(zip(('id', 'token', 'state', 'detail'), row)) for row in rows]
            return self.pending_cache[scope]


def load_settings():
    path = DATA_DIR / "settings.json"
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (FileNotFoundError, ValueError):
        return {}


def save_settings(settings):
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    path = DATA_DIR / "settings.json"
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(settings, indent=2), encoding="utf-8")
    temporary.replace(path)
