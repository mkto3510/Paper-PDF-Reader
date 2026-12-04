"""Preferences shared by all windows, including migration from 0.1."""

from __future__ import annotations

from copy import deepcopy
import json
from uuid import uuid4

from PySide6.QtCore import QObject, Signal

from . import fonts
from .analysis_rules import DEFAULT_RULES
from .chrome_translation import CHROME_PROFILE_ID, CHROME_PROFILE_NAME
from .messages import localize
from .paths import write_json
from .translation import DEFAULT_PROFILE


FONT_DEFAULTS = {area.key: area.default for area in fonts.AREAS} | fonts.FAMILY_DEFAULTS

DEFAULTS = {
    "langFrom": "en",
    "langTo": "ja",
    "language": "ja",
    "appearance": "system",
    "concurrency": 2,
    "backupCount": 5,
    "autoSave": True,
    "opacity": 40,
    "dialogSize": [486, 356],
    "rules": DEFAULT_RULES,
    **FONT_DEFAULTS,
}


def bounded(value, default, low, high):
    return min(high, max(low, value)) if type(value) is int else default


def load_preferences(path):
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raw = {}
    if not isinstance(raw, dict):
        raw = {}
    settings = deepcopy(DEFAULTS)
    for key, default in DEFAULTS.items():
        if type(raw.get(key)) is type(default):
            settings[key] = raw[key]
    if settings["language"] not in ("ja", "en"):
        settings["language"] = "ja"
    if settings["appearance"] not in ("system", "light", "dark"):
        settings["appearance"] = DEFAULTS["appearance"]
    settings["concurrency"] = bounded(settings["concurrency"], 2, 1, 8)
    settings["backupCount"] = bounded(settings["backupCount"], 5, 0, 200)
    settings["opacity"] = bounded(settings["opacity"], 40, 0, 100)
    for area in fonts.AREAS:
        settings[area.key] = bounded(raw.get(area.key), area.default, fonts.MINIMUM_PERCENT, fonts.MAXIMUM_PERCENT)
    dims = settings["dialogSize"]
    if len(dims) != 2 or any(type(value) is not int or value < 200 for value in dims):
        settings["dialogSize"] = DEFAULTS["dialogSize"].copy()
    rules = settings["rules"]
    settings["rules"] = {key: rules[key] if type(rules.get(key)) is type(default) else default
                         for key, default in DEFAULT_RULES.items()}
    for key, low, high in (("edge_band", 3, 25), ("small_text", 2, 30), ("edge_cut", 0, 15)):
        settings["rules"][key] = bounded(settings["rules"][key], DEFAULT_RULES[key], low, high)

    profiles = {}
    if isinstance(raw.get("profiles"), dict):
        for key, profile in raw["profiles"].items():
            if key != CHROME_PROFILE_ID and isinstance(profile, dict):
                profiles[key] = deepcopy(DEFAULT_PROFILE)
                for name, default in DEFAULT_PROFILE.items():
                    value = profile.get(name)
                    if type(value) is type(default) or (name == "temperature" and type(value) is int):
                        profiles[key][name] = value
    if not profiles:
        profile = deepcopy(DEFAULT_PROFILE)
        for key in ("endpoint", "model", "apiKey", "systemPrompt"):
            if isinstance(raw.get(key), str):
                profile[key] = raw[key]
        profiles["default"] = profile
    profiles[CHROME_PROFILE_ID] = {"name": CHROME_PROFILE_NAME[0], "provider": "chrome",
                                  "preserveLineBreaks": raw.get("chromePreserveLineBreaks") is True}
    active = raw.get("activeProfile")
    settings["profiles"] = profiles
    settings["activeProfile"] = active if isinstance(active, str) and active in profiles else next(iter(profiles))
    return settings


class Preferences(QObject):
    changed = Signal()
    fonts_changed = Signal()
    appearance_changed = Signal()

    def __init__(self, directory):
        super().__init__()
        self.directory = directory
        self.path = directory / "settings.json"
        self.data = load_preferences(self.path)

    def save(self, data):
        profiles = data["profiles"]
        if CHROME_PROFILE_ID not in profiles:
            profiles = profiles | {CHROME_PROFILE_ID: self.data["profiles"][CHROME_PROFILE_ID]}
            data = data | {"profiles": profiles}
        # Keep the defaults implicit on disk so they can evolve for users who have not customized them.
        written = {key: value for key, value in data.items()
                   if not (key in FONT_DEFAULTS and value == FONT_DEFAULTS[key])}
        written["profiles"] = {key: profile for key, profile in profiles.items() if key != CHROME_PROFILE_ID}
        written["chromePreserveLineBreaks"] = profiles[CHROME_PROFILE_ID]["preserveLineBreaks"]
        write_json(self.path, written)
        old = self.data
        self.data = data
        self.changed.emit()
        if old.get("appearance") != data.get("appearance"):
            self.appearance_changed.emit()
        if any(old.get(key) != data.get(key) for key in FONT_DEFAULTS):
            self.fonts_changed.emit()

    def tr_text(self, japanese, english):
        return english if self.data["language"] == "en" else japanese

    def localize(self, message):
        """A fixed error message (see messages.py) in the display language."""
        return localize(self.data["language"], message)

    @staticmethod
    def profile_id():
        return uuid4().hex
