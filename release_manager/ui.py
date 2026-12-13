"""The interface: the steps of the cycle in a sidebar, the selected step in the main area and the drift strip above it."""

import inspect
import os
from pathlib import Path
import webbrowser
from datetime import datetime

import flet as ft

from . import __version__, board
from . import config as config_module
from .planner import BLOCKED, DONE, OPTIONAL, READY, WAITING, plan
from .state import GATHER_STEPS, GatherError, Gatherer

DARK = {
    "BG": "#0F1217", "PANEL": "#141820", "CARD": "#171B22", "BORDER": "#262C36", "BORDER_STRONG": "#2F3744",
    "TEXT": "#E6E9EF", "TEXT_SOFT": "#C3C9D4", "MUTED": "#9AA3B2",
    "ACCENT": "#5B9BFF", "ACCENT_SOFT": "#17243A", "ACCENT_TEXT": "#8AB8FF", "ON_ACCENT": "#0B1220",
    "DISABLED_BG": "#2B3F63", "DISABLED_TEXT": "#9FB6DA", "BUTTON_BG": "#1C222B", "SELECTED": "#1E2633", "CODE_BG": "#0B0E12",
    "AMBER": "#F0B45A", "AMBER_BG": "#1E1A10", "AMBER_BORDER": "#5A4520", "AMBER_TEXT": "#F0D3A0",
    "GREEN": "#5CC98A", "GREEN_BG": "#13281D", "RED": "#FF7A6B", "RED_BG": "#2A1614",
}
LIGHT = {
    "BG": "#F6F7F9", "PANEL": "#EEF0F3", "CARD": "#FFFFFF", "BORDER": "#D9DDE3", "BORDER_STRONG": "#C5CBD3",
    "TEXT": "#161A20", "TEXT_SOFT": "#3A424E", "MUTED": "#5D6673",
    "ACCENT": "#2F6FDB", "ACCENT_SOFT": "#E3EDFC", "ACCENT_TEXT": "#1F5BBF", "ON_ACCENT": "#FFFFFF",
    "DISABLED_BG": "#C9D6EE", "DISABLED_TEXT": "#4F5F7A", "BUTTON_BG": "#FFFFFF", "SELECTED": "#DDE6F5", "CODE_BG": "#F3F4F6",
    "AMBER": "#B26A00", "AMBER_BG": "#FFF6E5", "AMBER_BORDER": "#E8C98A", "AMBER_TEXT": "#6B4300",
    "GREEN": "#1E8A4C", "GREEN_BG": "#E2F4EA", "RED": "#C23A2B", "RED_BG": "#FBE7E4",
}


class Colors:
    """The colors of the current appearance, which follows the system"""

    def use(self, dark):
        self.dark = dark
        self.__dict__.update(DARK if dark else LIGHT)


C = Colors()
C.use(True)
MONO = "monospace"
# The cells of a board row have one height: a row in a scrolling column can't stretch them.
# Badges are stacked, so the height follows the largest number of badges in the row.
CELL_BASE_HEIGHT = 78
BADGE_HEIGHT = 26

STATUS_LABELS = {DONE: "Done", READY: "Ready", OPTIONAL: "Optional", WAITING: "Waiting", BLOCKED: "Blocked"}


def text(value, size=13, color=None, weight=None, mono=False, selectable=False, **kwargs):
    return ft.Text(value, size=size, color=color or C.TEXT, weight=weight, font_family=MONO if mono else None, selectable=selectable, **kwargs)


def caption(value):
    return text(value.upper(), size=12, color=C.MUTED, weight=ft.FontWeight.W_600)


def button_style(bgcolor, color, border=None):
    return ft.ButtonStyle(
        bgcolor=bgcolor,
        color=color,
        shape=ft.RoundedRectangleBorder(radius=6),
        elevation=0,
        side=ft.BorderSide(1, border) if border else None,
        padding=ft.Padding.symmetric(horizontal=16, vertical=12),
    )


def primary_button(label, on_click, disabled=False):
    return ft.Button(content=label, on_click=on_click, disabled=disabled, style=button_style(C.ACCENT if not disabled else C.DISABLED_BG, C.ON_ACCENT if not disabled else C.DISABLED_TEXT))


def secondary_button(label, on_click):
    return ft.Button(content=label, on_click=on_click, style=button_style(C.BUTTON_BG, C.TEXT, C.BORDER_STRONG))


def open_url(url):
    webbrowser.open(url)


class App:
    def __init__(self, page, config):
        self.page = page
        self.config = config
        self.plan = None
        self.state = None
        self.selected = None
        self.show_help = False
        # Texts of the findings whose help is open
        self.open_finding_help = set()
        self.loading = False
        self.progress = {}
        # The state that is being gathered, shown on the board until the first plan exists
        self.partial = None
        self.error = ""
        self.selected_by_user = False

        page.title = "Tactility Release Manager"
        page.theme_mode = ft.ThemeMode.SYSTEM
        self.follow_system()
        page.on_platform_brightness_change = lambda _: (self.follow_system(), self.render())
        page.padding = 0
        page.enable_screenshots = bool(os.environ.get("TRM_SCREENSHOT"))
        page.window.width = 1280
        page.window.height = 860
        page.window.min_width = 1000
        page.window.min_height = 640

        self.file_picker = ft.FilePicker()

        self.nav = ft.Container(width=300, padding=20)
        self.strip = ft.Container(visible=False)
        self.body = ft.Container(expand=True, padding=ft.Padding.symmetric(horizontal=40, vertical=28))
        self.main = ft.Column([self.strip, ft.Column([self.body], expand=True, scroll=ft.ScrollMode.AUTO)], spacing=0, expand=True)
        page.add(ft.Row([self.nav, self.main], spacing=0, expand=True, vertical_alignment=ft.CrossAxisAlignment.STRETCH))

        if config.problems():
            self.render()
            self.open_settings()
        else:
            self.refresh()

    def follow_system(self):
        """The appearance follows the system. The title bar is drawn by the OS: it gets the same brightness."""
        brightness = self.page.platform_brightness or ft.Brightness.LIGHT
        C.use(brightness == ft.Brightness.DARK)
        self.page.window.brightness = brightness

    # State

    def refresh(self, _=None):
        if self.loading:
            return
        self.loading = True
        self.progress = {}
        gatherer = Gatherer(self.config, progress=self.on_progress)
        self.partial = gatherer.state
        self.render()
        self.page.run_thread(self.gather, gatherer)

    def on_progress(self, key, status):
        self.progress[key] = status
        self.page.run_task(self.show_progress)

    async def show_progress(self):
        if self.loading:
            self.render()

    def gather(self, gatherer):
        try:
            state = gatherer.gather()
            result = plan(state)
            error = ""
        except GatherError as exception:
            state, result, error = None, None, str(exception)
        self.page.run_task(self.apply, state, result, error)

    async def apply(self, state, result, error):
        self.loading = False
        self.partial = None
        self.error = error
        if result is not None:
            previous_id = self.plan.steps[self.selected].id if self.selected_by_user and self.plan and self.selected is not None and self.selected < len(self.plan.steps) else None
            self.state, self.plan = state, result
            ids = [step.id for step in result.steps]
            if previous_id in ids:
                self.selected = ids.index(previous_id)
            else:
                self.selected, self.selected_by_user = result.current, False
        self.render()
        if result is not None and os.environ.get("TRM_SCREENSHOT"):
            await self.screenshot(os.environ["TRM_SCREENSHOT"])

    async def screenshot(self, path):
        """For checking the layout during development: saves a screenshot once the state is shown"""
        data = self.page.take_screenshot(pixel_ratio=1, delay=1000)
        if inspect.isawaitable(data):
            data = await data
        with open(path, "wb") as file:
            file.write(data)

    def select(self, index):
        self.selected = index
        self.selected_by_user = index != (self.plan.current if self.plan else None)
        self.show_help = False
        self.render()

    # Rendering

    def render(self):
        self.page.bgcolor = C.BG
        self.nav.bgcolor = C.PANEL
        self.nav.border = ft.Border.only(right=ft.BorderSide(1, C.BORDER))
        self.render_nav()
        self.render_strip()
        self.render_body()
        self.page.update()

    def render_nav(self):
        controls = [ft.Column([text("Tactility Release Manager", size=15, weight=ft.FontWeight.BOLD), text(f"v{__version__}", size=12, color=C.MUTED)], spacing=2)]
        if self.plan:
            controls.append(ft.Column([text("Current cycle", size=12, color=C.MUTED), text(self.plan.stage, weight=ft.FontWeight.W_600)], spacing=4))
            items = []
            for index, step in enumerate(self.plan.steps):
                items.append(self.nav_item(index, step))
            controls.append(ft.Column(items, spacing=2))
        elif self.loading:
            controls.append(ft.Container(spinner(32), padding=ft.Padding.only(top=24), alignment=ft.Alignment.CENTER))
        controls.append(ft.Container(expand=True))
        checked = self.state.checked_at.strftime("%H:%M") if self.state else "never"
        label = "Checking…" if self.loading else f"Refresh · checked {checked}"
        controls.append(ft.Row([
            ft.Button(content=label, on_click=self.refresh, disabled=self.loading, expand=True, style=button_style(C.BUTTON_BG, C.TEXT, C.BORDER_STRONG)),
            ft.IconButton(icon=ft.Icons.SETTINGS_OUTLINED, icon_color=C.MUTED, tooltip="Settings", on_click=lambda _: self.open_settings()),
        ], spacing=8))
        self.nav.content = ft.Column(controls, spacing=16, expand=True)

    def nav_item(self, index, step):
        number = str(index + 1)
        if step.status == DONE:
            badge = ft.Container(text("✓", size=11, color=C.GREEN), width=20, height=20, bgcolor=C.GREEN_BG, border_radius=10, alignment=ft.Alignment.CENTER)
        elif index == self.selected:
            badge = ft.Container(text(number, size=11, color=C.ON_ACCENT), width=20, height=20, bgcolor=C.ACCENT, border_radius=10, alignment=ft.Alignment.CENTER)
        else:
            badge = ft.Container(text(number, size=11, color=C.MUTED), width=20, height=20, border=ft.Border.all(1, C.BORDER_STRONG), border_radius=10, alignment=ft.Alignment.CENTER)
        color = C.MUTED if step.status in (DONE, BLOCKED) and index != self.selected else C.TEXT
        label = text(step.title, color=color, weight=ft.FontWeight.W_600 if index == self.selected else None, expand=True)
        row = [badge, label]
        if step.status == OPTIONAL:
            row.append(text("optional", size=11, color=C.MUTED))
        elif step.status == WAITING:
            row.append(text("waiting", size=11, color=C.AMBER))
        return ft.Container(
            ft.Row(row, spacing=10),
            padding=ft.Padding.symmetric(horizontal=10, vertical=8),
            border_radius=6,
            bgcolor=C.SELECTED if index == self.selected else None,
            on_click=lambda _, i=index: self.select(i),
            ink=True,
        )

    def render_strip(self):
        findings = self.plan.findings if self.plan else []
        rows = []
        if self.error:
            rows.append(self.finding_row("error", self.error, [], []))
        for finding in findings:
            rows.append(self.finding_row(finding.level, finding.text, finding.actions, finding.links, finding.help))
        self.strip.visible = bool(rows)
        warning = any(finding.level in ("error", "warning") for finding in findings) or self.error
        self.strip.content = ft.Column(rows, spacing=8)
        self.strip.padding = ft.Padding.symmetric(horizontal=40, vertical=12)
        self.strip.bgcolor = C.AMBER_BG if warning else C.CARD
        self.strip.border = ft.Border.only(bottom=ft.BorderSide(1, C.AMBER_BORDER if warning else C.BORDER))

    def finding_row(self, level, value, actions, links, help_text=""):
        color = {"error": C.RED, "warning": C.AMBER}.get(level, C.ACCENT_TEXT)
        controls = [
            ft.Container(width=8, height=8, bgcolor=color, border_radius=4),
            text(value, color=C.AMBER_TEXT if level in ("warning", "error") else C.TEXT_SOFT, expand=True, selectable=True),
        ]
        for action in actions:
            controls.append(secondary_button(action.button, lambda _, action=action: self.confirm(action)))
        for label, url in links:
            controls.append(ft.TextButton(content=label, on_click=lambda _, url=url: open_url(url), style=ft.ButtonStyle(color=C.ACCENT_TEXT)))
        row = ft.Row(controls, spacing=12, vertical_alignment=ft.CrossAxisAlignment.CENTER)
        if not help_text:
            return row
        is_open = value in self.open_finding_help
        controls.append(secondary_button("Hide help" if is_open else "Help", lambda _: self.toggle_finding_help(value)))
        if not is_open:
            return row
        return ft.Column([
            row,
            ft.Container(text(help_text, color=C.TEXT_SOFT, selectable=True), width=820, padding=ft.Padding.only(left=20, top=4, bottom=4)),
        ], spacing=4)

    def render_body(self):
        if not self.plan:
            message = "Reading the state of the repositories…" if self.loading else (self.error or "Set the paths of the repositories in the settings.")
            controls = [text(message, size=15, color=C.TEXT_SOFT)]
            if self.loading:
                controls = [self.board(self.partial), *controls, self.progress_checklist()]
            self.body.content = ft.Column(controls, spacing=16)
            return
        if not self.plan.steps:
            self.body.content = ft.Column([text("No steps: see the messages above.", size=15, color=C.TEXT_SOFT)])
            return
        board_view = self.board()
        index = self.selected if self.selected is not None and 0 <= self.selected < len(self.plan.steps) else max(self.plan.current, 0)
        step = self.plan.steps[index]
        status_color = {DONE: C.GREEN, READY: C.ACCENT_TEXT, OPTIONAL: C.ACCENT_TEXT, WAITING: C.AMBER, BLOCKED: C.RED}[step.status]
        controls = [
            board_view,
            caption(f"Step {index + 1} of {len(self.plan.steps)} · {step.repo}"),
            text(step.title, size=26, weight=ft.FontWeight.W_600),
            text(step.summary, size=15, color=C.TEXT_SOFT),
            ft.Row([
                ft.Container(text(STATUS_LABELS[step.status], size=12, color=status_color, weight=ft.FontWeight.W_600),
                             padding=ft.Padding.symmetric(horizontal=8, vertical=3), border_radius=999, bgcolor=C.CARD, border=ft.Border.all(1, C.BORDER_STRONG)),
                text(step.status_text, color=C.TEXT_SOFT, expand=True, selectable=True),
            ], spacing=10),
        ]
        card = []
        if step.pr is not None:
            pr = step.pr
            card.append(ft.Row([
                text(f"#{pr.number}", size=15, mono=True, weight=ft.FontWeight.W_500),
                text(f"{pr.base} ← {pr.head}", color=C.TEXT_SOFT, mono=True),
                text(pr.title, color=C.MUTED, expand=True, no_wrap=True, overflow=ft.TextOverflow.ELLIPSIS),
            ], spacing=12))
        for ok, value in step.checks:
            mark, color = ("✓", C.GREEN) if ok else ("✗", C.RED) if ok is False else ("•", C.AMBER)
            card.append(ft.Row([text(mark, color=color, width=14), text(value, color=C.TEXT_SOFT, expand=True)], spacing=10))
        merge_actions = [action for action in step.actions if action.commands and action.commands[0].argv[:3] == ["gh", "pr", "merge"]]
        for action in merge_actions:
            method = "Merge commit" if "--merge" in action.commands[0].argv else "Squash"
            card.append(ft.Container(ft.Row([
                ft.Icon(ft.Icons.LOCK_OUTLINE, size=16, color=C.MUTED),
                text(method, weight=ft.FontWeight.W_600),
                text("· squash and rebase are off for this step" if method == "Merge commit" else "· a single commit on main", color=C.MUTED, expand=True),
                text(action.commands[0].display(), size=12, color=C.MUTED, mono=True),
            ], spacing=10), padding=12, border_radius=8, bgcolor=C.BG, border=ft.Border.all(1, C.BORDER)))
        if card:
            controls.append(ft.Container(ft.Column(card, spacing=10), padding=18, bgcolor=C.CARD, border=ft.Border.all(1, C.BORDER), border_radius=10, width=820))

        buttons = []
        for number, action in enumerate(step.actions):
            handler = lambda _, action=action: self.confirm(action)
            buttons.append(primary_button(action.button, handler) if number == 0 else secondary_button(action.button, handler))
        if step.status != DONE:
            buttons.append(secondary_button("I did it myself", self.refresh))
        buttons.append(secondary_button("Hide help" if self.show_help else "Help", self.toggle_help))
        for label, url in step.links:
            buttons.append(ft.TextButton(content=label, on_click=lambda _, url=url: open_url(url), style=ft.ButtonStyle(color=C.ACCENT_TEXT)))
        controls.append(ft.Row(buttons, spacing=10, wrap=True))
        if self.show_help:
            controls.append(ft.Container(text(step.help, color=C.TEXT_SOFT, selectable=True), width=820, padding=ft.Padding.only(top=12), border=ft.Border.only(top=ft.BorderSide(1, C.BORDER))))
        self.body.content = ft.Column(controls, spacing=18)

    def progress_checklist(self):
        rows = []
        for key, label in GATHER_STEPS:
            status = self.progress.get(key)
            if status == "done":
                mark = text("✓", color=C.GREEN)
            elif status == "running":
                mark = spinner(14)
            else:
                mark = text("•", color=C.MUTED)
            rows.append(ft.Row([ft.Container(mark, width=14, alignment=ft.Alignment.CENTER), text(label, color=C.TEXT if status else C.MUTED)], spacing=10))
        return ft.Column(rows, spacing=8)

    def syncing(self, key):
        """Whether a board row is still being read: its branches, CI runs and, for the apps, the catalogs"""
        if not self.loading:
            return False
        parts = [f"{key}-git", f"{key}-github"] + (["release"] if key == "apps" else [])
        return any(self.progress.get(part) != "done" for part in parts)

    def board(self, state=None):
        """main, beta and stable of both repositories, with versions, CI and drift.
        While a refresh runs, the cards keep the previous data and show a spinner in their corner."""
        state = state or self.state
        first_load = self.state is None
        badge_colors = {board.OK: (C.GREEN, C.GREEN_BG), board.INFO: (C.ACCENT_TEXT, C.ACCENT_SOFT), board.WARN: (C.AMBER, C.AMBER_BG), board.BAD: (C.RED, C.RED_BG)}
        header = [ft.Container(width=120)] + [ft.Container(caption(label), expand=1) for _, label in board.COLUMNS]
        lines = [ft.Row(header, spacing=12)]
        for key, row in zip(("tactility", "apps"), board.rows(state)):
            cells = [ft.Container(text(row.name, weight=ft.FontWeight.W_600), width=120, padding=ft.Padding.only(top=12))]
            syncing = self.syncing(key)
            # On the first load a row only has data once its branches are read
            empty = first_load and self.progress.get(f"{key}-git") != "done"
            height = CELL_BASE_HEIGHT + BADGE_HEIGHT * max([len(cell.badges) for cell in row.cells if cell.exists and not empty] + [1])
            for cell in row.cells:
                if empty:
                    content = ft.Column([])
                    card = dict(bgcolor=C.CARD, border=ft.Border.all(1, C.BORDER))
                elif not cell.exists:
                    content = ft.Column([text(cell.title, size=15, mono=True), text(cell.detail, color=C.MUTED)], spacing=6)
                    card = dict(border=ft.Border.all(1, C.BORDER_STRONG))
                else:
                    badges = [ft.Container(text(value, size=12, color=badge_colors[kind][0]), bgcolor=badge_colors[kind][1], border_radius=999,
                                           padding=ft.Padding.symmetric(horizontal=8, vertical=2)) for value, kind in cell.badges]
                    title = text(cell.title, size=15, mono=True, no_wrap=True, overflow=ft.TextOverflow.ELLIPSIS, expand=True)
                    if cell.ci:
                        label, kind = cell.ci
                        icon = {board.OK: ft.Icons.CHECK_CIRCLE, board.INFO: ft.Icons.SCHEDULE, board.WARN: ft.Icons.HOURGLASS_TOP, board.BAD: ft.Icons.CANCEL}[kind]
                        title = ft.Row([ft.Container(ft.Icon(icon, size=18, color=badge_colors[kind][0]), tooltip=label), title], spacing=6)
                    content = ft.Column([
                        title,
                        text(cell.detail, color=C.MUTED, size=12, no_wrap=True, overflow=ft.TextOverflow.ELLIPSIS),
                        ft.Column(badges, spacing=6, horizontal_alignment=ft.CrossAxisAlignment.START),
                    ], spacing=6)
                    warn = any(kind in (board.WARN, board.BAD) for _, kind in cell.badges + ([cell.ci] if cell.ci else []))
                    card = dict(bgcolor=C.CARD, border=ft.Border.all(1, C.AMBER_BORDER if warn else C.BORDER),
                                on_click=lambda _, url=cell.url: open_url(url), tooltip="Open on GitHub")
                if syncing:
                    content = ft.Stack([content, ft.Container(spinner(20), right=0, bottom=0)], expand=True)
                cells.append(ft.Container(content, expand=1, height=height, padding=12, border_radius=10, **card))
            lines.append(ft.Row(cells, spacing=12, vertical_alignment=ft.CrossAxisAlignment.START))
        return ft.Container(ft.Column(lines, spacing=10), padding=ft.Padding.only(bottom=8), border=ft.Border.only(bottom=ft.BorderSide(1, C.BORDER)))

    def toggle_help(self, _):
        self.show_help = not self.show_help
        self.render()

    def toggle_finding_help(self, value):
        self.open_finding_help ^= {value}
        self.render()

    # Confirmation and running

    def confirm(self, action):
        commands = ft.Column([text(f"{number + 1}  {command.display()}" + (f"\n   {command.note}" if command.note else ""), size=12, color=C.TEXT_SOFT, mono=True, selectable=True)
                              for number, command in enumerate(action.commands)], spacing=6)
        output = ft.Column([], spacing=4, scroll=ft.ScrollMode.AUTO, height=220, visible=False)
        details = ft.Column([
            caption("Confirm · changes the repository"),
            text(action.summary, color=C.TEXT_SOFT),
            self.detail_row("Repository", action.repo.slug),
            self.detail_row("Affects", ", ".join(action.affects)),
            self.detail_row("Not touched", action.untouched),
            text("Commands, in order", size=12, color=C.MUTED, weight=ft.FontWeight.W_600),
            ft.Container(commands, padding=14, bgcolor=C.CODE_BG, border=ft.Border.all(1, C.BORDER), border_radius=8),
            text("If a command fails, the rest don't run and the output is shown.", size=12, color=C.MUTED),
            output,
        ], spacing=12, tight=True, width=760)
        cancel = secondary_button("Cancel", lambda _: self.page.pop_dialog())
        run = primary_button(f"Run {len(action.commands)} command{'s' if len(action.commands) != 1 else ''}", None)
        dialog = ft.AlertDialog(modal=True, title=text(action.title, size=20, weight=ft.FontWeight.W_600), content=details, actions=[cancel, run], bgcolor=C.CARD, scrollable=True)

        def start(_):
            cancel.disabled = True
            run.disabled = True
            run.content = "Running…"
            output.visible = True
            self.page.update()
            self.page.run_thread(self.execute, action, output, dialog, cancel, run)

        run.on_click = start
        self.page.show_dialog(dialog)

    def detail_row(self, label, value):
        return ft.Row([text(label, color=C.MUTED, width=110), text(value, color=C.TEXT_SOFT, expand=True, selectable=True)], spacing=12)

    def execute(self, action, output, dialog, cancel, run):
        failed = False
        for command in action.commands:
            self.page.run_task(self.add_output, output, f"$ {command.display()}", C.MUTED)
            result = command.execute()
            for stream in (result.stdout, result.stderr):
                if stream.strip():
                    self.page.run_task(self.add_output, output, stream.strip(), C.TEXT_SOFT)
            if not result.ok:
                self.page.run_task(self.add_output, output, f"Failed with exit code {result.code}. The remaining commands didn't run.", C.RED)
                failed = True
                break
        self.page.run_task(self.finish, dialog, cancel, run, failed)

    async def add_output(self, output, value, color):
        output.controls.append(text(value, size=12, color=color, mono=True, selectable=True))
        self.page.update()

    async def finish(self, dialog, cancel, run, failed):
        cancel.visible = False
        run.disabled = False
        run.content = "Close"

        def close(_):
            self.page.pop_dialog()
            self.refresh()

        run.on_click = close
        if not failed:
            dialog.title = text("Done", size=20, weight=ft.FontWeight.W_600, color=C.GREEN)
        self.page.update()

    # Settings

    def open_settings(self):
        tactility = ft.TextField(label="Tactility checkout", value=self.config.tactility_path, width=500)
        apps = ft.TextField(label="TactilityApps checkout", value=self.config.apps_path, width=500)
        problems = text("\n".join(self.config.problems()), color=C.RED)

        def path_row(field, title):
            async def browse(_):
                path = await self.file_picker.get_directory_path(dialog_title=title, initial_directory=field.value.strip() or None)
                if path:
                    field.value = path
                    self.page.update()

            return ft.Row([field, secondary_button("Browse…", browse)], spacing=8)

        def save(_):
            candidate = config_module.Config(tactility.value.strip(), apps.value.strip())
            issues = candidate.problems()
            if issues:
                problems.value = "\n".join(issues)
                self.page.update()
                return
            self.config.tactility_path, self.config.apps_path = candidate.tactility_path, candidate.apps_path
            config_module.save(self.config)
            self.page.pop_dialog()
            self.refresh()

        dialog = ft.AlertDialog(
            modal=True,
            title=text("Settings", size=20, weight=ft.FontWeight.W_600),
            content=ft.Column([path_row(tactility, "Tactility checkout"), path_row(apps, "TactilityApps checkout"), problems], tight=True, spacing=12),
            actions=[secondary_button("Cancel", lambda _: self.page.pop_dialog()), primary_button("Save", save)],
            bgcolor=C.CARD,
        )
        self.page.show_dialog(dialog)


def spinner(size):
    """The spinning Tactility logo, shown where data is still being read"""
    return ft.Image(src="spinner.gif", width=size, height=size)


def run(config):
    ft.run(lambda page: App(page, config), assets_dir=str(Path(__file__).parent / "assets"))
