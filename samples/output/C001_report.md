# Advisory report: Sarah Chen (C001)

Generated 2026-10-15 14:30 UTC | run `20261015T213016-876344` | narrative: `rule_based`

| Status | Confidence | Risk score | Active anomalies | Human review |
|---|---|---|---|---|
| **SUCCESS** | 1.00 | 0/100 | 0 of 0 | not_required |

## Summary

Sarah Chen (moderate risk profile) has a risk score of 0/100 with 0 active anomalies. No unusual transactions, spending trends or portfolio risks were detected. First review on record for this client, so there is no earlier run to compare against. First priority: Keep the current allocation and rebalance at the next scheduled review.

## Changes since last review

- First review on record for this client, so there is no earlier run to compare against.

## Recommendations

1. **[LOW] Keep the current allocation and rebalance at the next scheduled review.**  
   No concentration, drawdown or allocation issues: the largest position (VTI) is 29.0% and equities plus crypto are 50.2% of the portfolio. _(confidence 0.80)_
2. **[LOW] Confirm progress toward the client's goal: Buy a family home within 5 years.**  
   Goal recorded in the CRM; progress should be reviewed at every meeting. _(confidence 0.75)_
3. **[LOW] Maintain the 51.9% savings rate and direct surplus cash flow to long-term investments.**  
   Average monthly income USD 9,500.00 vs spending USD 4,573.69. _(confidence 0.75)_

## Risk score breakdown

| Component | Points | Max | Reason |
|---|---|---|---|
| transaction_behaviour | 0 | 35 | no active anomalies |
| portfolio_risk | 0 | 30 | no active anomalies |
| liquidity_and_cashflow | 0 | 25 | no active anomalies |
| data_and_compliance_gaps | 0 | 10 | risk tolerance known and KYC verified |
| **total** | **0** | 100 | |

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
- risk_tolerance: moderate
- risk_tolerance_source: crm
- kyc_status: verified
- goals: ['Buy a family home within 5 years', 'Retire at 60']
- investment_horizon_years: 25
- relationship_manager: Alicia Gomez
- last_contact_date: 2026-08-14

## Human review

- Required: False; outcome: **not_required**

## Data quality

- Transactions valid: 99/99; holdings valid: 7/7; CRM: ok; market data: ok

## Execution trace

| Step | Agent | Status | Attempts | Duration (ms) | Note |
|---|---|---|---|---|---|
| fetch_data | data_fetcher | success | 1 | 5.5 |  |
| analyze | analyzer | success | 1 | 6.2 |  |
| human_checkpoint | hitl | success | 1 | 0.1 |  |
| advise | advisor | success | 1 | 1.2 |  |
| persist_memory | long_term_memory | success | 1 | 1.8 |  |

Log file: `logs/run_20261015T213016-876344.jsonl`
