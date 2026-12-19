# Repository Guidelines

## Project Structure

SWARM_IT coordinates multi-agent work in Codex. Read [SWARM_IT.md](SWARM_IT.md), [SWARM_IT_Notes.md](SWARM_IT_Notes.md), and [设计稿.png](设计稿.png) before changing behavior. Trace diagram decisions by label because the section numbers differ.

- `skills/swarm-it/` is the installable package. `SKILL.md` and `references/` guide model decisions. `assets/plan.four.json` shows four independent approaches. Assign more workers when useful.
- `scripts/swarm.py` inside the package exposes the CLI. `scripts/swarm_it/` contains the state machine, storage, hooks, and loopback dashboard in `web/`.
- `install.py` installs per project. `install_user.py` targets an explicit Codex home. `tools/` holds probes, evidence checks, and packaging. `tests/` contains regression and browser tests. `docs/` records decisions, host research, and reviewed evidence.

## Development Commands

Run from the root with Python 3.11+ and PowerShell 7.

- `python -I -S -B install_user.py --home <absolute-test-home>` previews a user installation. Keep tests in disposable profiles.
- `python -B install.py --root <project>` previews installation. Use a disposable directory for experiments.
- `python -B skills/swarm-it/scripts/swarm.py --help` lists commands. [GUIDE.md](GUIDE.md) shows how to start and stop a local board.
- `python -B -X utf8 -m unittest discover -s tests -v` runs the standard-library suite.
- `python -B tools/verify_evidence.py` checks recorded outcomes without running archived code.
- `python -B tools/package.py` builds the local ZIP. Recheck it with `--verify`.

## Style and Naming

Use four spaces and `snake_case` for Python, two spaces and `camelCase` for JavaScript. Run `ruff check .` and `ruff format --check .` when available. Keep documentation in UTF-8 Simplified Chinese. Preserve sections 01–05, notes ①–⑤, the tentative interpretation in ②, and empty ④. Use identifiers such as `P01-A-1` for task, variant, and round.

## Testing and Review

Add `unittest` cases in `tests/test_*.py`. Cover the successful path, stale inputs, and recovery. No coverage threshold is enforced. For UI changes, run `tests/browser_board.py` or `tests/browser_diagram.py` with Playwright and Chromium. Separate synthetic events from real host evidence. Live probes consume model quota. Never grant trust, modify global settings, or overwrite existing skills.

## Commits and Pull Requests

No Git history is available. Suggested subjects include `fix: reject stale worker reports`. Describe affected requirements, link related issues, list verification and remaining limitations, and include screenshots for visual changes.
