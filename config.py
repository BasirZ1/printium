import json
import os
import re
import sys
from dataclasses import dataclass
from pathlib import Path

from dotenv import dotenv_values


ROOT = Path(__file__).resolve().parent


@dataclass(frozen=True)
class Config:
    api_url: str = "https://pm.basirsoft.com"
    server_code: str = ""
    app_name: str = "Printium"
    gallery_name: str = ""
    icon: str = "assets/printium.svg"
    language: str = "en"

    @classmethod
    def from_values(cls, values):
        defaults = cls()
        settings = {name: str(values.get(f"PRINTIUM_{key}", getattr(defaults, name)) or "").strip()
                    for name, key in (("api_url", "API_URL"), ("server_code", "SERVER_CODE"),
                                      ("app_name", "APP_NAME"), ("gallery_name", "GALLERY_NAME"),
                                      ("icon", "ICON"), ("language", "LANGUAGE"))}
        settings["server_code"] = settings["server_code"].lower()
        if settings["server_code"] and not valid_server_code(settings["server_code"]):
            raise ValueError("PRINTIUM_SERVER_CODE must be a valid Parda Manager server code.")
        if settings["language"] not in ("en", "fa", "ps"):
            raise ValueError("PRINTIUM_LANGUAGE must be en, fa, or ps.")
        if not settings["app_name"] or not settings["api_url"]:
            raise ValueError("PRINTIUM_APP_NAME and PRINTIUM_API_URL cannot be empty.")
        return cls(**settings)

    def resource(self, relative):
        return ROOT / relative


def valid_server_code(value):
    return bool(re.fullmatch(r"pm[a-z0-9_]{2,48}", value))


def load_config(env_file=None):
    if getattr(sys, "frozen", False):
        # A gallery-specific executable must not become switchable through a neighbouring .env.
        return Config(**json.loads((ROOT / "build-config.json").read_text(encoding="utf-8")))
    values = dict(dotenv_values(env_file or ROOT / ".env"))
    values.update({key: value for key, value in os.environ.items() if key.startswith("PRINTIUM_")})
    return Config.from_values(values)
