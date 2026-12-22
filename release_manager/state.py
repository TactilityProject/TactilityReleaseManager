"""Reads the state of both repositories from git, GitHub and the CDN. Only read-only commands run here."""

import json
import re
import urllib.error
import urllib.request
from email.utils import parsedate_to_datetime
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from . import config as config_module
from . import versions
from .board import catalog_paths
from .shell import query

CDN_URL = "https://cdn.tactilityproject.org"
DOCS_URL = "https://docs.tactilityproject.org"
LONG_LIVED = ("main", "beta", "stable")
# Pairs of (child, parent): the child has to be merged back into the parent when it has commits the parent lacks
DRIFT_PAIRS = (("beta", "main"), ("stable", "beta"))
# Pairs of (head, base) of pull requests that must be merged with a merge commit
MERGE_COMMIT_PAIRS = (("main", "beta"), ("beta", "stable"), ("beta", "main"), ("stable", "beta"))
TOOL_BRANCH_PREFIXES = ("merge/", "bump/")
FAILED_CONCLUSIONS = {"FAILURE", "CANCELLED", "TIMED_OUT", "ACTION_REQUIRED", "STARTUP_FAILURE", "ERROR"}


class GatherError(Exception):
    pass


@dataclass
class Checks:
    passed: int = 0
    failed: int = 0
    pending: int = 0

    @property
    def total(self):
        return self.passed + self.failed + self.pending


@dataclass
class PullRequest:
    number: int
    title: str
    head: str
    base: str
    state: str
    url: str
    head_oid: str = ""
    labels: tuple = ()
    mergeable: str = ""
    merge_state: str = ""
    checks: Checks = field(default_factory=Checks)
    merged_at: str = ""
    files: tuple = ()
    # For merged pull requests: whether the head commit is in the base branch, which is only true for a merge commit
    head_in_base: bool | None = None


@dataclass
class Worktree:
    path: str
    branch: str
    merge_in_progress: bool = False
    unresolved: tuple = ()


@dataclass
class Run:
    id: int
    status: str
    conclusion: str
    head_sha: str
    url: str
    # When the latest attempt started (a re-run moves it), None when unknown
    started_at: datetime | None = None


@dataclass
class RepoState:
    key: str
    name: str
    path: str
    slug: str = ""
    # Remote branch name → commit
    branches: dict = field(default_factory=dict)
    local_branches: dict = field(default_factory=dict)
    # Branch → version.txt (Tactility) or sdk.version (TactilityApps)
    versions: dict = field(default_factory=dict)
    # Branch → subject of its newest commit
    subjects: dict = field(default_factory=dict)
    tags: set = field(default_factory=set)
    open_prs: list = field(default_factory=list)
    recent_prs: list = field(default_factory=list)
    protected: dict = field(default_factory=dict)
    delete_branch_on_merge: bool = False
    allow_merge_commit: bool = True
    labels: set = field(default_factory=set)
    worktrees: list = field(default_factory=list)
    # (child, parent) → number of commits of child that parent lacks, merges left out
    drift: dict = field(default_factory=dict)
    # (child, parent) → conflicting files of a merge of child into parent, None when unknown
    conflicts: dict = field(default_factory=dict)
    # (ancestor, descendant) → whether the branch ancestor is fully contained in descendant
    contains: dict = field(default_factory=dict)
    # (ancestor, descendant) → number of commits of ancestor that descendant lacks, merges left out
    ahead: dict = field(default_factory=dict)
    # Branch → latest run of the build workflow
    runs: dict = field(default_factory=dict)
    errors: list = field(default_factory=list)

    def has_branch(self, name):
        return name in self.branches

    def open_pr(self, head, base):
        return next((pr for pr in self.open_prs if pr.head == head and pr.base == base), None)

    def open_pr_from(self, head):
        return next((pr for pr in self.open_prs if pr.head == head), None)

    def open_pr_changing(self, base, path):
        """An open pull request into base that changes the file path"""
        return next((pr for pr in self.open_prs if pr.base == base and path in pr.files), None)

    def latest_pr_from(self, head):
        """The most recent pull request (any state) of head"""
        return next((pr for pr in self.recent_prs if pr.head == head), None)

    def url(self, suffix=""):
        return f"https://github.com/{self.slug}{suffix}"


@dataclass
class State:
    tactility: RepoState
    apps: RepoState
    # URL → whether it exists
    cdn: dict = field(default_factory=dict)
    # URL → when it was last changed (Last-Modified), for the files whose age matters
    cdn_modified: dict = field(default_factory=dict)
    # Tag → whether a GitHub release exists for it
    releases: dict = field(default_factory=dict)
    # Tag → whether the documentation site has a page for it
    docs: dict = field(default_factory=dict)
    # The latest build run of Tactility stable and the ids of the environments that wait for approval
    stable_run: Run | None = None
    pending_environments: list = field(default_factory=list)
    checked_at: datetime = field(default_factory=datetime.now)

    def repos(self):
        return (self.tactility, self.apps)


def cdn_url(path):
    return f"{CDN_URL}/{path}"


def docs_url(tag):
    return f"{DOCS_URL}/{tag}/"


def parse_slug(url):
    match = re.search(r"github\.com[:/]([^/]+/[^/]+?)(?:\.git)?/?$", url.strip())
    return match.group(1) if match else ""


def parse_checks(rollup):
    checks = Checks()
    for item in rollup or []:
        if item.get("__typename") == "StatusContext" or "state" in item and "conclusion" not in item:
            state = (item.get("state") or "").upper()
            if state == "SUCCESS":
                checks.passed += 1
            elif state in FAILED_CONCLUSIONS:
                checks.failed += 1
            else:
                checks.pending += 1
            continue
        if (item.get("status") or "").upper() != "COMPLETED":
            checks.pending += 1
        elif (item.get("conclusion") or "").upper() in FAILED_CONCLUSIONS:
            checks.failed += 1
        else:
            checks.passed += 1
    return checks


def parse_pr(data):
    return PullRequest(
        number=data["number"],
        title=data.get("title", ""),
        head=data.get("headRefName", ""),
        base=data.get("baseRefName", ""),
        state=data.get("state", ""),
        url=data.get("url", ""),
        head_oid=data.get("headRefOid", ""),
        labels=tuple(label["name"] for label in data.get("labels") or []),
        mergeable=data.get("mergeable", "") or "",
        merge_state=data.get("mergeStateStatus", "") or "",
        checks=parse_checks(data.get("statusCheckRollup")),
        merged_at=data.get("mergedAt") or "",
    )


def parse_worktrees(porcelain):
    result = []
    path, branch = None, ""
    for line in porcelain.splitlines() + [""]:
        if line.startswith("worktree "):
            path, branch = line[len("worktree "):], ""
        elif line.startswith("branch "):
            branch = line[len("branch "):].removeprefix("refs/heads/")
        elif not line and path is not None:
            result.append(Worktree(path=path, branch=branch))
            path = None
    return result


def parse_merge_tree(output):
    """The conflicting files from `git merge-tree --write-tree --name-only --no-messages` that exited with 1"""
    lines = output.splitlines()
    return tuple(line for line in lines[1:] if line.strip())


# The parts of gathering, in the order of the progress checklist
GATHER_STEPS = (
    ("tactility-fetch", "Tactility: fetch from origin"),
    ("tactility-git", "Tactility: branches, versions and tags"),
    ("tactility-github", "Tactility: pull requests and CI runs"),
    ("apps-fetch", "TactilityApps: fetch from origin"),
    ("apps-git", "TactilityApps: branches, versions and tags"),
    ("apps-github", "TactilityApps: pull requests and CI runs"),
    ("release", "Releases, CDN and documentation"),
)


class Gatherer:
    def __init__(self, config, workflows=None, progress=None):
        self.config = config
        self.workflows = workflows or {"tactility": "build.yml", "apps": "main.yml"}
        # Called from worker threads with the key of a part of GATHER_STEPS and "running" or "done"
        self.progress = progress or (lambda key, status: None)
        # Filled while gathering: a repository is complete enough for the board once its "<key>-git" part is done
        self.state = State(tactility=RepoState("tactility", "Tactility", config.tactility_path), apps=RepoState("apps", "TactilityApps", config.apps_path))

    def git(self, repo, *args):
        return query(["git", "-C", repo.path, *args])

    def gh_json(self, repo, args):
        result = query(["gh", *args])
        if not result.ok:
            repo.errors.append(f"gh {' '.join(args[:3])}: {result.stderr.strip() or result.stdout.strip()}")
            return None
        try:
            return json.loads(result.stdout or "null")
        except ValueError:
            repo.errors.append(f"gh {' '.join(args[:3])}: invalid output")
            return None

    def gather(self):
        state = self.state
        tactility, apps = state.tactility, state.apps
        # Network calls run in parallel on self.pool. Its tasks don't submit tasks of their own.
        with ThreadPoolExecutor(max_workers=24) as self.pool, ThreadPoolExecutor(max_workers=2) as repos:
            list(repos.map(lambda pair: self.gather_repo(*pair), ((tactility, "version.txt"), (apps, "tactility.properties"))))
            self.progress("release", "running")
            self.gather_release(state)
            self.progress("release", "done")
        return state

    def gather_repo(self, repo, version_file):
        remote = self.git(repo, "remote", "get-url", "origin")
        repo.slug = parse_slug(remote.stdout) if remote.ok else ""
        if not repo.slug:
            raise GatherError(f"{repo.path}: origin is not a GitHub repository")
        tags = self.pool.submit(self.git, repo, "ls-remote", "--tags", "--refs", "origin", "v*")
        github = self.start_github(repo)
        self.progress(f"{repo.key}-fetch", "running")
        fetch = self.git(repo, "fetch", "--quiet", "--prune", "origin")
        if not fetch.ok:
            repo.errors.append(f"git fetch failed: {fetch.stderr.strip()}")
        self.progress(f"{repo.key}-fetch", "done")
        self.progress(f"{repo.key}-git", "running")

        refs = self.git(repo, "for-each-ref", "--format=%(refname) %(objectname)", "refs/remotes/origin", "refs/heads")
        for line in refs.stdout.splitlines():
            ref, sha = line.split(" ", 1)
            if ref.startswith("refs/remotes/origin/") and ref != "refs/remotes/origin/HEAD":
                repo.branches[ref.removeprefix("refs/remotes/origin/")] = sha
            elif ref.startswith("refs/heads/"):
                repo.local_branches[ref.removeprefix("refs/heads/")] = sha

        repo.tags = {line.split("refs/tags/", 1)[1] for line in tags.result().stdout.splitlines() if "refs/tags/" in line}

        for branch in LONG_LIVED:
            if branch in repo.branches:
                content = self.git(repo, "show", f"origin/{branch}:{version_file}").stdout
                repo.versions[branch] = read_version(content, version_file)
                repo.subjects[branch] = self.git(repo, "log", "-1", "--format=%s", f"origin/{branch}").stdout.strip()

        for child, parent in DRIFT_PAIRS:
            if child in repo.branches and parent in repo.branches:
                count = self.git(repo, "rev-list", "--no-merges", "--count", f"origin/{parent}..origin/{child}")
                repo.drift[(child, parent)] = int(count.stdout.strip() or 0) if count.ok else 0
                if repo.drift[(child, parent)]:
                    merge = self.git(repo, "merge-tree", "--write-tree", "--name-only", "--no-messages", f"origin/{parent}", f"origin/{child}")
                    repo.conflicts[(child, parent)] = () if merge.code == 0 else parse_merge_tree(merge.stdout) if merge.code == 1 else None
        for ancestor, descendant in (("main", "beta"), ("beta", "stable")):
            if ancestor in repo.branches and descendant in repo.branches:
                repo.contains[(ancestor, descendant)] = self.is_ancestor(repo, f"origin/{ancestor}", f"origin/{descendant}")
                count = self.git(repo, "rev-list", "--no-merges", "--count", f"origin/{descendant}..origin/{ancestor}")
                repo.ahead[(ancestor, descendant)] = int(count.stdout.strip() or 0) if count.ok else 0

        worktrees = self.git(repo, "worktree", "list", "--porcelain")
        own_root = str(config_module.worktrees_dir())
        for worktree in parse_worktrees(worktrees.stdout):
            if not worktree.path.startswith(own_root):
                continue
            merge_head = query(["git", "-C", worktree.path, "rev-parse", "-q", "--verify", "MERGE_HEAD"])
            worktree.merge_in_progress = merge_head.ok
            unresolved = query(["git", "-C", worktree.path, "diff", "--name-only", "--diff-filter=U"])
            worktree.unresolved = tuple(line for line in unresolved.stdout.splitlines() if line)
            repo.worktrees.append(worktree)
        self.progress(f"{repo.key}-git", "done")

        self.progress(f"{repo.key}-github", "running")
        self.finish_github(repo, github)
        self.progress(f"{repo.key}-github", "done")

    def is_ancestor(self, repo, ancestor, descendant):
        return self.git(repo, "merge-base", "--is-ancestor", ancestor, descendant).code == 0

    def start_github(self, repo):
        """Starts the GitHub queries of a repository, which don't need the fetched branches: name → future"""
        slug = repo.slug
        calls = {
            "settings": ["api", f"repos/{slug}"],
            "branches": ["api", "--paginate", "--slurp", f"repos/{slug}/branches"],
            "labels": ["label", "list", "--repo", slug, "--limit", "300", "--json", "name"],
            "open_prs": ["pr", "list", "--repo", slug, "--state", "open", "--limit", "100", "--json",
                         "number,title,headRefName,baseRefName,state,url,headRefOid,labels,mergeable,mergeStateStatus,statusCheckRollup"],
            "into_main": ["pr", "list", "--repo", slug, "--state", "open", "--base", "main", "--limit", "100", "--json", "number,files"],
            "recent": ["pr", "list", "--repo", slug, "--state", "all", "--limit", "60", "--json",
                       "number,title,headRefName,baseRefName,state,url,headRefOid,labels,mergedAt"],
        }
        workflow = self.workflows[repo.key]
        for branch in LONG_LIVED:
            calls[f"run {branch}"] = ["run", "list", "--repo", slug, "--branch", branch, "--workflow", workflow, "--event", "push",
                                      "--limit", "1", "--json", "databaseId,status,conclusion,headSha,url,startedAt"]
        return {name: self.pool.submit(self.gh_json, repo, args) for name, args in calls.items()}

    def finish_github(self, repo, github):
        results = {name: future.result() for name, future in github.items()}
        settings = results["settings"]
        if settings:
            repo.delete_branch_on_merge = bool(settings.get("delete_branch_on_merge"))
            repo.allow_merge_commit = bool(settings.get("allow_merge_commit", True))
        for page in results["branches"] or []:
            for branch in page:
                repo.protected[branch["name"]] = bool(branch.get("protected"))
        repo.labels = {label["name"] for label in results["labels"] or []}
        repo.open_prs = [parse_pr(data) for data in results["open_prs"] or []]
        files = {data["number"]: tuple(item["path"] for item in data.get("files") or []) for data in results["into_main"] or []}
        for pr in repo.open_prs:
            pr.files = files.get(pr.number, ())
        repo.recent_prs = [parse_pr(data) for data in results["recent"] or []]
        checked = set()
        for pr in repo.recent_prs:
            pair = (pr.head, pr.base)
            if pr.state == "MERGED" and pair in MERGE_COMMIT_PAIRS and pair not in checked and pr.base in repo.branches:
                checked.add(pair)
                pr.head_in_base = self.is_ancestor(repo, pr.head_oid, f"origin/{pr.base}")
        for branch in LONG_LIVED:
            runs = results[f"run {branch}"]
            if branch in repo.branches and runs:
                run = runs[0]
                repo.runs[branch] = Run(run["databaseId"], run.get("status", ""), run.get("conclusion", "") or "", run.get("headSha", ""), run.get("url", ""),
                                        parse_time(run.get("startedAt")))

    def gather_release(self, state):
        tactility = state.tactility
        version = tactility.versions.get("beta")
        main_version = tactility.versions.get("main")
        urls = []
        if versions.parse(version):
            tag = versions.tag(version)
            release = self.pool.submit(query, ["gh", "api", f"repos/{tactility.slug}/releases/tags/{tag}", "--jq", ".tag_name"])
            docs = self.pool.submit(url_exists, docs_url(tag))
            folder = versions.catalog_folder(version)
            urls += [f"sdk/{version}/index.json", f"sdk/{version}-beta.json", f"apps/stable/{folder}/apps.json", f"apps/beta/{folder}/apps.json"]
        if versions.parse(main_version):
            urls += [f"sdk/{main_version}-beta.json", f"sdk/{main_version}-dev/index.json", f"apps/develop/{versions.catalog_folder(main_version)}/apps.json"]
        urls += [path for path in catalog_paths(state.apps) if path not in urls]
        for path, (exists, modified) in zip(urls, self.pool.map(url_info, (cdn_url(path) for path in urls))):
            state.cdn[path] = exists
            if exists and modified is not None:
                state.cdn_modified[path] = modified
        if versions.parse(version):
            state.releases[tag] = release.result().ok
            state.docs[tag] = docs.result()
        run = tactility.runs.get("stable")
        if run is not None:
            state.stable_run = run
            if run.status != "completed":
                pending = query(["gh", "api", f"repos/{tactility.slug}/actions/runs/{run.id}/pending_deployments"])
                if pending.ok:
                    try:
                        state.pending_environments = [(item["environment"]["id"], item["environment"]["name"]) for item in json.loads(pending.stdout or "[]")]
                    except (ValueError, KeyError, TypeError):
                        tactility.errors.append("Can't read the pending deployments of the stable build")


def read_version(content, file_name):
    if file_name == "version.txt":
        return content.strip()
    for line in content.splitlines():
        key, _, value = line.partition("=")
        if key.strip() == "sdk.version":
            return value.strip()
    return ""


def url_info(url):
    """(whether the URL exists, its Last-Modified time or None)"""
    request = urllib.request.Request(url, method="GET", headers={"User-Agent": "tactility-release-manager"})
    try:
        with urllib.request.urlopen(request, timeout=15) as response:
            return 200 <= response.status < 300, parse_http_time(response.headers.get("Last-Modified"))
    except (urllib.error.URLError, TimeoutError, OSError):
        return False, None


def url_exists(url):
    return url_info(url)[0]


def parse_time(text):
    """An ISO 8601 time from GitHub (e.g. 2026-12-11T21:53:20Z), None when missing or invalid"""
    try:
        return datetime.fromisoformat(text.replace("Z", "+00:00")) if text else None
    except ValueError:
        return None


def parse_http_time(text):
    """An HTTP date (e.g. Fri, 11 Dec 2026 21:53:20 GMT), None when missing or invalid"""
    try:
        return parsedate_to_datetime(text) if text else None
    except (TypeError, ValueError):
        return None


def tool_worktree_path(repo, branch):
    return Path(config_module.worktrees_dir()) / f"{repo.name}-{branch.replace('/', '-')}"
