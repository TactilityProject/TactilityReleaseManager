# Requirements

Tactility Release Manager is a desktop tool (PC only, not mobile) that manages releases of the Tactility firmware + SDK and of TactilityApps through the channels develop → beta → stable.

## Source of truth

The release process is defined in the Tactility repository (the configured Tactility path, usually `../Tactility`). Read these before changing what the tool detects or proposes, and follow them where this file is less specific:

- ADR 0023, release channels develop, beta and stable: `Documentation/adr/0023-release-channels-develop-beta-stable.md`. Branches and channels, promotion with merge commits, merging fixes down, `version.txt` and the version bump after a release, tags, SDKs, the app catalogs (`develop`, `beta` and `stable`), TactilityApps branches and the order of a release (its Flow section).
- The rule that summarises it: `.claude/rules/release-channels.md`.
- How CI derives versions and tags, and when it fails: `Buildscripts/ci-version.py`.
- What CI does per branch (tagging, the `stable` environment approval, the GitHub release): `.github/workflows/build.yml`.

When the ADR changes, update the tool and this file to match. Don't encode a different process in the tool than the ADR describes.

## Configuration

- The config holds two paths: the Tactility checkout and the TactilityApps checkout.

## State

- The tool determines the current stage of the release cycle itself, from `git` and GitHub (`gh`), plus the CDN where that is the only source (SDK and app catalog) and the documentation site (docs.tactilityproject.org/<tag>/). It stores no release state of its own: PR numbers and progress are found again from GitHub after a restart.
- It knows when a branch has commits that its parent doesn't have (`beta` vs `main`, `stable` vs `beta`, in both repos), and tells the user about them proactively, with an offer to merge them back.
- It warns when the latest build of TactilityApps `main` is older than the newest `-dev` SDK, with an offer to run that build again. Apps aren't rebuilt automatically.

## Steps

- Once the state is known, the tool shows the next step. The user chooses which step to do.
- Each step has a short description and a help text the user can open when they need more.
- The tool tells the user what to do and offers to do it for them (e.g. open the pull request and note its number, rather than asking the user to open it and type the number). "I did it myself" is always possible: the state is read again.

## Pull requests and merging

- Almost every merge goes through a pull request, including promotions (`main` into `beta`, `beta` into `stable`) and merge-backs (`beta` into `main`, `stable` into `beta`).
- Promotion and merge-back pull requests are merged with a merge commit (`gh pr merge <n> --merge`), never squashed or rebased: the branches must keep sharing history. The tool offers no other method for them.
- Promotion and merge-back pull requests get the `promotion` label, so the release notes leave them out.
- When a merge-back has conflicts, the tool prepares a branch from the target in a separate `git worktree` (under the tool's data folder, never in the user's checkouts), merges into it and lets the user resolve the conflicts. The pull request is opened from that branch, still merged with a merge commit.
- Never use `gh pr merge --delete-branch`, and never delete `main`, `beta` or `stable`.

## Confirmation

- Every action that changes anything asks for confirmation first, with any tool: git (commit, merge, push, branch, tag, worktree), gh (pull requests, labels, API calls that write), file edits.
- The confirmation dialog shows what the action does, the repository, the branches it affects and what it doesn't touch, and the exact commands in order. Buttons: Cancel and Run.
- One dialog per action. Nothing runs as a side effect of another action. If a command fails, the rest don't run and the output is shown.
- Read-only commands (`git fetch`, `log`, `rev-list`, `show`, `gh pr list/view`, `gh run list`, GET API calls) run without asking.

## Cleanup

- After a pull request from a branch the tool created (`merge/*`, `bump/*`) is merged or closed, the tool offers to clean up: the branch on GitHub, the local branch and the worktree. That cleanup asks for confirmation like any other action.
- Leftovers are detected on every refresh, so missed cleanups (a crash, a merge on GitHub) are found too.
- The tool warns when "Automatically delete head branches" is on, because GitHub would then delete a long-lived branch after a merge-back.

## Interface

- The appearance follows the system (light or dark), including the title bar, which the OS draws (`page.window.brightness`), like the tools of the Tactility SDK (`Buildscripts/TactilitySDK/Tools/_flet_theme.py`).
- A pipeline board shows main, beta and stable of both repositories: the version of each build, the commit, CI, commits a branch has that its parent or child lacks, the app catalogs and branch protection.
- The chosen layout is the guided stepper (layout B) with the drift strip of layout A: a sidebar with the steps of the cycle, the selected step in the main area, and drift and cleanup items in a strip at the top.
