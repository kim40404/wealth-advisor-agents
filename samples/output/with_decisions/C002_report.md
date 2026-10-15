# Advisory report: Marcus Webb (C002)

Generated 2026-10-15 14:30 UTC | run `20261015T213016-50541c` | narrative: `rule_based`

| Status | Confidence | Risk score | Active anomalies | Human review |
|---|---|---|---|---|
| **SUCCESS** | 1.00 | 71/100 | 11 of 13 | modified |

## Summary

Marcus Webb (conservative risk profile) has a risk score of 71/100 with 11 active anomalies, 5 of them high or critical. Most significant: USD 18,500.00 transfer to Apex Global Holdings Ltd on 2026-09-21 02:14 equals 154% of monthly income (USD 12,000.00); threshold is 50%. Risk score unchanged at 71 since the review on 2026-10-15. 0 new and 13 recurring anomalies; 0 resolved since then. First priority: Contact the client to verify 2 unusual outgoing payment(s), starting with USD 18,500.00 to Apex Global Holdings Ltd on 2026-09-21; escalate to compliance if the client does not recognise them.

## Changes since last review

- Risk score unchanged at 71 since the review on 2026-10-15.
- 0 new and 13 recurring anomalies; 0 resolved since then.

## Recommendations

1. **[URGENT] Contact the client to verify 2 unusual outgoing payment(s), starting with USD 18,500.00 to Apex Global Holdings Ltd on 2026-09-21; escalate to compliance if the client does not recognise them.**  
   First-ever payment to Kestrel Consulting GmbH: USD 3,200.00 transfer on 2026-08-27 11:20; this counterparty does not appear anywhere in the earlier history. First-ever payment to Apex Global Holdings Ltd: USD 18,500.00 transfer on 2026-09-21 02:14; this counterparty does not appear anywhere in the earlier history. (+3 related signal(s).) _(confidence 0.90; linked: `new_counterparty_transfer:C002-T0067`, `new_counterparty_transfer:C002-T0108`, `large_transaction:C002-T0108`, `cross_border_transfer:C002-T0067`, `unusual_hour:C002-T0108`)_
2. **[HIGH] Reduce the NVDA position from 45.0% to below 40% of the portfolio, phasing sales over 3-6 months to manage tax impact.**  
   NVDA (NVIDIA Corp.) is 45.0% of the portfolio (USD 252,000.00), above the 40% single-position limit. _(confidence 0.90; linked: `concentration:NVDA`)_
3. **[HIGH] Rebalance toward a conservative allocation (equities and crypto now 76.1% vs a 60% ceiling), or re-confirm the client's risk tolerance and record it in the CRM.**  
   Equities and crypto make up 76.1% of the portfolio, above the 60% ceiling for a conservative risk profile. _(confidence 0.90; linked: `allocation_mismatch:conservative`)_
4. **[MEDIUM] Review flagged card activity with the client: check the 6 rapid card payments on 2026-09-12 for card compromise and consider reissuing the card; confirm the USD 780.00 dining payment at Le Bernardin.**  
   6 card payments totalling USD 93.94 within 36 minutes on 2026-09-12 (QuickMart Online, GiftCardHub, AppStore, StreamPlus, GameVault); rapid repeated small charges can indicate card testing or a compromised card. USD 780.00 dining payment to Le Bernardin on 2026-09-05 21:10 is 28.4 standard deviations above the client's usual dining spend (mean USD 67.29). _(confidence 0.85; linked: `velocity_burst:C002-T0088`, `zscore_outlier:C002-T0079`)_
5. **[MEDIUM] Review the investment case for TSLA (down 28.0%) and decide whether to hold, trim or harvest the tax loss.**  
   TSLA is down 28.0% from its peak (USD 100,000.00 to USD 72,000.00). _(confidence 0.80; linked: `holding_drawdown:TSLA`)_
6. **[MEDIUM] Review the monthly budget with the client: spending rose 39.8% in 2026-09, led by dining, shopping, health.**  
   Spending rose 40% month over month (USD 5,586.34 in 2026-08 to USD 7,809.86 in 2026-09), driven mainly by dining (+USD 866.90), shopping (+USD 665.71), health (+USD 560.00). _(confidence 0.80; linked: `spending_trend:2026-09`)_

## Risk score breakdown

| Component | Points | Max | Reason |
|---|---|---|---|
| transaction_behaviour | 35 | 35 | 7 active anomalies (1 critical, 2 high, 3 medium, 1 low) = 63 points, capped at 35 |
| portfolio_risk | 30 | 30 | 3 active anomalies (2 high, 1 medium) = 30 points |
| liquidity_and_cashflow | 6 | 25 | 1 active anomaly (1 medium) = 6 points |
| data_and_compliance_gaps | 0 | 10 | risk tolerance known and KYC verified |
| **total** | **71** | 100 | |

## Anomalies

| Severity | Type | Status | Explanation | Method |
|---|---|---|---|---|
| CRITICAL | `large_transaction:C002-T0108` | recurring (seen 1x) | USD 18,500.00 transfer to Apex Global Holdings Ltd on 2026-09-21 02:14 equals 154% of monthly income (USD 12,000.00); threshold is 50%. | single debit > 50% of monthly income |
| HIGH | `allocation_mismatch:conservative` | recurring (seen 1x) | Equities and crypto make up 76.1% of the portfolio, above the 60% ceiling for a conservative risk profile. | equity + crypto share above the ceiling for the CRM risk tolerance (60%) |
| HIGH | `concentration:NVDA` | recurring (seen 1x) | NVDA (NVIDIA Corp.) is 45.0% of the portfolio (USD 252,000.00), above the 40% single-position limit. | single non-diversified holding > 40% of portfolio |
| HIGH | `new_counterparty_transfer:C002-T0067` | recurring (seen 1x) | First-ever payment to Kestrel Consulting GmbH: USD 3,200.00 transfer on 2026-08-27 11:20; this counterparty does not appear anywhere in the earlier history. | transfer >= USD 2,000.00 to a counterparty unseen in prior history (after a 30-day baseline) |
| HIGH | `new_counterparty_transfer:C002-T0108` | recurring (seen 1x) | First-ever payment to Apex Global Holdings Ltd: USD 18,500.00 transfer on 2026-09-21 02:14; this counterparty does not appear anywhere in the earlier history. | transfer >= USD 2,000.00 to a counterparty unseen in prior history (after a 30-day baseline) |
| MEDIUM | `cross_border_transfer:C002-T0067` | recurring (seen 1x) | USD 3,200.00 transfer to Kestrel Consulting GmbH (DE) on 2026-08-27 11:20 was instructed in EUR. | transfer in a foreign currency or to a high-risk jurisdiction |
| MEDIUM | `holding_drawdown:TSLA` | recurring (seen 1x) | TSLA is down 28.0% from its peak (USD 100,000.00 to USD 72,000.00). | holding drawdown from peak (or cost) > 20% |
| MEDIUM | `spending_trend:2026-09` | recurring (seen 1x) | Spending rose 40% month over month (USD 5,586.34 in 2026-08 to USD 7,809.86 in 2026-09), driven mainly by dining (+USD 866.90), shopping (+USD 665.71), health (+USD 560.00). | month-over-month spending increase > 30% |
| MEDIUM | `unusual_hour:C002-T0108` | recurring (seen 1x) | USD 18,500.00 transfer to Apex Global Holdings Ltd at 02:14 on 2026-09-21, outside normal activity hours. | debit >= USD 100.00 between 00:00 and 05:00 |
| MEDIUM | `velocity_burst:C002-T0088` | recurring (seen 1x) | 6 card payments totalling USD 93.94 within 36 minutes on 2026-09-12 (QuickMart Online, GiftCardHub, AppStore, StreamPlus, GameVault); rapid repeated small charges can indicate card testing or a compromised card. | >= 4 card payments within 60 minutes |
| LOW (was high) | `zscore_outlier:C002-T0079` | recurring (seen 1x); severity set to low by Jordan Patel (Relationship Manager): Same anniversary dinner; keep on record at low severity. | USD 780.00 dining payment to Le Bernardin on 2026-09-05 21:10 is 28.4 standard deviations above the client's usual dining spend (mean USD 67.29). | per-category leave-one-out z-score > 3 |
| MEDIUM | `duplicate_transaction:C002-T0057` | recurring (seen 1x); dismissed by Jordan Patel (Relationship Manager): Client confirmed two separate fuel purchases (two cars filled up). | Two identical USD 64.20 charges at Shell 4 minutes apart (2026-08-19 18:42 and 18:46); likely a duplicate charge. | same amount and merchant within 10 minutes |
| MEDIUM | `iqr_outlier:C002-T0079` | recurring (seen 1x); dismissed by Jordan Patel (Relationship Manager): Anniversary dinner; the client mentioned it in advance. | Card payment of USD 780.00 at Le Bernardin on 2026-09-05 21:10 is above the upper fence of USD 254.89 for card spending (Q3 + 3 x IQR). | IQR outlier on card amounts (> Q3 + 3 x IQR) |

## Key metrics

- Portfolio value: USD 560,000.00; unrealised return on cost 40.0% (benchmark: Conservative model (35/55/10), 1y return 6.2%)
- Allocation: equity 69.3%, cash 14.6%, bond 9.3%, crypto 6.8%
- Largest position: NVDA 45.0%; HHI 2668; equities + crypto 76.1%
- Income USD 12,000.00/month (declared); spending USD 6,237.21/month; savings rate -12.3%
- Cash buffer: 13.1 months (USD 82,000.00)

| Month | Income | Spending | Invested | Other outflows | Net |
|---|---|---|---|---|---|
| 2026-07 | 12,000.00 | 5,315.42 | 1,500.00 | 0.00 | 5,184.58 |
| 2026-08 | 12,000.00 | 5,586.34 | 1,500.00 | 3,200.00 | 1,713.66 |
| 2026-09 | 12,000.00 | 7,809.86 | 1,500.00 | 18,500.00 | -15,809.86 |

## Client profile

- name: Marcus Webb
- currency: USD
- declared_monthly_income: 12000.0
- risk_tolerance: conservative
- risk_tolerance_source: crm
- kyc_status: verified
- goals: ['Retirement income from 2030', 'Preserve capital']
- investment_horizon_years: 4
- relationship_manager: Jordan Patel
- last_contact_date: 2026-03-02

## Human review

- Required: True; outcome: **modified**
- Triggered by: 6 high/critical anomalies; risk score 71 >= threshold 60
- Reviewer: Jordan Patel (Relationship Manager) (file mode) at 2026-10-15 14:30 UTC
- Dismissed duplicate_transaction:C002-T0057 as a false positive (Client confirmed two separate fuel purchases (two cars filled up).)
- Dismissed iqr_outlier:C002-T0079 as a false positive (Anniversary dinner; the client mentioned it in advance.)
- Severity of zscore_outlier:C002-T0079: high -> low (Same anniversary dinner; keep on record at low severity.)
- Risk score after review: 71 -> 71

## Data quality

- Transactions valid: 117/117; holdings valid: 6/6; CRM: ok; market data: ok

## Execution trace

| Step | Agent | Status | Attempts | Duration (ms) | Note |
|---|---|---|---|---|---|
| fetch_data | data_fetcher | success | 1 | 4.4 |  |
| analyze | analyzer | success | 1 | 6.6 |  |
| human_checkpoint | hitl | success | 1 | 0.6 |  |
| analyze | analyzer | success | 1 | 7.2 | re-run after human_checkpoint |
| advise | advisor | success | 1 | 1.4 |  |
| persist_memory | long_term_memory | success | 1 | 2.2 |  |

Log file: `logs/run_20261015T213016-50541c.jsonl`
