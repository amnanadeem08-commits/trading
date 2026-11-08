# Project Status

**Last updated:** 2026-11-09
**Control system:** TIOS

## Snapshot

| Field | Value |
|-------|--------|
| Product | Khaldun Trade |
| Current version (platform baseline) | Foundation + Phase 2 ML + Signal Engine V1.0 + Paper Trading V1.2 + Backtesting V1 + Prediction Validation foundation |
| Product version target | V1.6 Winning Trader Strategy Engine foundation |
| Current sprint | Sprint-013 — WTSE Candle Feed Integration & Strategy Performance Attribution |
| Current task | TASK-WTSE-008 |
| Task status | in_progress |
| Previous task | TASK-WTSE-007 (**complete**) |
| Current milestone | WTSE Live Candle Adapter Wire-Up & Multi-Strategy Forward Performance Attribution (TASK-WTSE-008) |
| Coverage gate | ≥ 88% |
| Broker automation | Disabled |
| Signal Engine | V1.0 path **accepted** |
| Paper Trading | V1.2 path **accepted**; Production Wire-Up, Integrity, & WTSE Forward Execution **delivered** (TASK-PAPER-008, TASK-PAPER-010, TASK-WTSE-006) |
| Backtesting | V1 path **accepted** |
| Prediction Validation | Foundation + Auto-Logging + Durable Storage/Evaluation + Production Auto-Logging Wire-Up **delivered** (VALIDATION-001, VALIDATION-002, VALIDATION-003, VALIDATION-004) |
| Strategy Builder foundation | 100% (STRATEGY-001 complete) |
| Portfolio Analytics foundation | 100% (PORTFOLIO-001 complete) |
| Signal universe | 20 crypto + 20 PSX + all PMEX instruments (`signal_universe.yaml`) |

## Progress (Roadmap View)

| Area | Completed % | Notes |
|------|-------------|-------|
| Signal Engine V1.0 implementation | 100% | SIG-001…008 done |
| Paper Trading V1.2 + Production Wire-Up | 100% | PAPER-001…010 done; V1.2 accepted; WTSE-006 delivered |
| Backtesting V1 | 100% | BACKTEST-001…003 done; V1 accepted; WTSE-005 delivered |
| Prediction Validation foundation | 100% | VALIDATION-001, VALIDATION-002, 003, 004 done |
| Broker | disabled | V1.5 gated |

## Next Sprint / Task

**Platform idle awaiting next task authorization** — see [`NEXT_TASK.md`](NEXT_TASK.md).

## Sync Rule

```bash
python scripts/sync_tios_status.py
python scripts/validate_tios.py
```
