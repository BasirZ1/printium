import argparse
import json
import shutil
import subprocess
import sys
from dataclasses import asdict, replace
from pathlib import Path

from config import ROOT, load_config


def prepare_bundle(env_file):
    from PIL import Image
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QImage, QPainter
    from PySide6.QtSvg import QSvgRenderer

    config = load_config(env_file)
    # Reuse the client URL validation before embedding a broken deployment address.
    from client import Client
    Client(config.api_url, config.server_code)
    source = config.resource(config.icon)
    if not source.is_file():
        raise ValueError(f"Icon not found: {source}")
    bundle = ROOT / "build" / "branding"
    assets = bundle / "assets"; assets.mkdir(parents=True, exist_ok=True)
    icon_name = f"app-icon{source.suffix.lower()}"
    shutil.copyfile(source, assets / icon_name)
    config = replace(config, icon=f"assets/{icon_name}")
    (bundle / "build-config.json").write_text(json.dumps(asdict(config), indent=2), encoding="utf-8")
    png = bundle / "icon.png"
    if source.suffix.lower() == ".svg":
        image = QImage(256, 256, QImage.Format.Format_ARGB32)
        image.fill(Qt.GlobalColor.transparent)
        renderer = QSvgRenderer(str(source))
        if not renderer.isValid(): raise ValueError("The configured SVG icon is invalid.")
        painter = QPainter(image); renderer.render(painter); painter.end()
        if not image.save(str(png)): raise ValueError("Could not render the application icon.")
    else:
        with Image.open(source) as image:
            image.convert("RGBA").save(png)
    with Image.open(png) as image:
        image.save(bundle / "Printium.ico", sizes=[(size, size) for size in (16, 24, 32, 48, 64, 128, 256)])
    return bundle


def main():
    parser = argparse.ArgumentParser(description="Build a configured Windows Printium client.")
    parser.add_argument("--env", type=Path, default=ROOT / ".env")
    parser.add_argument("--onefile", action="store_true", help="Slower-starting single executable instead of the fast folder build")
    parser.add_argument("--prepare-only", action="store_true", help="Validate configuration and generate branding without packaging")
    args = parser.parse_args()
    if not args.env.is_file(): parser.error(f"Configuration file not found: {args.env}")
    bundle = prepare_bundle(args.env.resolve())
    if args.prepare_only:
        print(f"Prepared {bundle}"); return
    command = [sys.executable, "-m", "PyInstaller", "--noconfirm", "--windowed", "--name", "Printium",
               "--onefile" if args.onefile else "--onedir", "--noupx", "--icon", str(bundle / "Printium.ico"),
               "--specpath", str(ROOT / "build"), "--distpath", str(ROOT / "dist"),
               "--workpath", str(ROOT / "build" / "pyinstaller"),
               "--add-data", f"{bundle / 'build-config.json'};.",
               "--add-data", f"{ROOT / 'assets'};assets", "--add-data", f"{bundle / 'assets'};assets",
               "--hidden-import", "keyring.backends.Windows", "--exclude-module", "tkinter", str(ROOT / "app.py")]
    subprocess.run(command, cwd=ROOT, check=True)
    executable = ROOT / "dist" / ("Printium.exe" if args.onefile else "Printium/Printium.exe")
    # A build is only ready when the packaged Qt runtime and branded login can actually start.
    subprocess.run([str(executable), "--smoke-test"], cwd=ROOT, check=True, timeout=20)
    print(f"Ready: {executable}")


if __name__ == "__main__":
    main()
