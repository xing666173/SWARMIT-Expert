# Repository Guidelines

## Project Structure

SWARM_IT coordinates multi-agent work in Codex. Read [the design](SWARM_IT.md), [the design notes](SWARM_IT_Notes.md), and [the workflow diagram](design.png) before changing behavior. Trace decisions by label because section numbers differ between the diagram and the text.

- `skills/swarm-it/` is the installable package. `SKILL.md` and `references/` guide model decisions. `assets/plan.eight.json` provides a reproducible sample.
- Inside the package, `scripts/swarm.py` exposes the CLI. `scripts/swarm_it/` contains the state machine, storage, hooks, and the loopback dashboard in `web/`.
- `install.py` installs the skill for one project. `install_user.py` targets an explicit Codex home. `tools/` holds probes, evidence checks, and packaging tools. `tests/` contains regression and browser tests. `docs/` records decisions, host research, and reviewed evidence.

## Development Commands

Run these commands from the repository root with Python 3.11+ and PowerShell 7.

- `python -I -S -B install_user.py --home <absolute-test-home>` previews a user installation. Keep tests in disposable profiles.
- `python -B install.py --root <project>` previews a project installation. Use a disposable directory for experiments.
- `python -B skills/swarm-it/scripts/swarm.py --help` lists commands. [GUIDE.md](GUIDE.md) shows how to start and stop a local board.
- `python -B -X utf8 -m unittest discover -s tests -v` runs the standard-library suite.
- `python -B tools/verify_evidence.py` checks recorded outcomes without running archived code.
- `python -B tools/package.py` builds the local ZIP. Recheck it with `--verify`.

## Style and Naming

Use four spaces and `snake_case` for Python, two spaces and `camelCase` for JavaScript. Run `ruff check .` and `ruff format --check .` when available.

Use English throughout the repository, including documentation, comments, interface text, sample data, filenames, and graphics. Save text as UTF-8. Preserve sections 01–05, notes ①–⑤, the tentative interpretation in ②, and the empty body of ④. Use identifiers such as `P01-A-1` for task, variant, and round.

## Testing and Review

Add `unittest` cases in `tests/test_*.py`. Cover the successful path, stale inputs, and recovery. No coverage threshold is enforced. For UI changes, run `tests/browser_board.py` or `tests/browser_diagram.py` with Playwright and Chromium. Separate synthetic events from real host evidence. Live probes consume model quota. Never grant trust, modify global settings, or overwrite existing skills.

## Commits and Pull Requests

The original project came without a Git history. Suggested subjects include `fix: reject stale worker reports`. Describe the affected requirements, link related issues, list checks and remaining limitations, and include screenshots for visual changes.
