# Project 2: claims assistant for late trains

## Read when needed
- Full assignment, scoring, hand-in: docs/project-2-handout.md
- Tool reference and limits: docs/TOOLS.md
- Scope and scoring rulings: docs/SCOPE.md, docs/RULINGS.md

## Rules
- Only edit files in `team/`. Only `team/` is graded and zipped.
- Python 3.10, only packages in `packages.txt`. No network at grading time.
- All model calls go through `tools.llm`. Limits per request: 20 tool calls, 15 model calls.
- Run everything with `python3 -I` inside the venv.
- Test with: `python3 -I run_practice.py --system team/system.py`
- Never commit `P2_TOKEN`, `venv/`, or `data/trains.sqlite`.
- When building a new solution (commit), add an entry to `CHANGELOG.md` with the current date and a proposed name for the commit. Never commit without the user permission