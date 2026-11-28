"""Recent-project history, stored in application settings only."""

import json

SETTINGS_KEY = "desktop/recentProjectsV1"


class RecentProjects:
    def __init__(self, settings, limit=20):
        self.settings = settings
        self.limit = limit

    def items(self) -> list[dict[str, str]]:
        try:
            items = json.loads(self.settings.value(SETTINGS_KEY, "[]"))
        except (TypeError, ValueError):
            return []
        if not isinstance(items, list):
            return []
        return [
            {"key": item["key"], "path": item["path"]}
            for item in items
            if isinstance(item, dict)
            and isinstance(item.get("key"), str)
            and isinstance(item.get("path"), str)
        ]

    def record(self, key: str, path: str) -> None:
        items = [{"key": key, "path": path}]
        items += [item for item in self.items() if item["key"] != key]
        self._store(items[: self.limit])

    def remove(self, key: str) -> None:
        self._store([item for item in self.items() if item["key"] != key])

    def clear(self) -> None:
        self._store([])

    def _store(self, items):
        self.settings.setValue(SETTINGS_KEY, json.dumps(items))
        self.settings.sync()
