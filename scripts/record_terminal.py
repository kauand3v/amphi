"""Record real Amphi commands as SVG images for the documentation.

    python scripts/record_terminal.py             record every session
    python scripts/record_terminal.py lifecycle   record one

Each session runs in a new temporary folder with its own configuration. The images show exactly
what the commands printed; nothing is written by hand. The containment session only acts on a
``sleep`` process that it starts. Run it on Linux as a normal user: as root, Amphi rightly refuses
the configuration in the current folder.
"""

from __future__ import annotations

import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

import yaml
from rich.console import Console
from rich.text import Text

ROOT = Path(__file__).resolve().parents[1]
OUTPUT = ROOT / "assets" / "terminal-demos"
WIDTH = 100
SESSIONS = {
    "lifecycle": [
        "amphi start",
        "amphi start",
        "amphi status",
        "amphi stop",
        "amphi status | head -n 2",
    ],
    "containment": [
        "sleep 600 &",
        'amphi isolate $! --reason "looks stuck" --dry-run',
        'amphi isolate $! --reason "looks stuck"',
        "ps -o pid,stat,comm -p $!",
        "amphi isolate $! --action resume",
        "amphi isolate $! --action kill --yes",
        "amphi isolate 1",
        "cut -d, -f6 logs/audit.jsonl",
    ],
    "drift": [
        "echo 'port: 80' > service.conf",
        "amphi inventory --no-hash --file service.conf --output approved.json",
        "amphi drift approved.json",
        "echo 'port: 8080' > service.conf",
        "amphi drift approved.json",
        "echo $?",
    ],
}
_MARK = "\x1e"


def record(commands: list[str]) -> list[str]:
    """Run ``commands`` in one shell. Return what each of them printed."""
    lines = ["exec 2>&1", "trap 'kill $(jobs -p) 2>/dev/null' EXIT"]
    for command in commands:
        lines += [f"(exit $status); {command}", "status=$?", "printf '\\036'"]
    with tempfile.TemporaryDirectory(prefix="amphi-demo-") as folder:
        config = {"daemon": {"state_dir": "state"}, "logging": {"file": "logs/amphi.jsonl"}}
        path = Path(folder) / "amphi.yaml"
        path.write_text(yaml.safe_dump({"monitor": {}, "containment": {}, **config}))
        bin_folder = Path(sys.executable).parent
        env = {**os.environ, "PATH": f"{bin_folder}{os.pathsep}{os.environ['PATH']}"}
        try:
            result = subprocess.run(
                ["bash", "-c", "\n".join(lines)],  # noqa: S607 - the user's own shell
                cwd=folder,
                env=env,
                stdout=subprocess.PIPE,
                encoding="utf-8",
                timeout=60,
            )
        finally:
            subprocess.run([bin_folder / "amphi", "stop", "--config", path], capture_output=True)
    printed = result.stdout.split(_MARK)
    if len(printed) != len(commands) + 1:
        raise SystemExit(f"the session ended early:\n{result.stdout}")
    return printed[:-1]


def main(names: list[str]) -> int:
    if sys.platform == "win32" or os.geteuid() == 0:
        raise SystemExit("run this on Linux, as a normal user")
    for name in names or list(SESSIONS):
        console = Console(record=True, width=WIDTH, file=open(os.devnull, "w"))  # noqa: SIM115
        for command, printed in zip(SESSIONS[name], record(SESSIONS[name]), strict=True):
            console.print(Text(f"$ {command}", style="bold green"))
            if printed.strip():
                console.print(Text(printed.rstrip("\n")))
        OUTPUT.mkdir(parents=True, exist_ok=True)
        path = OUTPUT / f"{name}.svg"
        image = console.export_svg(title=f"amphi {name}")
        path.write_text(re.sub(r"[ \t]+\n", "\n", image), encoding="utf-8")
        print(path.relative_to(ROOT))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
