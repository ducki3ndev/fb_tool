from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass
from pathlib import Path


ROOT_DIR = Path(__file__).resolve().parents[1]
DATA_DIR = ROOT_DIR / "data"
PROFILE_FILE = DATA_DIR / "device_profiles.json"
SETTINGS_FILE = DATA_DIR / "app_settings.json"


@dataclass(slots=True)
class DeviceProfile:
    fb_uid: str = ""
    fb_name: str = ""
    proxy: str = ""
    note: str = ""


@dataclass(slots=True)
class AppSettings:
    scrcpy_path: str = ""


class ProfileStore:
    def __init__(self, path: Path = PROFILE_FILE) -> None:
        self.path = path
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._profiles = self._load()

    def _load(self) -> dict[str, DeviceProfile]:
        if not self.path.exists():
            return {}
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            return {}

        profiles: dict[str, DeviceProfile] = {}
        for serial, payload in raw.items():
            profiles[serial] = DeviceProfile(
                fb_uid=str(payload.get("fb_uid", "")),
                fb_name=str(payload.get("fb_name", "")),
                proxy=str(payload.get("proxy", "")),
                note=str(payload.get("note", "")),
            )
        return profiles

    def save(self) -> None:
        payload = {serial: asdict(profile) for serial, profile in self._profiles.items()}
        self.path.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

    def get(self, serial: str) -> DeviceProfile:
        return self._profiles.get(serial, DeviceProfile())

    def update(
        self,
        serial: str,
        fb_uid: str | None = None,
        fb_name: str | None = None,
        proxy: str | None = None,
        note: str | None = None,
    ) -> None:
        profile = self._profiles.get(serial, DeviceProfile())
        if fb_uid is not None:
            profile.fb_uid = fb_uid.strip()
        if fb_name is not None:
            profile.fb_name = fb_name.strip()
        if proxy is not None:
            profile.proxy = proxy.strip()
        if note is not None:
            profile.note = note.strip()
        self._profiles[serial] = profile
        self.save()


class SettingsStore:
    def __init__(self, path: Path = SETTINGS_FILE) -> None:
        self.path = path
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._settings = self._load()

    def _load(self) -> AppSettings:
        if not self.path.exists():
            return AppSettings()
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            return AppSettings()

        return AppSettings(scrcpy_path=str(raw.get("scrcpy_path", "")))

    def save(self) -> None:
        self.path.write_text(
            json.dumps(asdict(self._settings), ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

    def get(self) -> AppSettings:
        return self._settings

    def update_scrcpy_path(self, scrcpy_path: str) -> None:
        self._settings.scrcpy_path = scrcpy_path.strip()
        self.save()
