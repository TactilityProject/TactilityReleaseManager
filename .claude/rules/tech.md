# Technology

- Python with Flet (pinned in `requirements.txt`). Flet 1.x API: `ft.run(main)`, `ft.Button`, `ft.Border.all()`, `ft.Padding.symmetric()`, `page.show_dialog()`/`page.pop_dialog()`.
- Run from a venv in `.venv/`: `python -m release_manager`.
- `git` and `gh` run as subprocesses. Reads go through `shell.query()`. Changes are `shell.Command`s inside an `actions.Action`, which only runs after the confirmation dialog.
- The planner (`planner.py`) is a pure function of the gathered state, so it is tested without git or GitHub: `python -m unittest discover tests`.
