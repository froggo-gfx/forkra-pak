import pytest

from fontrapak.tabs import HOME, TabsModel, TabState


def make_model(**groups):
    """make_model(a=2, b=1) -> project "a" with tabs a1, a2 and "b" with b1."""
    model = TabsModel()
    for key, count in groups.items():
        model.add_project(key, key.upper())
        for i in range(1, count + 1):
            model.add_tab(TabState(f"{key}{i}", key, "editor", f"{key}{i}"))
    return model


def test_collapse_keeps_active_and_cycle_reveals():
    model = make_model(a=1)
    model.activate("a1")
    model.collapse("a", True)
    assert model.active_id == "a1"
    model.activate(HOME)
    model.cycle(1)
    assert model.active_id == "a1"
    assert not model.groups["a"].collapsed
    assert model.groups["a"].last_active == "a1"


def test_ordering_global_first():
    model = make_model(a=1, b=1)
    model.add_tab(TabState("settings", None, "settings", "Settings"))
    model.collapse("a", True)
    assert model.ordered_ids() == [HOME, "settings", "a1", "b1"]


def test_cycle_wraps():
    model = make_model(a=2)
    model.activate("a2")
    model.cycle(1)
    assert model.active_id == HOME
    model.cycle(-1)
    assert model.active_id == "a2"


@pytest.mark.parametrize(
    "active,removed,expected",
    [
        ("a2", "a2", "a3"),  # next neighbour in the same group
        ("a3", "a3", "a2"),  # then the preceding one
        ("a1", "a2", "a1"),  # background removal keeps focus
        ("b1", "b1", "a3"),  # group emptied: adjacent order
        ("settings", "settings", "a1"),
    ],
)
def test_removal_fallback(active, removed, expected):
    model = make_model(a=3, b=1)
    model.add_tab(TabState("settings", None, "settings", "Settings"))
    model.activate(active)
    model.remove_tab(removed)
    assert model.active_id == expected
    assert removed not in model.ordered_ids()


def test_background_removal_does_not_expand_group():
    model = make_model(a=2)
    model.collapse("a", True)
    model.remove_tab("a2")
    assert model.active_id == HOME
    assert model.groups["a"].collapsed


def test_final_tab_closes_group():
    model = make_model(a=1)
    model.activate("a1")
    model.remove_tab("a1")
    assert model.groups == {}
    assert model.active_id == HOME
    assert model.ordered_ids() == [HOME]


def test_home_is_fixed():
    model = make_model()
    model.add_tab(TabState("settings", None, "settings", "Settings"))
    with pytest.raises(ValueError):
        model.remove_tab(HOME)
    with pytest.raises(ValueError):
        model.move_tab(HOME, 1)
    model.move_tab("settings", 0)
    assert model.ordered_ids() == [HOME, "settings"]


def test_move_tab_within_group():
    model = make_model(a=3, b=1)
    model.move_tab("a3", 0)
    assert model.groups["a"].tab_ids == ["a3", "a1", "a2"]
    assert model.groups["b"].tab_ids == ["b1"]
    with pytest.raises(TypeError):
        model.move_tab("a1", 0, "b")


def test_move_group():
    model = make_model(a=1, b=1, c=1)
    model.move_group("c", 0)
    assert list(model.groups) == ["c", "a", "b"]
    model.move_group("c", 99)
    assert model.ordered_ids() == [HOME, "a1", "b1", "c1"]


@pytest.mark.parametrize(
    "call",
    [
        lambda m: m.activate("nope"),
        lambda m: m.collapse("nope", True),
        lambda m: m.move_group("nope", 0),
        lambda m: m.remove_tab("nope"),
        lambda m: m.add_project("a", "again"),
        lambda m: m.add_tab(TabState("a1", "a", "editor", "dup")),
        lambda m: m.add_tab(TabState("x1", "nope", "editor", "orphan")),
    ],
)
def test_invalid_operations(call):
    with pytest.raises(ValueError):
        call(make_model(a=1))
