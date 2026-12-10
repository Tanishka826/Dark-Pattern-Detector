"""Runs the extension's real-Chrome checks (Node + Google Chrome). Skipped when either is unavailable."""
import os
import re
import shutil
import socket
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
CHROME = Path(os.environ.get("CHROME_PATH", "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"))

needs_node = pytest.mark.skipif(shutil.which("node") is None, reason="needs Node 22+")
needs_chrome = pytest.mark.skipif(
    shutil.which("node") is None or not CHROME.exists(),
    reason="needs Node 22+ and Google Chrome (set CHROME_PATH to override)",
)


def port_8000_busy() -> bool:
    with socket.socket() as s:
        s.settimeout(0.5)
        return s.connect_ex(("127.0.0.1", 8000)) == 0


def run(script: str, timeout: int = 180) -> str:
    proc = subprocess.run(
        ["node", str(ROOT / "extension" / "test" / script)], capture_output=True, text=True, timeout=timeout, cwd=ROOT
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "FAIL" not in proc.stdout
    m = re.search(r"(\d+)/(\d+) checks passed", proc.stdout)
    assert m and m.group(1) == m.group(2), proc.stdout
    return proc.stdout


@needs_chrome
def test_extractor_and_popup_in_real_chrome():
    out = run("extractor_check.mjs")
    assert "checks passed" in out


@needs_chrome
def test_unpacked_extension_loads_with_minimum_permissions():
    out = run("extension_load_check.mjs")
    assert "5/5 checks passed" in out


@needs_node
def test_analyze_client_and_view_model_unit_checks():
    assert "16/16 checks passed" in run("analyze_client_check.mjs", timeout=60)


@needs_chrome
@pytest.mark.skipif(not (ROOT / ".venv" / "bin" / "python").exists() and "PYTHON" not in os.environ, reason="needs the project .venv (or PYTHON=...)")
def test_end_to_end_real_backend_and_real_extension():
    if port_8000_busy():
        pytest.skip("port 8000 is in use (stop the local backend to run the end-to-end check)")
    out = run("extension_analyze_check.mjs", timeout=240)
    assert "19/19 checks passed" in out
