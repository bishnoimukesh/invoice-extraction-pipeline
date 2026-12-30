| Model | Invoices | Fields correct | Invoices fully correct (95% interval) | Failed | Cost per invoice | p95 time |
| --- | --- | --- | --- | --- | --- | --- |
| open_qwen3-vl_2b-instruct | 196 | 82.8% | 73.5% (66.9% to 79.2%) | 1 | $0.0000 | 81.53s |
| open_qwen3-vl_4b-instruct | 196 | 89.7% | 80.6% (74.5% to 85.5%) | 0 | $0.0000 | 125.40s |

| Field | open_qwen3-vl_2b-instruct | open_qwen3-vl_4b-instruct |
| --- | --- | --- |
| invoice_number | - | - |
| issue_date | - | - |
| due_date | - | - |
| vendor_name | - | - |
| buyer_name | - | - |
| currency | - | - |
| subtotal | 91.6% | 95.4% |
| tax | 70.2% | 82.1% |
| total | 82.4% | 89.1% |
