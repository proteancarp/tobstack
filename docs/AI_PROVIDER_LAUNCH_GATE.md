# AI provider launch gate (Requirement 8.19)

`AI_PROSECUTOR_ENABLED` must stay `false` in every environment until the project owner has approved a written assessment of the chosen AI provider that covers the checklist below. This is a launch gate, not a design decision. With the flag off, or without per-session AI_Consent, the prosecutor returns scripted fallback challenges and sends nothing anywhere.

## Current state

- No AI provider is selected.
- No provider adapter exists. `backend/app/prosecutor/adapter.py` defines only the provider-neutral `AIAdapter` protocol (`async generate(context, timeout_s)`), and `get_adapter(settings)` returns no real adapter.
- A provider integration must be a class that implements `AIAdapter`. Its output must pass the response validator in the prosecutor service (strict schema, question ending in `?`, evidence refs present in the context, no SQL-like content, no foreign figures, no figure equal to the held Reconciliation or Discrepancy, no correctness verdicts). Any failure falls back to a scripted challenge.

## Assessment checklist

Record the answers, with sources, in a document the owner signs off on.

- [ ] **Training use.** Does the provider train on submitted content? Is a contractual no-training guarantee available and enabled?
- [ ] **Retention period.** How long are prompts and responses retained, per the provider's terms?
- [ ] **Zero-retention options.** Is a zero-data-retention mode available and feasible?
- [ ] **Region.** Where is data processed and stored? Does that meet data-residency expectations?
- [ ] **Sub-processors.** Which named sub-processors receive the data, and what are their policies?
- [ ] **Deletion.** Is there a documented, exercisable deletion mechanism, and what is its turnaround?
- [ ] **Security certifications.** Does the provider hold relevant certifications (for example SOC 2 Type II, ISO 27001) covering the service tier actually used?
- [ ] **Output review.** Has the owner reviewed sampled challenges against the residual-risk list in the design (a validated question can still hint at the cause)?

## Data that would be sent (Requirements 8.8, 8.9)

Only for the Reasoning_Node the learner asks to be challenged, and only with AI_Consent:

- the hypothesis (claim, rationale, confidence);
- the Execution_Records linked to that node: query text, column names, row count and at most 10 sample rows each;
- the stored Auditor outcome and findings for those records.

Never sent: the full dataset, more than 10 rows per query, unlinked history, the session identifier, learner-identifying data, the Reconciliation, the Discrepancy, the root-cause identity, corrected SQL or reference results.

## Consent flow

The learner sees a notice listing what would be sent and the recipient type, and can grant, decline or withdraw at any time (`GET`/`POST /api/consent`). Each decision is an appended event, and the latest one is current. Declining or withdrawing never changes hints, the assistance level or any non-AI feature. Challenges are never counted as hints.

## To enable

1. Select a provider and complete the checklist. The owner approves it in writing.
2. Implement an `AIAdapter` class and wire it into `get_adapter`.
3. Review sampled challenges.
4. Set `AI_PROSECUTOR_ENABLED=true` for the target environment. It can be switched off again without a code change.
