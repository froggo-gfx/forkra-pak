"""Tab and project-group state, independent of Qt views."""

from dataclasses import dataclass, field

HOME = "home"


@dataclass
class TabState:
    tab_id: str
    project_key: str | None
    kind: str
    title: str


@dataclass
class GroupState:
    project_key: str
    title: str
    tab_ids: list[str] = field(default_factory=list)
    collapsed: bool = False
    last_active: str | None = None


class TabsModel:
    def __init__(self):
        self.tabs = {HOME: TabState(HOME, None, "home", "Home")}
        self.global_ids = [HOME]
        self.groups: dict[str, GroupState] = {}
        self.active_id = HOME

    def add_project(self, key, title):
        if key in self.groups:
            raise ValueError(f"project already open: {key}")
        self.groups[key] = GroupState(key, title)

    def add_tab(self, tab):
        if tab.tab_id in self.tabs:
            raise ValueError(f"duplicate tab: {tab.tab_id}")
        self._siblings_for(tab.project_key).append(tab.tab_id)
        self.tabs[tab.tab_id] = tab

    def activate(self, tab_id):
        tab = self._tab(tab_id)
        self.active_id = tab_id
        if tab.project_key is not None:
            group = self.groups[tab.project_key]
            group.collapsed = False
            group.last_active = tab_id

    def collapse(self, key, value):
        self._group(key).collapsed = value

    def move_tab(self, tab_id, index):
        if tab_id == HOME:
            raise ValueError("Home can't be moved")
        siblings = self._siblings_for(self._tab(tab_id).project_key)
        siblings.remove(tab_id)
        # Home stays first among global tabs.
        lowest = 1 if siblings is self.global_ids else 0
        siblings.insert(max(lowest, min(index, len(siblings))), tab_id)

    def move_group(self, key, index):
        group = self._group(key)
        keys = [k for k in self.groups if k != key]
        keys.insert(max(0, min(index, len(keys))), key)
        self.groups = {k: self.groups[k] if k != key else group for k in keys}

    def remove_tab(self, tab_id):
        if tab_id == HOME:
            raise ValueError("Home can't be closed")
        tab = self._tab(tab_id)
        ordered = self.ordered_ids()
        siblings = self._siblings_for(tab.project_key)
        position = siblings.index(tab_id)
        siblings.remove(tab_id)
        del self.tabs[tab_id]

        if tab.project_key is not None:
            group = self.groups[tab.project_key]
            if group.last_active == tab_id:
                group.last_active = None
            if not siblings:
                del self.groups[tab.project_key]

        if self.active_id != tab_id:
            return
        candidates = (
            siblings[position : position + 1] + siblings[position - 1 : position]
        )
        candidates = [c for c in candidates if c != HOME]
        if not candidates:
            index = ordered.index(tab_id)
            candidates = ordered[index + 1 : index + 2] + ordered[index - 1 : index]
        self.activate(candidates[0] if candidates else HOME)

    def cycle(self, delta):
        ordered = self.ordered_ids()
        index = ordered.index(self.active_id)
        self.activate(ordered[(index + delta) % len(ordered)])

    def ordered_ids(self) -> list[str]:
        ids = list(self.global_ids)
        for group in self.groups.values():
            ids += group.tab_ids
        return ids

    def _tab(self, tab_id):
        try:
            return self.tabs[tab_id]
        except KeyError:
            raise ValueError(f"unknown tab: {tab_id}") from None

    def _group(self, key):
        try:
            return self.groups[key]
        except KeyError:
            raise ValueError(f"unknown project: {key}") from None

    def _siblings_for(self, project_key):
        if project_key is None:
            return self.global_ids
        return self._group(project_key).tab_ids
