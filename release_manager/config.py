"""The paths of the Tactility and TactilityApps checkouts, stored in the user's config folder."""

import json
import os
from dataclasses import dataclass
from pathlib import Path

APP_NAME = "tactility-release-manager"


def config_dir():
    return Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / APP_NAME


def data_dir():
    return Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local" / "share")) / APP_NAME


def worktrees_dir():
    return data_dir() / "worktrees"


@dataclass
class Config:
    tactility_path: str = ""
    apps_path: str = ""

    def problems(self):
        """Why the paths can't be used, empty when they can"""
        result = []
        for name, path, marker in (("Tactility", self.tactility_path, "version.txt"), ("TactilityApps", self.apps_path, "tactility.properties")):
            if not path:
                result.append(f"No {name} folder set")
            elif not (Path(path) / ".git").exists():
                result.append(f"{path} is not a git checkout")
            elif not (Path(path) / marker).exists():
                result.append(f"{path} has no {marker}, so it isn't {name}")
        return result


def load():
    path = config_dir() / "config.json"
    try:
        with open(path, encoding="utf-8") as file:
            data = json.load(file)
    except (OSError, ValueError):
        return Config()
    return Config(tactility_path=data.get("tactility_path", ""), apps_path=data.get("apps_path", ""))


def save(config):
    directory = config_dir()
    directory.mkdir(parents=True, exist_ok=True)
    with open(directory / "config.json", "w", encoding="utf-8") as file:
        json.dump({"tactility_path": config.tactility_path, "apps_path": config.apps_path}, file, indent=2)
