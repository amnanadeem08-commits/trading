# Sprint-007 — Safe Environment Restoration and Python 3.14 Alignment

## Goal

Align local developer environment with the repository's declared Python 3.14 standard, restore an isolated virtual environment (`.venv`), and eliminate package dependency incompatibilities (Pydantic/pydantic-core).

## Scope

- Install Python 3.14.7 via Windows package manager (`winget`).
- Create an isolated project `.venv` with Python 3.14.
- Restore declared dependencies from `requirements.txt` / `pyproject.toml`.
- Resolve the Pydantic and pydantic-core version incompatibility cleanly.
- Verify environment, dependency, and configuration validation gates.

## Dependencies

- Windows package manager `winget`
- Repository `requirements.txt` and `pyproject.toml`

## Architecture Changes

None. Purely development environment and runtime alignment.

## Files Created

- `development/02_PHASES/phase_tios/sprints/Sprint-007_Environment_Maintenance/SPRINT.md`
- `development/02_PHASES/phase_tios/sprints/Sprint-007_Environment_Maintenance/TASK-MAINT-001.md`
- Local `.venv/`

## Files Modified

- `development/00_MASTER/NEXT_TASK.md`
- `development/00_MASTER/PROJECT_STATUS.md`
- `development/00_MASTER/TASK_INDEX.md`
- `development/02_PHASES/phase_tios/README.md`
- Derived status files via `sync_tios_status.py`

## Tests

- Python 3.14 interpreter verification
- `pip check` in `.venv`
- `python scripts/validate_dependencies.py`
- `python scripts/validate_environment.py`
- `python scripts/validate_configuration.py`
- `python scripts/validate_architecture.py`
- Smoke import of `main`, `dashboard`, `api.app`, `portfolio_sync`

## Validation

- Zero `pip check` errors
- Environment validation PASS
- Dependencies validation PASS
- Configuration validation PASS
- Architecture validation PASS (clean AST parse)
- TIOS validation PASS

## Acceptance Criteria

- [ ] Python 3.14.7 active in isolated `.venv`
- [ ] No global system package pollution
- [ ] Pydantic/pydantic-core import failure completely resolved
- [ ] All declared core and API dependencies load without ImportError
- [ ] TIOS status synchronized and validated

## Future Impact

Restores baseline health for all future sprints without destabilizing existing code.

## Completion Report

To be filed upon task completion as `COMPLETION_REPORT.md`.
