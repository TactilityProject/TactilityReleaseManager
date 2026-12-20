"""Actions change a repository. Each one only runs after the user confirmed its commands in a dialog."""

from dataclasses import dataclass, field

from .shell import Command, write_file
from .state import tool_worktree_path

PROMOTION_LABEL = "promotion"


@dataclass
class Action:
    title: str
    summary: str
    repo: object
    commands: list
    affects: list = field(default_factory=list)
    untouched: str = "main, beta and stable unless listed above, and your own checkouts"
    button: str = "Do it for me"


def gh_repo_args(repo):
    return ["--repo", repo.slug]


def open_pr(repo, head, base, title, body, label=True):
    argv = ["gh", "pr", "create", *gh_repo_args(repo), "--base", base, "--head", head, "--title", title, "--body", body]
    if label:
        argv += ["--label", PROMOTION_LABEL]
    return Action(
        title=f"Open pull request: {head} into {base}",
        summary=f"Opens a pull request on GitHub to merge {head} into {base}." + (f" It gets the {PROMOTION_LABEL} label, so release notes leave it out." if label else ""),
        repo=repo,
        commands=[Command(argv)],
        affects=[f"new pull request into {base}"],
        button="Open pull request",
    )


def merge_pr(repo, pr, method="merge"):
    """method is merge (a merge commit) or squash. Promotions and merge-backs always use merge."""
    flag = {"merge": "--merge", "squash": "--squash"}[method]
    # Without a subject, GitHub squashes a single commit with its own message, which can hold [no ci]
    subject = ["--subject", f"{pr.title} (#{pr.number})"] if method == "squash" else []
    description = "with a merge commit, so both branches keep sharing history" if method == "merge" else "as one squashed commit"
    return Action(
        title=f"Merge pull request #{pr.number}",
        summary=f"Merges #{pr.number} ({pr.head} into {pr.base}) {description}. The branch {pr.head} isn't deleted.",
        repo=repo,
        commands=[Command(["gh", "pr", "merge", str(pr.number), *gh_repo_args(repo), flag, *subject])],
        affects=[pr.base],
        button="Merge with merge commit" if method == "merge" else "Squash and merge",
    )


def create_branch(repo, name, from_branch):
    sha = repo.branches[from_branch]
    return Action(
        title=f"Create {name} from {from_branch}",
        summary=f"Creates the branch {name} on GitHub at the current commit of {from_branch} ({sha[:8]}). A branch that doesn't exist yet can't be the base of a pull request, so this is done once.",
        repo=repo,
        commands=[Command(["gh", "api", "-X", "POST", f"repos/{repo.slug}/git/refs", "-f", f"ref=refs/heads/{name}", "-f", f"sha={sha}"])],
        affects=[f"new branch {name}"],
        button=f"Create {name}",
    )


def create_label(repo):
    return Action(
        title=f"Create the {PROMOTION_LABEL} label",
        summary=f"Creates the {PROMOTION_LABEL} label in {repo.slug}. Promotion and merge-back pull requests get it, so release notes leave them out.",
        repo=repo,
        commands=[Command(["gh", "label", "create", PROMOTION_LABEL, *gh_repo_args(repo), "--description", "Promotion or merge-back between main, beta and stable", "--color", "BFD4F2"])],
        affects=["labels"],
        button="Create label",
    )


def replace_property(path, key, value):
    """A command that sets key=value in a properties file, keeping the other lines"""

    def run():
        with open(path, encoding="utf-8") as file:
            lines = file.read().splitlines()
        found = False
        for index, line in enumerate(lines):
            if line.split("=", 1)[0].strip() == key:
                lines[index] = f"{key}={value}"
                found = True
        if not found:
            lines.append(f"{key}={value}")
        with open(path, "w", encoding="utf-8") as file:
            file.write("\n".join(lines) + "\n")

    return Command(text=f"set {key}={value} in {path}", run=run)


def bump_pr(repo, branch, file_name, version, title, skip_ci=False):
    """Changes the version on a new branch from main in a worktree, pushes it and opens a pull request into main.
    With skip_ci, the commit message has [no ci], so pushing the branch doesn't start a build."""
    worktree = tool_worktree_path(repo, branch)
    target = worktree / file_name
    change = write_file(target, version + "\n") if file_name == "version.txt" else replace_property(target, "sdk.version", version)
    message = f"{title} [no ci]" if skip_ci else title
    no_ci = " The commit message has [no ci], so the push doesn't start a build. Merge it with the merge action of this tool: the squashed commit gets the title of the pull request, so main builds." if skip_ci else ""
    return Action(
        title=title,
        summary=f"Makes the branch {branch} from origin/main in a separate worktree, sets the version to {version} in {file_name}, pushes it and opens a pull request into main.{no_ci}",
        repo=repo,
        commands=[
            Command(["git", "-C", repo.path, "worktree", "add", "--no-track", "-b", branch, str(worktree), "origin/main"]),
            change,
            Command(["git", "-C", str(worktree), "commit", "-a", "-m", message]),
            Command(["git", "-C", str(worktree), "push", "-u", "origin", branch]),
            Command(["gh", "pr", "create", *gh_repo_args(repo), "--base", "main", "--head", branch, "--title", title, "--body", f"Sets the version to {version} (ADR 0023)."]),
        ],
        affects=[f"new branch {branch}", "new pull request into main", f"worktree {worktree}"],
        button="Open pull request",
    )


def prepare_merge_branch(repo, child, parent, conflicts):
    branch = f"merge/{child}-into-{parent}"
    worktree = tool_worktree_path(repo, branch)
    files = ", ".join(conflicts) if conflicts else "unknown files"
    return Action(
        title=f"Prepare merge of {child} into {parent}",
        summary=f"A direct pull request isn't possible: the merge conflicts in {files}. This makes the branch {branch} from origin/{parent} in a separate worktree and merges origin/{child} into it. Then you resolve the conflicts there.",
        repo=repo,
        commands=[
            Command(["git", "-C", repo.path, "worktree", "add", "--no-track", "-b", branch, str(worktree), f"origin/{parent}"]),
            Command(["git", "-C", str(worktree), "merge", "--no-ff", "--no-edit", f"origin/{child}"], ok_codes=(0, 1), note="Exits with 1 when there are conflicts: that's expected here."),
        ],
        affects=[f"new local branch {branch}", f"worktree {worktree}"],
        button="Prepare merge branch",
    )


def finish_merge_branch(repo, worktree, commit):
    commands = []
    if commit:
        commands.append(Command(["git", "-C", worktree.path, "commit", "--no-edit"]))
    commands.append(Command(["git", "-C", worktree.path, "push", "-u", "origin", worktree.branch]))
    return Action(
        title=f"Commit and push {worktree.branch}",
        summary=f"Commits the resolved merge in {worktree.path} and pushes {worktree.branch} to GitHub." if commit else f"Pushes {worktree.branch} to GitHub.",
        repo=repo,
        commands=commands,
        affects=[f"branch {worktree.branch} on GitHub"],
        button="Commit and push" if commit else "Push",
    )


def cleanup(repo, branch, remote, local, worktree):
    commands = []
    if remote:
        commands.append(Command(["git", "-C", repo.path, "push", "origin", "--delete", branch]))
    if worktree is not None:
        commands.append(Command(["git", "-C", repo.path, "worktree", "remove", worktree.path]))
    if local:
        commands.append(Command(["git", "-C", repo.path, "branch", "-D", branch]))
    commands.append(Command(["git", "-C", repo.path, "worktree", "prune"]))
    affects = [f"{branch} ({', '.join(part for part, present in (('GitHub', remote), ('local', local)) if present)})"]
    if worktree is not None:
        affects.append(f"worktree {worktree.path}")
    return Action(
        title=f"Clean up {branch}",
        summary=f"Its pull request is closed, so the branch {branch} isn't needed anymore." + (" The worktree is only removed when it has no uncommitted changes." if worktree is not None else ""),
        repo=repo,
        commands=commands,
        affects=affects,
        untouched="main, beta, stable and your own checkouts",
        button="Clean up",
    )


def rerun_build(repo, run, branch, reason):
    return Action(
        title=f"Re-run the build of {branch}",
        summary=f"Runs the latest build of {branch} ({run.head_sha[:8]}) again. {reason}",
        repo=repo,
        commands=[Command(["gh", "run", "rerun", str(run.id), *gh_repo_args(repo)])],
        affects=[f"build run {run.id}", f"the catalog that the build of {branch} publishes"],
        button="Re-run build",
    )


def approve_deployment(repo, run, environments, version):
    argv = ["gh", "api", "-X", "POST", f"repos/{repo.slug}/actions/runs/{run.id}/pending_deployments"]
    for environment_id, _ in environments:
        argv += ["-F", f"environment_ids[]={environment_id}"]
    argv += ["-f", "state=approved", "-f", f"comment=Apps of {version} are published"]
    names = ", ".join(name for _, name in environments)
    return Action(
        title=f"Approve the stable firmware {version}",
        summary=f"Approves the waiting deployment ({names}) of the stable build, which publishes the firmware on the stable channel and creates the GitHub release.",
        repo=repo,
        commands=[Command(argv)],
        affects=[f"environment {names}", "stable channel on the CDN"],
        button="Approve",
    )
