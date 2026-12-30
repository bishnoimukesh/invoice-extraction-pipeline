| Model | Invoices | Fields correct | Invoices fully correct (95% interval) | Failed | Cost per invoice | p95 time |
| --- | --- | --- | --- | --- | --- | --- |
| open_qwen3-vl_2b-instruct | 200 | 99.2% | 93.5% (89.2% to 96.2%) | 0 | $0.0000 | 79.27s |
| open_qwen3-vl_4b-instruct | 200 | 99.0% | 92.5% (88.0% to 95.4%) | 0 | $0.0000 | 132.34s |

| Field | open_qwen3-vl_2b-instruct | open_qwen3-vl_4b-instruct |
| --- | --- | --- |
| invoice_number | 99.4% | 100.0% |
| issue_date | 99.0% | 99.5% |
| due_date | 100.0% | 100.0% |
| vendor_name | 100.0% | 98.9% |
| buyer_name | 96.0% | 96.5% |
| currency | 100.0% | 100.0% |
| subtotal | 100.0% | 100.0% |
| tax | 100.0% | 100.0% |
| total | 98.9% | 97.2% |
