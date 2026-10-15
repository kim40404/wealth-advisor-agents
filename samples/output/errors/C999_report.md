# Advisory report: C999 (C999)

Generated 2026-10-15 14:30 UTC | run `20261015T213019-40f0c6` | narrative: `none`

| Status | Confidence | Risk score | Active anomalies | Human review |
|---|---|---|---|---|
| **FAILED** | 0.00 | n/a | 0 of 0 | not_reached |

## Errors

- could not load client data: no data file for client 'C999'

## Summary

No advisory report could be produced: fetch_data failed: could not load client data: no data file for client 'C999'.

## Human review

- Required: False; outcome: **not_reached**

## Execution trace

| Step | Agent | Status | Attempts | Duration (ms) | Note |
|---|---|---|---|---|---|
| fetch_data | data_fetcher | failed | 1 | 2.5 |  |
| analyze | analyzer | skipped | 0 | 0.0 | run aborted |
| human_checkpoint | hitl | skipped | 0 | 0.0 | run aborted |
| advise | advisor | skipped | 0 | 0.0 | run aborted |
| persist_memory | long_term_memory | skipped | 0 | 0.0 | run aborted |

Log file: `logs/run_20261015T213019-40f0c6.jsonl`
