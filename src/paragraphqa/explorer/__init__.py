"""Optional local UI entry point. Core imports never load Streamlit."""
import importlib.util
import subprocess
import sys
from pathlib import Path


def launch(port=8501, *, kg=None, catalogue=None):
    if importlib.util.find_spec("streamlit") is None or importlib.util.find_spec("jsonschema") is None:
        raise ValueError("Explorer dependencies are missing. Run poetry install --with explorer.")
    if not 1 <= port <= 65535:
        raise ValueError("Port must be between 1 and 65535")
    args = [sys.executable, "-m", "streamlit", "run", str(Path(__file__).with_name("app.py")),
            "--server.address=127.0.0.1", f"--server.port={port}", "--server.headless=true",
            "--browser.gatherUsageStats=false", "--server.fileWatcherType=none", "--client.toolbarMode=minimal",
            "--theme.base=light", "--theme.primaryColor=#26685d", "--"]
    for flag, value in (("--kg", kg), ("--catalogue", catalogue)):
        if value is not None:
            args.extend([flag, str(value.resolve(strict=True))])
    try:
        return subprocess.call(args)
    except KeyboardInterrupt:
        return 130
