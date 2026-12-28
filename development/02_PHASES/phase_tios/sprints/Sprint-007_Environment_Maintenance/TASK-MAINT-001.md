# TASK-MAINT-001 — Safe Environment Restoration and Python 3.14 Alignment

## Sprint

Sprint-007 — Safe Environment Restoration and Python 3.14 Alignment

## Goal

Align the local developer environment with the repository's declared Python 3.14 standard, establish an isolated `.venv`, and eliminate dependency conflicts preventing execution and validation gates.

## Scope

- Install Python 3.14.7 via Windows package manager (`winget`) without removing Python 3.11.
- Create an isolated project virtual environment (`.venv`) using Python 3.14.
- Install declared requirements from `requirements.txt` and `pyproject.toml` into `.venv`.
- Resolve the Pydantic and pydantic-core incompatibility using compatible version resolution.
- Run minimal targeted validation gates to confirm environment recovery.

## Out of Scope

- Changing application feature code, indicators, formulas, or order logic.
- Enabling live broker order execution.
- Modifying historical completed sprint reports or certification files.
- Running the full 1,800+ test suite when targeted checks are sufficient.
- Printing or exposing secrets or `.env` contents.

## Dependencies

- Host Windows package manager `winget`
- Repository `requirements.txt` and `pyproject.toml`

## Architecture Impact

None. Runtime environment and tooling consistency only.

## Implementation Notes

- Use package ID `Python.Python.3.14` version 3.14.7.
- Create `.venv` locally: `py -3.14 -m venv .venv`.
- Activate `.venv` for all dependency installations and validations.
- Never install packages into global Python.

## Files Expected

- `development/02_PHASES/phase_tios/sprints/Sprint-007_Environment_Maintenance/TASK-MAINT-001.md`
- `development/00_MASTER/NEXT_TASK.md`
- `development/00_MASTER/TASK_INDEX.md`
- `.venv/`

## Tests Required

- `.venv\Scripts\python --version` (verifies Python 3.14)
- `.venv\Scripts\python -m pip check` (verifies 0 dependency conflicts)
- `.venv\Scripts\python scripts/validate_dependencies.py`
- `.venv\Scripts\python scripts/validate_environment.py`
- `.venv\Scripts\python scripts/validate_configuration.py`
- `.venv\Scripts\python scripts/validate_architecture.py`
- Smoke import of `main`, `dashboard`, `api.app`, and `portfolio_sync`

## Validation Gates

- Environment validation gate (Python >= 3.14)
- Dependencies validation gate
- Configuration validation gate
- Architecture AST validation gate
- TIOS status and integrity sync

## Acceptance Criteria

- [x] Python 3.14.7 active in isolated `.venv`
- [x] Dependency consistency verified via `pip check` (0 conflicts)
- [x] `validate_environment.py` passes
- [x] `validate_dependencies.py` passes
- [x] `validate_configuration.py` passes
- [x] `validate_architecture.py` AST parse passes
- [x] Smoke imports for FastAPI, Streamlit, and Core succeed
- [x] TIOS status synchronized with zero errors

## Status

done

## Completion Notes

Completed on 2026-10-18. All acceptance criteria satisfied.

### Execution Log & Commands

| Step | Command | Exit Code | Result |
|---|---|---|---|
| User-Space Python Install | `winget install --id Python.Python.3.14 --version 3.14.7 --source winget --scope user --override "/passive InstallAllUsers=0 Include_launcher=0 Shortcuts=1"` | 0 | Installed Python 3.14.7 into `AppData\Local\Programs\Python\Python314` without elevation. |
| Interpreter Discovery | `py --list` & `py -3.14 -c "import sys; print(sys.version)"` | 0 | Discovered `Python 3.14 (64-bit)` default; preserved host `Python 3.11`. |
| Virtual Environment | `py -3.14 -m venv .venv` | 0 | Created isolated `.venv` with Python 3.14.7 at `D:\trading\.venv\Scripts\python.exe`. |
| Core & Dev Dependencies | `.\.venv\Scripts\python.exe -m pip install -e ".[dev]"` | 0 | Built `trading-platform==0.1.0`, installed matching `pydantic==2.14.1` and `pydantic-core==2.50.1`. |
| Application Requirements | `.\.venv\Scripts\python.exe -m pip install -r requirements.txt` | 0 | Installed `fastapi`, `streamlit`, `ccxt`, `yfinance`, `anthropic`, `pandas`, `openpyxl`, `plotly`. |
| Dependency Check | `.\.venv\Scripts\python.exe -m pip check` | 0 | `No broken requirements found.` (0 conflicts). |
| Environment Gate | `.\.venv\Scripts\python.exe scripts/validate_environment.py` | 0 | `[PASS]` `python_version: Python 3.14.7 (ok)`, `[PASS]` `env_example`. |
| Dependencies Gate | `.\.venv\Scripts\python.exe scripts/validate_dependencies.py` | 0 | `[PASS]` on all 5 dependency checks. |
| Configuration Gate | `.\.venv\Scripts\python.exe scripts/validate_configuration.py` | 0 | `[PASS]` on all 4 configuration checks. |
| Architecture Gate | `.\.venv\Scripts\python.exe scripts/validate_architecture.py` | 0 | `Files scanned: 850, Violations: 0, PASS`. |
| Import Boundary Gate | `.\.venv\Scripts\lint-imports` | 0 | `Contracts: 33 kept, 0 broken.` |
| Smoke Imports | `.\.venv\Scripts\python.exe -c "import main; import dashboard; import api.app; ..."` | 0 | `ALL SMOKE IMPORTS SUCCEEDED`. |
| Portfolio Regression Suite | `.\.venv\Scripts\python.exe -m pytest tests/portfolio_sync/ -q` | 0 | `54 passed in 11.02s`. |
| API Route Regression Suite | `.\.venv\Scripts\python.exe -m pytest tests/api/test_api_routes.py -q` | 0 | `9 passed in 7.69s`. |
| Config Unit Regression Suite | `.\.venv\Scripts\python.exe -m pytest tests/unit/test_config_settings.py -q` | 0 | `14 passed in 0.52s`. |
| Scanner Integration Suite | `.\.venv\Scripts\python.exe -m pytest tests/integration/test_portfolio_scanner_integration.py -q` | 0 | `1 passed in 6.94s`. |

### Files Changed

- `development/02_PHASES/phase_tios/sprints/Sprint-007_Environment_Maintenance/SPRINT.md` (created)
- `development/02_PHASES/phase_tios/sprints/Sprint-007_Environment_Maintenance/TASK-MAINT-001.md` (created/updated)
- `development/02_PHASES/phase_tios/sprints/Sprint-007_Environment_Maintenance/COMPLETION_REPORT.md` (created)
- `development/02_PHASES/phase_tios/README.md` (modified)
- `development/00_MASTER/NEXT_TASK.md` (modified)
- `development/00_MASTER/PROJECT_STATUS.md` (modified)
- `development/00_MASTER/TASK_INDEX.md` (modified)
- `development/10_STATUS/CURRENT.md` (regenerated via sync)
- `development/10_STATUS/NEXT_TASK.md` (regenerated via sync)
- `api/app.py`, `api/runtime.py`, `api/snapshot_cache.py`, `connectors/psx_connector.py`, `core/llm_analyzer.py`, `main.py`, `tests/api/test_snapshot_cache.py`, `tests/test_llm_analyzer.py` (stripped UTF-8 BOM, zero code changes)
- `.venv/` (created, excluded from Git via `.gitignore`)

### Remaining Blockers

None. The environment is fully operational and aligned with the project's Python 3.14 architecture.


