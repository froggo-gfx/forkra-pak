"""Durable preferences synchronized across changing server ports. Only the allowlisted keys from
fontra's desktop-settings.js arrive here."""

import json

SETTINGS_KEY = "desktop/preferencesV1"


class PreferenceStore:
    def __init__(self, settings):
        self.settings = settings

    def snapshot(self) -> dict[str, str]:
        try:
            data = json.loads(self.settings.value(SETTINGS_KEY, "{}"))
        except (TypeError, ValueError):
            return {}
        if not isinstance(data, dict):
            return {}
        return {
            key: value
            for key, value in data.items()
            if isinstance(key, str) and isinstance(value, str)
        }

    def patch(self, changes: dict) -> None:
        data = self.snapshot()
        for key, value in changes.items():
            if value is None:
                data.pop(key, None)
            else:
                data[key] = str(value)
        self.settings.setValue(SETTINGS_KEY, json.dumps(data))
        self.settings.sync()
