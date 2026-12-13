# Tactility Release Manager

A desktop tool that guides releases of Tactility (firmware and SDK) and TactilityApps through the channels develop → beta → stable, as described in ADR 0023 of the Tactility repository.

It reads the state from git, GitHub (`gh`) and the CDN, shows the steps of the current release cycle, and offers to do each step: open or merge the pull request, create a branch, approve the stable deployment. Every change asks for confirmation first and shows the exact commands. It also warns when `beta` or `stable` has commits that its parent lacks, and offers to merge them back and to clean up afterwards.

![Tactility Release Manager](screenshot.png)

## Requirements

- Python 3.12 or newer
- `git` 2.38 or newer
- `gh`, logged in with access to both repositories
- Checkouts of Tactility and TactilityApps with `origin` pointing at GitHub

## Quick start

Run `./start.sh` (Linux, macOS), `start.ps1` (PowerShell) or `start.cmd` (cmd, or double-click in Explorer). They create the venv, install the requirements when `requirements.txt` changed, and start the tool. Arguments are passed on, e.g. `./start.sh --dump`.

GNOME Files and other file managers open `start.sh` in an editor instead of running it. On Linux, run `./install-launcher.sh` once to add Release Manager to the applications of your desktop, and `./uninstall-launcher.sh` to remove it.

## Setup

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
```

## Running

```bash
.venv/bin/python -m release_manager
```

On the first start, set the paths of the two checkouts in the settings, or pass them once:

```bash
.venv/bin/python -m release_manager --tactility ../Tactility --apps ../TactilityApps
```

`--dump` prints the state and the steps without the interface. It only reads.

The config is stored in `~/.config/tactility-release-manager/config.json`. Branches for version bumps and conflicting merge-backs are made in worktrees under `~/.local/share/tactility-release-manager/worktrees/`, never in your checkouts.

## Tests

```bash
.venv/bin/python -m unittest discover tests
```

## License

[GNU General Public License v3.0](LICENSE)
