| Model | Invoices | Fields correct | Invoices fully correct (95% interval) | Failed | Cost per invoice | p95 time |
| --- | --- | --- | --- | --- | --- | --- |
| open_qwen3-vl_2b-instruct | 199 | 82.5% | 73.4% (66.8% to 79.0%) | 0 | $0.0000 | 102.84s |
| open_qwen3-vl_4b-instruct | 199 | 87.1% | 78.9% (72.7% to 84.0%) | 0 | $0.0000 | 125.90s |

| Field | open_qwen3-vl_2b-instruct | open_qwen3-vl_4b-instruct |
| --- | --- | --- |
| invoice_number | - | - |
| issue_date | - | - |
| due_date | - | - |
| vendor_name | - | - |
| buyer_name | - | - |
| currency | - | - |
| subtotal | 88.6% | 92.1% |
| tax | 78.0% | 79.3% |
| total | 80.0% | 86.7% |
