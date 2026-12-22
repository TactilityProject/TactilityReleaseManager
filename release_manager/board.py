"""The pipeline board: the state of main, beta and stable of both repositories, one cell each."""

import re
from dataclasses import dataclass, field

from . import versions

OK = "ok"
INFO = "info"
WARN = "warn"
BAD = "bad"

# The app catalog that each branch of TactilityApps publishes to
CATALOGS = {"main": "develop", "beta": "beta", "stable": "stable"}

COLUMNS = (("main", "Develop · main"), ("beta", "Beta · beta"), ("stable", "Stable · stable"))


@dataclass
class Cell:
    branch: str
    exists: bool
    title: str = ""
    detail: str = ""
    # (text, kind): kind is OK, INFO, WARN or BAD
    badges: list = field(default_factory=list)
    # The status of the latest CI run as (text, kind), shown as a symbol before the title
    ci: tuple | None = None
    url: str = ""


@dataclass
class Row:
    name: str
    cells: list


def newest_beta(version, tags):
    pattern = re.compile(rf"^v{re.escape(version)}-beta\.(\d+)$")
    numbers = [int(match.group(1)) for match in map(pattern.match, tags) if match]
    return f"{version}-beta.{max(numbers)}" if numbers else ""


def run_badge(run, sha):
    if run is None:
        return None
    if run.head_sha != sha:
        return "CI not started", INFO
    if run.status != "completed":
        return ("Waiting for approval", WARN) if run.status == "waiting" else ("CI running", INFO)
    if run.conclusion == "success":
        return "CI passed", OK
    return f"CI {run.conclusion or 'failed'}", BAD


def plural(count, word):
    return f"{count} {word}{'s' if count != 1 else ''}"


def common_cell(repo, branch, title, note):
    if branch not in repo.branches:
        return Cell(branch, False, "none", "Branch doesn't exist yet")
    sha = repo.branches[branch]
    cell = Cell(branch, True, title, f"{sha[:8]} · {note}" if note else sha[:8], url=repo.url(f"/tree/{branch}"))
    cell.ci = run_badge(repo.runs.get(branch), sha)
    if branch == "main" and repo.ahead.get(("main", "beta")):
        cell.badges.append((f"{plural(repo.ahead[('main', 'beta')], 'commit')} not in beta", INFO))
    if branch == "beta":
        if repo.drift.get(("beta", "main")):
            cell.badges.append((f"{plural(repo.drift[('beta', 'main')], 'commit')} not in main", WARN))
        if repo.ahead.get(("beta", "stable")) and "stable" in repo.branches:
            cell.badges.append((f"{plural(repo.ahead[('beta', 'stable')], 'commit')} not in stable", INFO))
    if branch == "stable":
        if repo.drift.get(("stable", "beta")):
            cell.badges.append((f"{plural(repo.drift[('stable', 'beta')], 'commit')} not in beta", WARN))
        if repo.protected and not repo.protected.get("stable"):
            cell.badges.append(("Not protected", WARN))
    return cell


def tactility_row(state):
    repo = state.tactility
    cells = []
    for branch, _ in COLUMNS:
        version = repo.versions.get(branch, "")
        if branch == "main":
            title, note = f"{version}-dev", ""
        elif branch == "beta":
            beta = newest_beta(version, repo.tags)
            title = beta or f"{version}-beta"
            note = f"tag v{beta}" if beta else "no beta tag yet"
        else:
            tagged = versions.tag(version) in repo.tags
            title = version
            note = f"tag {versions.tag(version)}" if tagged else "not tagged yet"
            if tagged and state.releases.get(versions.tag(version)) is False:
                note += ", no GitHub release yet"
        cells.append(common_cell(repo, branch, title, note))
    return Row("Firmware + SDK", cells)


def apps_row(state):
    repo = state.apps
    cells = []
    for branch, _ in COLUMNS:
        version = repo.versions.get(branch, "")
        title = f"sdk {version}" if version else "sdk ?"
        if not versions.parse(version):
            cell = common_cell(repo, branch, title, "")
        else:
            folder = f"apps/{CATALOGS[branch]}/{versions.catalog_folder(version)}"
            published = state.cdn.get(f"{folder}/apps.json")
            cell = common_cell(repo, branch, title, folder)
            if cell.exists and published is not None:
                cell.badges.append(("Catalog published", OK) if published else ("Catalog missing", WARN))
        cells.append(cell)
    return Row("Apps", cells)


def rows(state):
    return [tactility_row(state), apps_row(state)]


def catalog_paths(apps):
    """The CDN files of the catalogs of apps main, beta and stable, for the gatherer"""
    paths = []
    for branch, catalog in CATALOGS.items():
        version = apps.versions.get(branch, "")
        if branch in apps.branches and versions.parse(version):
            paths.append(f"apps/{catalog}/{versions.catalog_folder(version)}/apps.json")
    return paths
