# Design notes

## The problem

A model can read most invoices well, but it does not say reliably when it is wrong. A wrong total that
nobody checks costs more than a review. So the question here is not only "how accurate is the model?"
but "which answers can skip a person, and how do we know?"

## How it works

```mermaid
flowchart LR
  U[Upload] --> Q[(Postgres: file record and job)]
  Q --> W[Worker]
  W --> A[Model 1 reads]
  W --> B[Model 2 reads]
  W --> O[Text recognition]
  A & B & O --> E[Evidence for each value]
  E --> C{Confidence above the threshold?}
  C -- every field --> D[Approved]
  C -- any doubt, or random check --> P[Person reviews]
  P --> X[Export]
  D --> X
  P --> L[Labels for the next version]
```

## Decisions

**Evidence instead of the model's opinion.** Asking a model how sure it is gives a number that nothing
backs up. Each value is instead compared with things the model does not control: separate text
recognition of the page, a second model's answer, nearby labels, and arithmetic. A logistic regression
with ten inputs turns this into a chance. It is small enough to train on 199 receipts and to read by eye.

**The threshold is a promise about accuracy.** It is the lowest score at which the accuracy of
approved values is 95% certain to reach the target on development data. If no score meets the
target, nothing is approved.

**The confidence model refuses what it does not know.** It is ignored for any other pair of models, and
it never approves a field that was missing from its training data.

**A person sees 5% of the approved invoices.** Confident mistakes would otherwise stay invisible.

**Postgres is the queue.** The document and its job are saved in one transaction, so a crash cannot
leave one without the other. There is one system to run instead of two. A separate queue would be worth
it at far higher volume, but reading a page takes seconds, so the queue is not the limit.

**Leases with tokens.** A worker that stalls and wakes up later could overwrite a newer result. Each
claim has a new token, and only the current one can save.

**Corrections do not replace the machine's answer.** Both are kept. That shows how often people
change values, and gives labelled data. Values that nobody confirmed are left out of the labels.

**Two requests: header, then line items.** A long table cannot spoil the header, and either prompt can
be changed and measured alone.

## What was tried and rejected

| Idea | What happened |
| --- | --- |
| Trust a value because its text is on the page | No threshold met the target. The wrong amount is usually on the page too. |
| Trust item tables that add up | Only 61 of 81 were right in every detail. |
| Trust item tables that two models agree on | 56 of 62 were right in every detail. The amounts were right in all 62. |
| Judge arithmetic on FATURA | Its amounts are random, so correct values do not add up. |

## Limits

- The confidence result covers three amounts on Indonesian receipts, not full invoices. Another kind of
  document needs its own labels, and a new threshold.
- 298 approved values support "99.0% measured", not "99% guaranteed".
- Without a graphics card, a page takes one to three minutes for both models.
- There is no login. It is meant for one computer or a private network.

## Next steps

1. Label real invoices for all nine fields, and train the confidence model on them.
2. Use the corrections from reviews to retrain it, with a test set that never changes.
3. Add a login and separate access for each customer before any shared use.
