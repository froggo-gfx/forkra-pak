import sys
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest
from fontra.core.urlfragment import loadURLFragment

from fontrapak.projects import canonical_project, project_url, same_project

ORIGIN = "http://127.0.0.1:47823"


def test_alias_and_same_name(tmp_path):
    first = tmp_path / "one" / "Family.fontra"
    second = tmp_path / "two" / "Family.fontra"
    first.mkdir(parents=True)
    second.mkdir(parents=True)
    assert canonical_project(first)[0] == canonical_project(first / ".")[0]
    assert (
        canonical_project(first)[0] == canonical_project(first / ".." / first.name)[0]
    )
    assert canonical_project(first)[0] != canonical_project(second)[0]
    assert same_project(first, first / ".")
    assert not same_project(first, second)


def test_missing_path_is_reported(tmp_path):
    with pytest.raises(FileNotFoundError):
        canonical_project(tmp_path / "gone.fontra")
    assert not same_project(tmp_path / "gone.fontra", tmp_path / "gone.fontra")


@pytest.mark.skipif(sys.platform != "win32", reason="case-insensitive paths")
def test_windows_casing(tmp_path):
    project = tmp_path / "Family.fontra"
    project.mkdir()
    upper = Path(str(project).upper())
    assert canonical_project(project)[0] == canonical_project(upper)[0]
    assert same_project(project, upper)


@pytest.mark.parametrize(
    "name", ["Plain.fontra", "With Space.fontra", "Hash#Sign.fontra", "Шрифт ü.fontra"]
)
@pytest.mark.parametrize("read_only", [False, True])
def test_url_round_trip(tmp_path, name, read_only):
    project = tmp_path / name
    project.mkdir()
    url = urlsplit(project_url(ORIGIN, project, read_only, "AbĀ #x"))
    query = parse_qs(url.query)
    assert Path(query["project"][0]) == project
    assert ("read-only" in query) is read_only
    assert url.path == "/editor.html"
    assert loadURLFragment("#" + url.fragment) == {"text": "AbĀ #x"}
    if project.drive:
        assert query["project"][0].startswith(project.drive)


def test_overview_without_sample_text(tmp_path):
    url = urlsplit(project_url(ORIGIN, tmp_path, False, ""))
    assert (url.path, url.fragment) == ("/fontoverview.html", "")
