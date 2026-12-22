"""Turns the gathered state into the steps of the release cycle and the findings of the drift strip.

A pure function of State, so it is tested without git or GitHub. The process follows ADR 0023 of Tactility.
"""

from dataclasses import dataclass, field

from . import actions, versions
from .state import LONG_LIVED, TOOL_BRANCH_PREFIXES, cdn_url, docs_url

DONE = "done"
READY = "ready"
OPTIONAL = "optional"
WAITING = "waiting"
BLOCKED = "blocked"


@dataclass
class Step:
    id: str
    repo: str
    title: str
    summary: str
    help: str
    status: str = BLOCKED
    status_text: str = ""
    # (ok, text): ok is True, False or None (pending)
    checks: list = field(default_factory=list)
    pr: object = None
    actions: list = field(default_factory=list)
    links: list = field(default_factory=list)


# Markers in a commit message that make GitHub Actions skip the workflows of a push
SKIP_CI_MARKERS = ("[skip ci]", "[ci skip]", "[no ci]", "[skip actions]", "[actions skip]")


@dataclass
class Finding:
    level: str
    text: str
    actions: list = field(default_factory=list)
    links: list = field(default_factory=list)
    # Longer explanation behind a Help button, empty for none
    help: str = ""


@dataclass
class Plan:
    version: str
    next_version: str
    stage: str
    steps: list
    findings: list
    current: int


def run_check(run, sha, name):
    """A check of the latest build of a branch"""
    if run is None:
        return None, f"No build of {name} found"
    if run.head_sha != sha:
        return None, f"The build of the newest commit of {name} hasn't started yet"
    if run.status != "completed":
        return None, f"Build of {name} is running"
    if run.conclusion == "success":
        return True, f"Build of {name} passed"
    return False, f"Build of {name} ended with {run.conclusion}"


def newest_sdk_check(run, sha, branch, sdk_modified, sdk):
    """Whether the latest build of branch ran on its newest commit after sdk was published: (ok, text, stale).
    stale is True when a re-run of that build would build against sdk."""
    if run is None:
        return None, f"No build of {branch} found", False
    if run.head_sha != sha:
        return None, f"The build of the newest commit of {branch} hasn't started yet", False
    if run.status != "completed":
        return None, f"Build of {branch} is running", False
    if run.started_at is None or sdk_modified is None:
        return None, f"Can't tell whether the build of {branch} used {sdk}", False
    if run.started_at < sdk_modified:
        return False, f"The build of {branch} ran before {sdk} was published: re-run it first", True
    if run.conclusion != "success":
        return False, f"Build of {branch} against {sdk} ended with {run.conclusion}", True
    return True, f"Build of {branch} passed against {sdk}", False


def pr_step(step, repo, pr, method="merge"):
    """Shows an open pull request on a step, with its merge action when GitHub allows the merge"""
    step.pr = pr
    step.links.append(("View on GitHub", pr.url))
    checks = pr.checks
    if checks.total:
        if checks.failed:
            step.checks.append((False, f"{checks.failed} of {checks.total} checks failed"))
        elif checks.pending:
            step.checks.append((None, f"Checks running: {checks.passed} of {checks.total} done"))
        else:
            step.checks.append((True, f"All {checks.total} checks passed"))
    if pr.mergeable == "CONFLICTING":
        step.checks.append((False, "Merge conflicts: resolve them on the branch first"))
    elif pr.mergeable == "MERGEABLE":
        step.checks.append((True, "No merge conflicts"))
    can_merge = pr.merge_state in ("CLEAN", "HAS_HOOKS", "UNSTABLE") and pr.mergeable == "MERGEABLE"
    if pr.merge_state == "BLOCKED":
        step.checks.append((None, "GitHub blocks the merge for now (required checks or reviews)"))
    step.status = WAITING
    step.status_text = f"Pull request #{pr.number} is open"
    if can_merge:
        step.actions.append(actions.merge_pr(repo, pr, method))
    return step


def other_pr_step(step, pr, path):
    """A pull request the tool didn't open, which changes the version: the user merges it the way they want"""
    step.pr = pr
    step.status = WAITING
    step.status_text = f"Pull request #{pr.number} ({pr.head}) changes {path}: merge it, then refresh"
    step.links.append(("View on GitHub", pr.url))
    return step


def pr_finding(repo, pr, text):
    finding = Finding("info", f"{text}: pull request #{pr.number} is open.", links=[("View on GitHub", pr.url)])
    if pr.mergeable == "MERGEABLE" and pr.merge_state in ("CLEAN", "HAS_HOOKS", "UNSTABLE"):
        finding.actions.append(actions.merge_pr(repo, pr, "merge"))
    elif pr.checks.pending:
        finding.text += f" Checks running: {pr.checks.passed} of {pr.checks.total} done."
    elif pr.checks.failed:
        finding.level = "warning"
        finding.text += f" {pr.checks.failed} checks failed."
    elif pr.mergeable == "CONFLICTING":
        finding.level = "warning"
        finding.text += " It has merge conflicts."
    return finding


def plan(state):
    t, a = state.tactility, state.apps
    findings = []
    version = t.versions.get("beta", "")
    main_version = t.versions.get("main", "")
    if not versions.parse(version) or not versions.parse(main_version):
        findings.append(version_finding(t, main_version, version))
        add_repo_findings(state, findings)
        return Plan(version or "?", main_version or "?", "Unknown", [], findings, -1)

    tag = versions.tag(version)
    released = tag in t.tags
    bumped = versions.is_newer(main_version, version)
    # Until main is bumped, the next version is a choice between the next minor and the next major version
    candidates = (versions.next_minor(version), versions.next_major(version))
    next_version = main_version if bumped else f"{candidates[0]} or {candidates[1]}"
    folder = versions.catalog_folder(version)
    apps_main, apps_beta = a.versions.get("main", ""), a.versions.get("beta", "")
    stable_catalog = state.cdn.get(f"apps/stable/{folder}/apps.json", False)

    steps = []

    # Tactility main into beta: every promotion makes a new beta, until main moves to the next version
    step = Step("t-promote", "Tactility", "Promote main into beta",
                f"Publishes a new {version} beta with everything merged into main.",
                "Merging main into beta makes CI publish the next beta (v{v}-beta.N) and its SDK. Repeat this as often as you want "
                "while main is still on {v}. Once main moves to the next version, beta only takes fixes until {v} is released.".format(v=version))
    pr = t.open_pr("main", "beta")
    if released:
        step.status, step.status_text = DONE, f"{version} is released"
    elif bumped:
        step.status, step.status_text = DONE, f"main is on {main_version}, beta only takes fixes now"
        if pr:
            findings.append(Finding("error", f"Tactility #{pr.number} merges main ({main_version}) into beta before {version} is released. Don't merge it until {tag} exists.",
                                    links=[("View on GitHub", pr.url)]))
    elif pr:
        pr_step(step, t, pr)
    elif t.ahead.get(("main", "beta"), 0):
        count = t.ahead[("main", "beta")]
        step.status, step.status_text = OPTIONAL, f"main has {count} commits that beta doesn't have"
        step.actions.append(actions.open_pr(t, "main", "beta", f"Promote main to beta ({version})", f"Promotion of main into beta for {version} (ADR 0023). Merge with a merge commit."))
    else:
        step.status, step.status_text = DONE, "beta has everything of main"
    steps.append(step)

    # TactilityApps main into beta
    step = Step("a-promote", "TactilityApps", f"Promote apps main into beta (SDK {version})",
                f"Builds the apps against the {version} beta SDK and publishes apps/beta/{folder}.",
                "TactilityApps beta builds against the newest beta SDK of sdk.version and publishes the beta catalog. Devices with a "
                f"{version} beta firmware, or with a -snapshot of a pull request into beta, read apps/beta/{folder}. Apps main must target {version} first.")
    pr = a.open_pr("main", "beta")
    if versions.is_newer(apps_main, version):
        if pr:
            findings.append(Finding("error", f"TactilityApps #{pr.number} merges main (SDK {apps_main}) into beta while Tactility beta is on {version}. "
                                             f"Don't merge it until Tactility beta is on {apps_main}.", links=[("View on GitHub", pr.url)]))
        if apps_beta == version:
            step.status, step.status_text = DONE, f"Apps main is on SDK {apps_main}, apps beta only takes fixes now"
        else:
            step.status, step.status_text = BLOCKED, f"Apps main targets SDK {apps_main}, not {version}"
    elif pr:
        pr_step(step, a, pr)
    elif apps_beta != version:
        if apps_main != version:
            step.status, step.status_text = BLOCKED, f"Apps main targets SDK {apps_main or '?'}, not {version}"
        elif not state.cdn.get(f"sdk/{version}-beta.json", False):
            step.status, step.status_text = BLOCKED, f"No beta SDK of {version} is published yet: promote Tactility main into beta first"
        else:
            step.status, step.status_text = READY, f"Apps beta targets SDK {apps_beta or '?'}"
            step.actions.append(actions.open_pr(a, "main", "beta", f"Promote main to beta (SDK {version})", f"Promotion of main into beta for SDK {version} (ADR 0023). Merge with a merge commit."))
    elif a.ahead.get(("main", "beta"), 0) and apps_main == version:
        count = a.ahead[("main", "beta")]
        step.status, step.status_text = OPTIONAL, f"Apps main has {count} commits that beta doesn't have"
        step.actions.append(actions.open_pr(a, "main", "beta", f"Promote main to beta (SDK {version})", f"Promotion of main into beta for SDK {version} (ADR 0023). Merge with a merge commit."))
    else:
        step.status, step.status_text = DONE, f"Apps beta targets SDK {version}"
    steps.append(step)

    # Tactility main to the next version
    bump_branches = [f"bump/version-{candidate}" for candidate in candidates]
    step = Step("t-bump", "Tactility", f"Move main to {next_version}",
                f"Sets version.txt on main to the next minor ({candidates[0]}) or major version ({candidates[1]}).",
                f"Do this before the first change on main that breaks apps or modules once {version} has a beta, and at the latest before {version} "
                f"is released: apps and modules of {version} would crash on firmware with the same version and another ABI. "
                f"CI also fails every build whose version.txt is already tagged. Once beta is released as {tag}, builds of main "
                f"(and of every pull request) fail until main has another version. From then on, beta only takes fixes "
                f"for {version}, which are merged down into main. Pick the next minor version, or the next major version "
                "for a release with breaking changes (or to start 1.0.0).")
    pr = next((t.open_pr_from(branch) for branch in bump_branches if t.open_pr_from(branch)), None)
    other = t.open_pr_changing("main", "version.txt")
    if bumped:
        step.status, step.status_text = DONE, f"main is on {main_version}"
    elif pr:
        pr_step(step, t, pr, method="squash")
    elif other:
        other_pr_step(step, other, "version.txt")
    elif main_version == version:
        step.status, step.status_text = READY, f"main is still on {version}"
        for candidate, branch in zip(candidates, bump_branches):
            action = actions.bump_pr(t, branch, "version.txt", candidate, f"Version {candidate}", skip_ci=True)
            action.button = f"Open pull request for {candidate}"
            step.actions.append(action)
    else:
        step.status, step.status_text = BLOCKED, f"main is on {main_version}, which is older than beta ({version})"
    steps.append(step)

    # TactilityApps main to the SDK of the next version
    sdk_branch = f"bump/sdk-{main_version}"
    step = Step("a-sdk", "TactilityApps", f"Apps main targets SDK {next_version}",
                f"Sets sdk.version in tactility.properties on apps main to {next_version}, so the apps can be adapted to it.",
                f"Apps main builds against the {next_version}-dev SDK, which every build of Tactility main publishes. "
                "Adapt the apps to breaking changes there. Keep version.code of each app on main at least that of beta and stable.")
    pr = a.open_pr_from(sdk_branch)
    if not bumped:
        step.status, step.status_text = BLOCKED, f"Move Tactility main to {next_version} first"
    elif apps_main == main_version and not state.cdn.get(f"sdk/{main_version}-dev/index.json", False):
        step.status, step.status_text = BLOCKED, f"Apps main targets SDK {main_version}, but the {main_version}-dev SDK isn't published"
        findings.append(Finding("error", f"TactilityApps main targets SDK {main_version}, but the {main_version}-dev SDK isn't on the CDN: every build of apps main fails. "
                                         f"A build of Tactility main publishes it.", links=[(f"sdk/{main_version}-dev", cdn_url(f"sdk/{main_version}-dev/index.json"))]))
    elif apps_main == main_version:
        step.status, step.status_text = DONE, f"Apps main targets SDK {main_version}"
    elif pr:
        pr_step(step, a, pr, method="squash")
    elif a.open_pr_changing("main", "tactility.properties"):
        other_pr_step(step, a.open_pr_changing("main", "tactility.properties"), "tactility.properties")
    elif not state.cdn.get(f"sdk/{main_version}-dev/index.json", False):
        step.status, step.status_text = WAITING, f"The {main_version}-dev SDK isn't published yet"
    else:
        step.status, step.status_text = READY, f"Apps main targets SDK {apps_main or '?'}"
        step.actions.append(actions.bump_pr(a, sdk_branch, "tactility.properties", main_version, f"SDK {main_version}"))
    steps.append(step)

    # The catalog of apps main, which -dev firmware reads
    main_folder = versions.catalog_folder(main_version)
    develop_catalog = f"apps/develop/{main_folder}"
    dev_sdk = f"the newest {main_version}-dev SDK"
    apps_run = a.runs.get("main")
    dev_ok, dev_text, dev_stale = newest_sdk_check(apps_run, a.branches.get("main"), "apps main", state.cdn_modified.get(f"sdk/{main_version}-dev/index.json"), dev_sdk)
    step = Step("a-develop", "TactilityApps", f"Publish the develop catalog of {main_version}",
                f"Builds the apps against the {main_version}-dev SDK and publishes {develop_catalog}.",
                f"Devices with {main_version}-dev firmware, or with a -snapshot of a pull request into main, read {develop_catalog}. Every push to apps main "
                "publishes it. The -dev SDK is replaced on every merge into Tactility main, so apps and modules that were built before a breaking "
                "change can fail on newer firmware. Re-run the build of apps main then.")
    step.links.append((develop_catalog, cdn_url(f"{develop_catalog}/apps.json")))
    if apps_main != main_version:
        step.status, step.status_text = BLOCKED, f"Apps main targets SDK {apps_main or '?'}, not {main_version}"
    elif not state.cdn.get(f"sdk/{main_version}-dev/index.json", False):
        step.status, step.status_text = BLOCKED, f"The {main_version}-dev SDK isn't published yet"
    else:
        rerun = actions.rerun_build(a, apps_run, "main", f"It then builds the apps against {dev_sdk}.") if dev_stale else None
        if state.cdn.get(f"{develop_catalog}/apps.json", False):
            step.status, step.status_text = DONE, f"{develop_catalog} is published"
            if rerun:
                findings.append(Finding("warning", f"TactilityApps: {dev_text}. Apps in {develop_catalog} may not work with the newest -dev firmware.",
                                        actions=[rerun], links=[("Build of apps main", apps_run.url)]))
        else:
            step.checks.append((dev_ok, dev_text))
            if apps_run:
                step.links.append(("Build of apps main", apps_run.url))
            if rerun:
                step.status, step.status_text = READY, f"Re-run the build of apps main against {dev_sdk}"
                step.actions.append(rerun)
            else:
                step.status, step.status_text = WAITING, f"The build of apps main publishes {develop_catalog}"
    steps.append(step)

    # Tactility beta into stable
    step = Step("t-stable", "Tactility", f"Release {version}: promote beta into stable",
                f"CI tags {tag}, publishes the {version} SDK and builds the stable firmware. The firmware waits for approval.",
                "Merging beta into stable releases it. The SDK is published right away, the firmware only after the approval in the "
                "stable environment, which you give once the apps are published.")
    step.checks.append((True, f"main is on {main_version}, so it keeps building after the tag") if bumped else (False, f"main is still on {main_version}: move it to {next_version} first"))
    if "beta" in t.branches:
        step.checks.append(run_check(t.runs.get("beta"), t.branches["beta"], "beta"))
    pr = t.open_pr("beta", "stable")
    if released:
        step.checks = []
        step.status, step.status_text = DONE, f"{tag} exists"
    elif not bumped:
        step.status, step.status_text = BLOCKED, f"Move main to {next_version} first"
    elif pr:
        pr_step(step, t, pr)
    elif not t.has_branch("stable"):
        step.status, step.status_text = READY, "stable doesn't exist yet: the first release creates it from beta"
        step.actions.append(actions.create_branch(t, "stable", "beta"))
    elif t.contains.get(("beta", "stable")):
        step.status, step.status_text = WAITING, f"stable has beta: CI tags {tag} when its build is done"
        run = t.runs.get("stable")
        if run:
            step.links.append(("Build of stable", run.url))
    else:
        step.status, step.status_text = READY, "beta is ready to be promoted"
        step.actions.append(actions.open_pr(t, "beta", "stable", f"Release {version}", f"Promotion of beta into stable: release {version} (ADR 0023). Merge with a merge commit."))
    steps.append(step)

    # TactilityApps beta into stable
    step = Step("a-stable", "TactilityApps", "Promote apps beta into stable",
                f"Builds the apps against the {version} SDK and publishes apps/stable/{folder}.",
                f"The stable catalog must exist before the stable firmware is approved, so devices that update find their apps. "
                f"Apps stable builds against SDK {version}, which the stable build of Tactility publishes.")
    pr = a.open_pr("beta", "stable")
    # CI skips the build of this promotion pull request: the apps don't change, and the stable SDK is built from the same
    # code as the newest beta SDK. That holds only when the last build of apps beta used the newest beta SDK.
    beta_sdk = f"sdk/{version}-beta.json"
    sdk_check = newest_sdk_check(a.runs.get("beta"), a.branches.get("beta"), "apps beta", state.cdn_modified.get(beta_sdk), f"the newest {version} beta SDK")
    rerun = None
    if sdk_check[2]:
        rerun = actions.rerun_build(a, a.runs["beta"], "beta", f"It then builds the apps against the newest {version} beta SDK, "
                                    f"which has the same code as the {version} SDK that apps stable builds against.")
    if stable_catalog and a.has_branch("stable") and a.contains.get(("beta", "stable")):
        step.status, step.status_text = DONE, f"apps/stable/{folder} is published"
    elif pr:
        step.checks.append(sdk_check[:2])
        pr_step(step, a, pr)
        if rerun:
            step.actions.insert(0, rerun)
    elif not released:
        step.status, step.status_text = BLOCKED, f"Waits for {tag}"
    elif not state.cdn.get(f"sdk/{version}/index.json", False):
        step.status, step.status_text = WAITING, f"SDK {version} isn't on the CDN yet"
    elif apps_beta != version:
        step.status, step.status_text = BLOCKED, f"Apps beta targets SDK {apps_beta or '?'}, not {version}"
    elif not a.has_branch("stable"):
        step.status, step.status_text = READY, "stable doesn't exist yet: the first release creates it from beta"
        step.actions.append(actions.create_branch(a, "stable", "beta"))
    elif a.contains.get(("beta", "stable")):
        step.status, step.status_text = WAITING, f"stable has beta: CI publishes apps/stable/{folder} when its build is done"
        run = a.runs.get("stable")
        if run:
            step.links.append(("Build of apps stable", run.url))
    elif rerun:
        step.checks.append(sdk_check[:2])
        step.status, step.status_text = READY, f"Re-run the build of apps beta against the newest {version} beta SDK first"
        step.actions.append(rerun)
    elif sdk_check[0] is None and a.runs.get("beta") and a.runs["beta"].head_sha == a.branches.get("beta") and a.runs["beta"].status != "completed":
        step.checks.append(sdk_check[:2])
        step.status, step.status_text = WAITING, "The build of apps beta is running"
    else:
        step.checks.append(sdk_check[:2])
        step.status, step.status_text = READY, "Apps beta is ready to be promoted"
        step.actions.append(actions.open_pr(a, "beta", "stable", f"Release apps for {version}", f"Promotion of beta into stable for SDK {version} (ADR 0023). Merge with a merge commit."))
    step.links.append((f"apps/stable/{folder}", cdn_url(f"apps/stable/{folder}/apps.json")))
    steps.append(step)

    # Approval of the stable firmware
    step = Step("t-approve", "Tactility", f"Approve the stable firmware {version}",
                "Publishes the firmware on the stable channel and creates the GitHub release.",
                "The stable build waits in the stable environment of GitHub. Approve it once the stable app catalog exists.")
    step.checks.append((stable_catalog, f"apps/stable/{folder} is published" if stable_catalog else f"apps/stable/{folder} isn't published yet"))
    run = state.stable_run
    if run:
        step.links.append(("Build of stable", run.url))
    if state.releases.get(tag):
        step.checks = []
        step.status, step.status_text = DONE, f"The GitHub release {tag} exists"
        step.links.append(("Release", t.url(f"/releases/tag/{tag}")))
    elif not released:
        step.status, step.status_text = BLOCKED, f"Waits for {tag}"
    elif not stable_catalog:
        step.status, step.status_text = BLOCKED, "Approve once the apps are published"
    elif state.pending_environments:
        step.status, step.status_text = READY, "The stable build waits for your approval"
        step.actions.append(actions.approve_deployment(t, run, state.pending_environments, version))
    elif run and run.status != "completed":
        step.status, step.status_text = WAITING, "The stable build is running"
    elif run and run.conclusion not in ("success", ""):
        step.status, step.status_text = BLOCKED, f"The stable build ended with {run.conclusion}"
    else:
        step.status, step.status_text = WAITING, "No waiting approval found: check the build of stable"
    steps.append(step)

    # Documentation of the release
    url = docs_url(tag)
    step = Step("docs", "TactilityDocs", f"Publish the documentation of {version}",
                f"Adds docs/{tag} to TactilityDocs, which publishes {url}.",
                f"Copy docs/main to docs/{tag} in TactilityDocs and push it to main, which builds and publishes the site. "
                "The landing page, the version menu and the search pick the new folder up, and the highest version is shown as the latest release.")
    if state.docs.get(tag):
        step.status, step.status_text = DONE, f"{url} is available"
    elif not released:
        step.status, step.status_text = BLOCKED, f"Waits for {tag}"
    else:
        step.status, step.status_text = READY, f"{url} isn't available yet"
    step.links.append((f"Documentation {tag}", url))
    steps.append(step)

    # Tactility main into beta for the next version
    step = Step("t-next", "Tactility", f"Start the {next_version} beta: promote main into beta",
                f"Publishes v{next_version}-beta.1 and its SDK. This starts the next cycle.",
                f"Once {version} is released, beta can move on. Merging main into beta publishes the first beta of {next_version}, "
                "after which apps main can be promoted to apps beta" + (f" (apps/beta/{versions.catalog_folder(next_version)})." if bumped else "."))
    pr = t.open_pr("main", "beta")
    if not released:
        step.status, step.status_text = BLOCKED, f"Release {version} first"
    elif not bumped:
        step.status, step.status_text = BLOCKED, f"Move main to {next_version} first"
    elif pr:
        pr_step(step, t, pr)
    else:
        step.status, step.status_text = READY, f"main is on {main_version}"
        step.actions.append(actions.open_pr(t, "main", "beta", f"Promote main to beta ({main_version})", f"Promotion of main into beta: first beta of {main_version} (ADR 0023). Merge with a merge commit."))
    steps.append(step)

    if released and not bumped:
        findings.append(Finding("error", f"{tag} exists but main is still on {main_version}: every build of main and of pull requests fails until main moves to {next_version}."))
    add_repo_findings(state, findings)

    current = next((index for index, step in enumerate(steps) if step.status != DONE), len(steps) - 1)
    if released:
        stage = f"{version} released" if state.releases.get(tag) else f"{version} tagged, waiting for approval"
    else:
        stage = f"{version} beta" + (f", main on {main_version}" if bumped else "")
    return Plan(version, next_version, stage, steps, findings, current)


MISSING_BRANCH_HELP = """The tool doesn't use your local branches. After git fetch origin, it reads version.txt from the remote-tracking branches origin/main and origin/beta (and origin/stable once it exists). Those are missing in your checkout, which usually has one of these causes:

1. origin is a fork. GitHub forks copy only main unless you turn off "Copy the main branch only". The tool then also opens pull requests on the fork. Point the Tactility path in the settings at a clone of the Tactility repository itself, or change origin: git remote set-url origin https://github.com/<owner>/Tactility.git

2. The clone has only one branch: it was made with --single-branch or --depth (a shallow clone fetches one branch). Then git fetch origin never creates origin/beta. Fix it with:
   git remote set-branches origin '*'
   git fetch origin
   For a shallow clone, also: git fetch --unshallow origin

3. git fetch failed, for example because of a sign-in prompt or the network. The messages above then show "git fetch failed". Run git fetch origin in the checkout to see why.

To check, run these in the Tactility checkout:
   git remote -v
   git config --get-all remote.origin.fetch
   git branch -r
git branch -r should list origin/main and origin/beta. When it does, press Refresh."""

UNREADABLE_VERSION_HELP = """The tool reads version.txt from the remote-tracking branches origin/main and origin/beta after git fetch origin, not from your local branches. The branches exist, but version.txt on one of them is missing or isn't a version like 0.8.0.

Check it with:
   git show origin/main:version.txt
   git show origin/beta:version.txt
Each should print one line with a version. If the file is wrong on GitHub, fix it there with a pull request, then press Refresh."""


def version_finding(t, main_version, beta_version):
    """The error for when version.txt of Tactility main or beta can't be read"""
    missing = [branch for branch in ("main", "beta") if branch not in t.branches]
    if missing:
        names = " and ".join(missing)
        origin = t.slug or "origin"
        return Finding("error", f"{origin} has no {names} {'branch' if len(missing) == 1 else 'branches'} after fetching, so version.txt can't be read.",
                       help=MISSING_BRANCH_HELP)
    return Finding("error", f"Can't read version.txt of Tactility main ({main_version or 'missing'}) and beta ({beta_version or 'missing'}).",
                   help=UNREADABLE_VERSION_HELP)


def is_skipped_by_ci(subject):
    return any(marker in subject for marker in SKIP_CI_MARKERS)


def add_repo_findings(state, findings):
    t = state.tactility
    for branch in LONG_LIVED:
        sha, run = t.branches.get(branch), t.runs.get(branch)
        if sha and is_skipped_by_ci(t.subjects.get(branch, "")) and (run is None or run.head_sha != sha):
            findings.append(Finding("error", f"The newest commit of Tactility {branch} ({sha[:8]}) skips CI: \"{t.subjects[branch]}\". Nothing of it is published, "
                                             f"such as its SDK, until another commit is pushed to {branch}.",
                                    links=[("Commit", t.url(f"/commit/{sha}"))]))
    for repo in state.repos():
        for error in repo.errors:
            findings.append(Finding("error", f"{repo.name}: {error}"))
        if not repo.slug:
            continue
        if not repo.allow_merge_commit:
            findings.append(Finding("error", f"{repo.name} doesn't allow merge commits, which promotions need.", links=[("Settings", repo.url("/settings"))]))
        if repo.delete_branch_on_merge:
            findings.append(Finding("warning", f"{repo.name} deletes head branches after a merge: a merge-back from stable or beta would delete that branch. Turn off \"Automatically delete head branches\".",
                                    links=[("Settings", repo.url("/settings"))]))
        if repo.labels and actions.PROMOTION_LABEL not in repo.labels:
            findings.append(Finding("warning", f"{repo.name} has no {actions.PROMOTION_LABEL} label, which promotion pull requests need.", actions=[actions.create_label(repo)]))
        for pr in repo.recent_prs:
            if pr.head_in_base is False:
                findings.append(Finding("warning", f"{repo.name} #{pr.number} ({pr.head} into {pr.base}) wasn't merged with a merge commit, so {pr.base} doesn't contain {pr.head}. "
                                                   "Later promotions and merge-backs show false differences. Merge the next one with a merge commit.", links=[("View on GitHub", pr.url)]))
        stale = stale_branches(repo)
        for branch, (remote, local, worktree) in stale.items():
            pr = repo.latest_pr_from(branch)
            findings.append(Finding("cleanup", f"{repo.name}: pull request #{pr.number} is {pr.state.lower()}, but branch {branch}"
                                               + (" and its worktree are" if worktree else " is") + " still there.",
                                    actions=[actions.cleanup(repo, branch, remote, local, worktree)]))
        for (child, parent), count in repo.drift.items():
            if count:
                findings.append(drift_finding(repo, child, parent, count, stale))


def stale_branches(repo):
    """Branches of the tool whose pull request is merged or closed: branch → (on GitHub, local, worktree)"""
    names = {name for name in list(repo.branches) + list(repo.local_branches) if name.startswith(TOOL_BRANCH_PREFIXES)}
    names |= {worktree.branch for worktree in repo.worktrees if worktree.branch.startswith(TOOL_BRANCH_PREFIXES)}
    result = {}
    for name in sorted(names):
        if repo.open_pr_from(name):
            continue
        pr = repo.latest_pr_from(name)
        if pr is None or pr.state not in ("MERGED", "CLOSED"):
            continue
        worktree = next((worktree for worktree in repo.worktrees if worktree.branch == name), None)
        result[name] = (name in repo.branches, name in repo.local_branches, worktree)
    return result


def drift_finding(repo, child, parent, count, stale):
    branch = f"merge/{child}-into-{parent}"
    text = f"{repo.name} {child} has {count} commit{'s' if count != 1 else ''} that {parent} doesn't have"
    pr = repo.open_pr(child, parent) or repo.open_pr_from(branch)
    if pr:
        return pr_finding(repo, pr, f"{text}. Merge-back")
    if branch in stale:
        return Finding("warning", f"{text}. Clean up the old {branch} first.")
    worktree = next((worktree for worktree in repo.worktrees if worktree.branch == branch), None)
    if worktree is not None:
        if worktree.unresolved:
            return Finding("warning", f"{text}. Resolve the conflicts in {worktree.path}: {', '.join(worktree.unresolved)}. Mark each file as resolved with git add, then refresh.",
                           links=[("Open folder", f"file://{worktree.path}")])
        if worktree.merge_in_progress:
            return Finding("warning", f"{text}. The conflicts in {worktree.path} are resolved.", actions=[actions.finish_merge_branch(repo, worktree, commit=True)])
        if repo.local_branches.get(branch) != repo.branches.get(branch):
            return Finding("warning", f"{text}. {branch} isn't pushed yet.", actions=[actions.finish_merge_branch(repo, worktree, commit=False)])
    if branch in repo.branches:
        return Finding("warning", f"{text}. {branch} is ready.",
                       actions=[actions.open_pr(repo, branch, parent, f"Merge {child} into {parent}", f"Merge-back of {child} into {parent} with resolved conflicts (ADR 0023). Merge with a merge commit.")])
    conflicts = repo.conflicts.get((child, parent))
    if conflicts == ():
        return Finding("warning", f"{text}. Merge it back.",
                       actions=[actions.open_pr(repo, child, parent, f"Merge {child} into {parent}", f"Merge-back of {child} into {parent} (ADR 0023). Merge with a merge commit.")])
    files = f": {', '.join(conflicts)}" if conflicts else ""
    return Finding("warning", f"{text}. Merging it back conflicts{files}.", actions=[actions.prepare_merge_branch(repo, child, parent, conflicts or ())])
