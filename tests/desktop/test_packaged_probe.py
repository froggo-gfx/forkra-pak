import asyncio
import json
import pathlib
import subprocess
import sys

import pytest

pytestmark = pytest.mark.desktop_package

repoRoot = pathlib.Path(__file__).resolve().parents[2]
appPath = repoRoot / "dist" / "Forkra" / "Forkra.exe"


@pytest.mark.skipif(sys.platform != "win32", reason="Windows build layout")
def test_packaged_probe(tmp_path):
    from fontra.backends.populate import createNewFontAndPopulate

    if not appPath.exists():
        pytest.skip("no packaged build in dist/")
    project = tmp_path / "Probe.fontra"
    asyncio.run(createNewFontAndPopulate(project))
    resultPath = tmp_path / "result.json"
    completed = subprocess.run(
        [appPath, "test-startup", "--probe-result", resultPath, project],
        timeout=90,
    )
    result = json.loads(resultPath.read_text(encoding="utf-8"))
    assert result["ok"], result
    assert result["frozen"]
    assert completed.returncode == 0
