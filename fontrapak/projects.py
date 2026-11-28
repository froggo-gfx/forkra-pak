"""Project identity and view URL construction."""

import os
from pathlib import Path
from urllib.parse import quote

from fontra.core.urlfragment import dumpURLFragment

ProjectKey = str


def canonical_project(path) -> tuple[ProjectKey, Path]:
    resolved = Path(path).expanduser().resolve(strict=True)
    return os.path.normcase(str(resolved)), resolved


def same_project(first, second) -> bool:
    """True if both paths exist and are the same file or folder, including links and junctions."""
    try:
        return os.path.samefile(first, second)
    except OSError:
        return False


def project_identifier(path) -> str:
    """The `project` query value Fontra's FileSystemProjectManager expects."""
    path = Path(path)
    assert path.is_absolute()
    parts = list(path.parts)
    if not path.drive:
        assert parts[0] == "/"
        del parts[0]
    return "/".join(quote(part, safe="") for part in parts)


def project_url(origin: str, path, read_only: bool, sample_text: str) -> str:
    view = "editor" if sample_text else "fontoverview"
    readOnlyStr = "&read-only=true" if read_only else ""
    urlFragment = dumpURLFragment({"text": sample_text}) if sample_text else ""
    return (
        f"{origin}/{view}.html?project={project_identifier(path)}"
        f"{readOnlyStr}{urlFragment}"
    )


def is_internal(url, origin):
    from PyQt6.QtCore import QUrl

    if origin is None:
        return False
    return url.adjusted(
        QUrl.UrlFormattingOption.RemovePath
        | QUrl.UrlFormattingOption.RemoveQuery
        | QUrl.UrlFormattingOption.RemoveFragment
        | QUrl.UrlFormattingOption.StripTrailingSlash
    ).toString() == origin.rstrip("/")
