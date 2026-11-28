"""The client's colour tokens (core.css) for Qt menus."""

import re
import tempfile
from pathlib import Path

import fontra

CONTRAST_KEY = "fontra-application-settings-contrastTheme"

_COMMENT = re.compile(r"/\*.*?\*/", re.S)
_BLOCK = re.compile(r":root(\.contrast-theme)?\s*\{(.*?)\}", re.S)
_TOKEN = re.compile(r"(--[\w-]+)\s*:\s*([^;]+);")
_ALIAS = re.compile(r"^var\((--[\w-]+)\)$")

# labeled-toggle.js states: track surface, track line, knob centre.
_TOGGLES = {
    "off": ("--surface-base-basic-2", "--line-base-basic-2", 6),
    "off-hover": ("--surface-base-basic-4", "--line-base-basic-4", 6),
    "off-disabled": ("--surface-base-basic-1", "--line-base-basic-1", 6),
    "on": ("--surface-base-basic-5", "--line-base-basic-5", 16),
    "on-hover": ("--surface-color-lime-basic-3", "--line-color-lime-basic-3", 16),
    "on-disabled": ("--surface-base-basic-1", "--line-base-basic-1", 16),
}

_folder = tempfile.TemporaryDirectory(prefix="forkra-menu-")


def parse_tokens(css, contrast):
    """Every :root property with aliases resolved; the contrast block comes last since it outranks
    :root."""
    blocks = _BLOCK.findall(_COMMENT.sub("", css))
    tokens = {}
    for wanted in ("", ".contrast-theme") if contrast else ("",):
        for selector, body in blocks:
            if selector == wanted:
                tokens.update(_TOKEN.findall(body))

    def resolve(value):
        alias = _ALIAS.match(value.strip())
        return resolve(tokens.get(alias[1], "")) if alias else value.strip()

    return {name: resolve(value) for name, value in tokens.items() if resolve(value)}


def load_tokens(contrast):
    css = Path(fontra.__file__).parent / "client/css/core.css"
    return parse_tokens(css.read_text(encoding="utf-8"), contrast)


def write_toggles(tokens, theme):
    """Draws the menu toggles and returns their folder; per-theme file names, since Qt caches
    images by path."""
    folder = Path(_folder.name)
    knob = tokens["--surface-base-basic-0"]
    for state, (surface, line, x) in _TOGGLES.items():
        (folder / f"toggle-{state}-{theme}.svg").write_text(
            '<svg xmlns="http://www.w3.org/2000/svg" width="22" height="12">'
            f'<rect width="22" height="12" rx="6" fill="{tokens[line]}"/>'
            f'<rect x="1" y="1" width="20" height="11" rx="5" fill="{tokens[surface]}"/>'
            f'<circle cx="{x}" cy="6" r="4" fill="{knob}"/></svg>',
            encoding="utf-8",
        )
    return folder.as_posix()
