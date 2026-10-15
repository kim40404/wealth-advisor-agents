# Advisory report: Sarah Chen (C001)

Generated 2026-10-15 14:30 UTC | run `20261015T213018-6f75a6` | narrative: `rule_based`

| Status | Confidence | Risk score | Active anomalies | Human review |
|---|---|---|---|---|
| **PARTIAL** | 0.80 | 10/100 | 0 of 0 | not_required |

## Summary

Sarah Chen (unknown risk profile) has a risk score of 10/100 with 0 active anomalies. No unusual transactions, spending trends or portfolio risks were detected. Risk score rose from 0 to 10 since the review on 2026-10-15. 0 new and 0 recurring anomalies; 0 resolved since then. First priority: Complete the client's CRM profile (risk tolerance, goals, KYC) before acting on suitability-sensitive advice.

Confidence was lowered because:

- -0.20: CRM unavailable after 3 attempt(s): CRM API returned 503 Service Unavailable (simulated)

## Changes since last review

- Risk score rose from 0 to 10 since the review on 2026-10-15.
- 0 new and 0 recurring anomalies; 0 resolved since then.

## Recommendations

1. **[HIGH] Complete the client's CRM profile (risk tolerance, goals, KYC) before acting on suitability-sensitive advice.**  
   No CRM profile was available, so the portfolio could not be checked against a confirmed risk tolerance. _(confidence 0.76)_
2. **[LOW] Keep the current allocation and rebalance at the next scheduled review.**  
   No concentration, drawdown or allocation issues: the largest position (VTI) is 29.0% and equities plus crypto are 50.2% of the portfolio. _(confidence 0.64)_
3. **[LOW] Maintain the 51.9% savings rate and direct surplus cash flow to long-term investments.**  
   Average monthly income USD 9,500.00 vs spending USD 4,573.69. _(confidence 0.60)_

## Risk score breakdown

| Component | Points | Max | Reason |
|---|---|---|---|
| transaction_behaviour | 0 | 35 | no active anomalies |
| portfolio_risk | 0 | 30 | no active anomalies |
| liquidity_and_cashflow | 0 | 25 | no active anomalies |
| data_and_compliance_gaps | 10 | 10 | risk tolerance unknown, KYC status 'unknown' |
| **total** | **10** | 100 | |

## Key metrics

- Portfolio value: USD 214,000.00; unrealised return on cost 8.1% (benchmark: Moderate model (60/35/5), 1y return 8.4%)
- Allocation: equity 50.2%, bond 30.8%, cash 18.9%
- Largest position: VTI 29.0%; HHI 1908; equities + crypto 50.2%
- Income USD 9,500.00/month (declared); spending USD 4,573.69/month; savings rate 51.9%
- Cash buffer: 8.9 months (USD 40,500.00)

| Month | Income | Spending | Invested | Other outflows | Net |
|---|---|---|---|---|---|
| 2026-07 | 9,500.00 | 4,469.52 | 1,000.00 | 0.00 | 4,030.48 |
| 2026-08 | 9,500.00 | 4,625.23 | 1,000.00 | 0.00 | 3,874.77 |
| 2026-09 | 9,500.00 | 4,626.33 | 1,000.00 | 0.00 | 3,873.67 |

## Client profile

- name: Sarah Chen
- currency: USD
- declared_monthly_income: 9500.0
- risk_tolerance: unknown
- risk_tolerance_source: default
- kyc_status: unknown
- goals: []
- investment_horizon_years: None
- relationship_manager: None
- last_contact_date: None

## Human review

- Required: False; outcome: **not_required**

## Data quality

- Transactions valid: 99/99; holdings valid: 7/7; CRM: unavailable; market data: ok
- crm: CRM unavailable after 3 attempt(s): CRM API returned 503 Service Unavailable (simulated); using a default profile (risk_tolerance=unknown)

## Execution trace

| Step | Agent | Status | Attempts | Duration (ms) | Note |
|---|---|---|---|---|---|
| fetch_data | data_fetcher | partial | 1 | 457.5 |  |
| analyze | analyzer | success | 1 | 5.2 |  |
| human_checkpoint | hitl | success | 1 | 0.5 |  |
| advise | advisor | success | 1 | 0.6 |  |
| persist_memory | long_term_memory | success | 1 | 2.8 |  |

Log file: `logs/run_20261015T213018-6f75a6.jsonl`
