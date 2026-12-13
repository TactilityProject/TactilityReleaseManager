"""Running git, gh and other commands.

query() is for commands that only read. Commands that change something are Command objects: they only run from an
Action, after the user confirmed it (see actions.py).
"""

import os
import shlex
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

ENV = {**os.environ, "GH_PROMPT_DISABLED": "1", "GIT_TERMINAL_PROMPT": "0", "GH_NO_UPDATE_NOTIFIER": "1", "LC_ALL": "C"}


@dataclass
class Result:
    code: int
    stdout: str
    stderr: str

    @property
    def ok(self):
        return self.code == 0


def query(argv, cwd=None, timeout=120):
    """Runs a command that doesn't change anything"""
    try:
        completed = subprocess.run(argv, cwd=cwd, env=ENV, capture_output=True, text=True, timeout=timeout)
    except (OSError, subprocess.TimeoutExpired) as error:
        return Result(127, "", str(error))
    return Result(completed.returncode, completed.stdout, completed.stderr)


@dataclass
class Command:
    """One step of an action. Either a program (argv) or a Python function (run) with a description (text)."""

    argv: list = field(default_factory=list)
    cwd: Path | None = None
    ok_codes: tuple = (0,)
    text: str = ""
    run: Callable[[], None] | None = None
    note: str = ""

    def display(self):
        if self.text:
            return self.text
        line = shlex.join(self.argv)
        return f"{line}    (in {self.cwd})" if self.cwd else line

    def execute(self):
        if self.run is not None:
            try:
                self.run()
            except OSError as error:
                return Result(1, "", str(error))
            return Result(0, "", "")
        result = query(self.argv, cwd=self.cwd, timeout=600)
        return Result(0 if result.code in self.ok_codes else result.code, result.stdout, result.stderr)


def write_file(path, content):
    """A command that writes a file"""

    def run():
        with open(path, "w", encoding="utf-8") as file:
            file.write(content)

    return Command(text=f"write {path}: {content.strip()}", run=run)
