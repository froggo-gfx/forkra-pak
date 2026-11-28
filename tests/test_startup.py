import json
import pathlib
import subprocess
import sys

repoRoot = pathlib.Path(__file__).resolve().parent.parent


def test_startup(tmp_path):
    if sys.platform == "darwin":
        app_path = repoRoot / "dist" / "Forkra.app" / "Contents" / "MacOS" / "Forkra"
    elif sys.platform == "win32":
        app_path = repoRoot / "dist" / "Forkra" / "Forkra.exe"
    else:
        return
    if sys.platform == "win32":
        # The windowed build has no reliable stdout: read the result file and exit code.
        result_path = tmp_path / "result.json"
        completed = subprocess.run(
            [app_path, "test-startup", "--probe-result", result_path],
            timeout=120,
            check=False,
        )
        result = json.loads(result_path.read_text(encoding="utf-8"))
        assert result["ok"], result
        assert result["frozen"] and result["stage"] == "stopped"
        assert completed.returncode == 0
        return
    result = subprocess.run(
        [app_path, "test-startup"],
        capture_output=True,
        timeout=30,
        check=False,
        encoding="utf-8",
    )
    assert "" == result.stderr
    assert "test-startup" == result.stdout.splitlines()[-1]
