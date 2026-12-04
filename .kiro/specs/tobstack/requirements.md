# Requirements Document

## Introduction

Tobstack is an interactive learning environment that teaches beginner-to-intermediate learners investigative reasoning: forming hypotheses, testing them, interpreting evidence, recognising flawed reasoning and defending conclusions. This spec covers the first MVP, the SQL Investigation Lab, containing one case, "Vanishing Ledger Cents", and one transfer challenge in the same domain.

In the case, an e-commerce dashboard reports a net sales figure that finance disputes. The case is named for the nature of the discrepancy: it is the sum of individual per-order refund overcounts across multiple Affected_Orders, none of which alone accounts for the whole discrepancy, so that part of the refunded money seems to vanish from net sales a little at a time. The learner inspects the schema, records hypotheses, runs real SQL against the case data, interprets results and audit feedback, is challenged by a prosecutor, and submits an evidence-backed root-cause report. The authoritative reconciliation figure and the exact discrepancy are hidden from the learner until a report with a matching corrected figure and cause is submitted.

The product is a hosted web application. SQL runs server-side. There are no user accounts, so investigation state is stored server-side under an anonymous session.

All monetary values are in a single currency, USD, represented exclusively as integer cents (minor units).

Scope statement on abuse controls: the MVP includes no bespoke abuse-control features beyond the requirements in this document (including the query time limit, result row limit and per-Session rate limit in Requirement 4) and essential hosting protections.

Out of scope: a general SQL IDE, proof of arbitrary SQL correctness, a second incident, user accounts, instructor dashboards, course authoring, multiplayer, Git-based investigation history, unrelated modules, and abstractions for other languages or domains.

## Glossary

- **Lab**: The Tobstack SQL Investigation Lab web application, including its server.

- **Case**: The "Vanishing Ledger Cents" incident, comprising the incident brief, dataset, dashboard figure and reconciliation.

- **Session**: An anonymous server-side container for one learner's investigation state, identified by a Session_Identifier that the learner's browser presents on return visits.

- **Session_Identifier**: The value that identifies a Session. It has at least 128 bits of unpredictability, so that another party cannot feasibly guess it.

- **Dataset**: The data for the Case: customers, orders, order items and refunds.

- **Minor_Units**: Integer cents of USD. All monetary values and monetary comparisons in the Lab use Minor_Units.

- **Query_Executor**: The Lab component that runs learner SQL against the Dataset.

- **Safe_Subset**: The set of SQL the Query_Executor accepts: a single read-only query over Case tables that cannot change data, schema, permissions or persistent state, and cannot access the filesystem or external data.

- **Execution_Record**: An append-only entry for one query submission attempt (success, error, rejected, timeout or rate-limited).

- **Query_History**: The ordered, append-only list of Execution_Records in a Session.

- **Customer_Segment**: The single classification attached to each customer. Values: Consumer, Business, Wholesale.

- **Eligible_Order_Status**: An order status whose orders count toward net sales. Value: Completed. Non-eligible order statuses: Cancelled, Pending, Failed.

- **Eligible_Refund_Status**: A refund status whose refunds are deducted in net sales. Value: Completed. Non-eligible refund statuses: Pending, Rejected, Cancelled.

- **Eligible_Order**: An order whose status is an Eligible_Order_Status.

- **Eligible_Refund**: A refund whose status is an Eligible_Refund_Status and that belongs to an Eligible_Order.

- **Order_Item_Discount**: The value of the nullable order-item attribute discount_minor_units, in Minor_Units. A NULL value means no discount and is treated as zero.

- **Order_Item_Net_Amount**: For one order item, (quantity multiplied by unit price) minus the Order_Item_Discount, in Minor_Units, with a NULL Order_Item_Discount treated as zero.

- **Gross_Sales**: The sum of the Order_Item_Net_Amount of all order items of all Eligible_Orders, in Minor_Units.

- **Refund_Total**: The sum of the amounts of all Eligible_Refunds, in Minor_Units.

- **Net_Sales**: Gross_Sales minus Refund_Total.

- **Dashboard_Logic**: The defective calculation that produces the Dashboard_Figure.

- **Dashboard_Figure**: The Net_Sales figure reported by the Dashboard_Logic.

- **Reconciliation**: The authoritative Net_Sales figure produced by the Reference_Computation. It is hidden from the learner until a matched Root_Cause_Report submission.

- **Reference_Computation**: A separate, versioned computation that derives Gross_Sales, Refund_Total, the Reconciliation and the Transfer_Challenge reference result from the Dataset without using the Dashboard_Logic and without a hardcoded final answer.

- **Affected_Order**: An Eligible_Order with at least two order items and at least one Eligible_Refund.

- **Discrepancy**: The Reconciliation minus the Dashboard_Figure, in Minor_Units. It is hidden from the learner until a matched Root_Cause_Report submission.

- **Refund_Overcount**: For one Affected_Order, (order-item row count minus 1) multiplied by the sum of its Eligible_Refund amounts, in Minor_Units.

- **Root_Cause**: The single dominant reason for the Discrepancy: the Dashboard_Logic joins refunds to order items before refunds are aggregated, so each refund amount is counted once per order-item row of its order, which inflates the Refund_Total and understates Net_Sales.

- **Distractor**: A plausible but non-causal condition in the Dataset that the learner must investigate and rule out. Each Distractor contributes zero to the Discrepancy. The defined Distractors are: non-eligible order statuses, non-eligible refund statuses, NULL Order_Item_Discount values, Eligible_Orders without refunds, and single-item Eligible_Orders with multiple Eligible_Refunds.

- **Candidate_Cause_List**: The fixed list of causes offered in the Root_Cause_Report: the Root_Cause and each defined Distractor.

- **Distractor_Evidence**: For one Distractor, a learner-linked Execution_Record together with a learner interpretation note explaining why that Distractor does not explain the Discrepancy.

- **Hypothesis**: A learner-recorded claim about the cause of the Discrepancy, with rationale and confidence.

- **Confidence**: A learner-selected value from: Low, Medium, High.

- **Hypothesis_Status**: One of: Open, Supported, Falsified, Revised.

- **Reasoning_Node**: A graph node for a meaningful learner decision: a Hypothesis, a status change or revision, a branch choice, or a conclusion. A Reasoning_Node is not created per SQL execution.

- **Evidence_Link**: A learner-created association between a Reasoning_Node and one or more Execution_Records, with a learner note.

- **Reasoning_Graph**: The directed graph of Reasoning_Nodes and their relationships (revised-from, branched-from, supported-by, falsified-by) showing how the investigation evolved.

- **Auditor**: The deterministic SQL auditor that applies a fixed rule set to learner queries.

- **Audit_Rule**: A single explicit, testable Auditor rule.

- **Audit_Finding**: An Auditor output naming the rule triggered, the matched query part, and the reason it is a risk in this Case.

- **Audit_Outcome**: One of: Findings, No_Findings, Unsupported, Inconclusive.

- **Prosecutor**: The component that challenges the learner's reasoning, using AI when available and permitted, and scripted challenges otherwise.

- **AI_Provider**: The external AI service used by the Prosecutor. Not yet selected.

- **AI_Consent**: The learner's explicit acknowledgement, recorded in the Session, that investigation information may be sent to the AI_Provider.

- **Prosecutor_Context**: The minimal data sent to the AI_Provider for one challenge.

- **Fallback_Challenge**: A curated scripted challenge generated from the same inputs as the Prosecutor_Context.

- **Stage**: One of the investigation stages: brief, hypothesise, investigate, challenge, report, transfer.

- **Phase**: One of two parts of a Session: Investigation (the Stages brief, hypothesise, investigate, challenge and report) or Transfer (the Transfer_Challenge). The Transfer Phase begins when the learner first opens the unlocked Transfer_Challenge.

- **Hint**: A recorded assistance item at one of three tiers. Tier 1 (nudge): encourages the learner to reconsider without revealing a specific solution. Tier 2: points to a relevant table, relationship, concept or SQL construct without giving the fix. Tier 3 (near-explicit): identifies the likely problem and a diagnostic direction without providing the completed solution.

- **Assistance_Record**: An append-only record of one Hint use, including its Phase.

- **Assistance_Level**: A level derived separately for each Phase from the Hints used in that Phase. The Investigation_Assistance_Level is one of: Unaided, Light, Heavy. The Transfer_Assistance_Level is one of: Not_Attempted, Unaided, Light, Heavy.

- **Not_Attempted**: The Transfer_Assistance_Level value used before the learner begins the Transfer Phase. It is not an assistance classification and is never shown or treated as Unaided.

- **Investigation_Assistance_Level**: The Assistance_Level derived from Hints used in the Investigation Phase.

- **Transfer_Assistance_Level**: The Assistance_Level for the Transfer Phase. It is Not_Attempted until the Transfer Phase begins (when the learner first opens the unlocked Transfer_Challenge), and is derived from Hints used in the Transfer Phase afterwards.

- **Root_Cause_Report**: The structured final report containing the selected cause, the free-text explanation, supporting evidence, Distractor_Evidence for every Distractor, and the learner's corrected figure.

- **Transfer_Challenge**: A new reconciliation question on the same Dataset, answered with learner-written SQL, with the wording given in Requirement 11.

## Requirements

### Requirement 1: Incident Brief and Schema Inspection

**User Story:** As a learner, I want to read the incident brief and examine the schema, so that I understand the problem before investigating.

#### Acceptance Criteria

1. WHEN a learner opens the Lab without an existing Session, THE Lab SHALL create a new anonymous Session and display the Case incident brief.

2. THE Lab SHALL display in the incident brief the Dashboard_Figure and a statement that finance disputes the Dashboard_Figure.

3. THE Lab SHALL NOT display the Reconciliation or the Discrepancy in the incident brief or anywhere else in the Lab before a matched Root_Cause_Report submission.

4. THE Lab SHALL provide a schema view listing every Dataset table with its columns, data types, primary keys, foreign keys and nullability, including the Customer_Segment column and the discount_minor_units column.

5. THE Lab SHALL provide a plain-language description of each table, of the allowed values of each status column, of the allowed values of Customer_Segment, and of the meaning of a NULL Order_Item_Discount.

6. THE Lab SHALL display the business rules that define eligibility, Order_Item_Net_Amount, Gross_Sales and Net_Sales in the incident brief, and state that all monetary values are USD in integer cents.

7. WHEN a learner returns to a Session within its retention period, THE Lab SHALL restore the brief, schema view and all recorded investigation state.

### Requirement 2: Case Dataset and Edge Conditions

**User Story:** As a learner, I want a realistic e-commerce dataset, so that the investigation resembles a real reporting incident.

#### Acceptance Criteria

1. THE Dataset SHALL contain customers, orders, order items and refunds tables.

2. THE Dataset SHALL assign to every customer exactly one Customer_Segment from the values Consumer, Business and Wholesale, with no NULL Customer_Segment.

3. THE Dataset SHALL record every monetary value as an integer in Minor_Units in USD.

4. THE Dataset SHALL associate every order with at least one order item.

5. THE Dataset SHALL contain at least one Eligible_Order for every Customer_Segment.

6. THE Dataset SHALL contain at least one Affected_Order for every Customer_Segment, so that the Root_Cause produces a wrong net revenue in every Customer_Segment.

7. THE Dataset SHALL contain at least one Affected_Order with multiple Eligible_Refunds.

8. THE Dataset SHALL contain at least one Eligible_Order with multiple order items and no refund.

9. THE Dataset SHALL contain at least one Eligible_Order with a single order item and multiple Eligible_Refunds.

10. THE Dataset SHALL contain at least one order with each non-eligible order status.

11. THE Dataset SHALL contain refunds in each Eligible_Refund_Status and each non-eligible refund status.

12. THE Dataset SHALL contain order items with a NULL Order_Item_Discount and order items with a non-NULL Order_Item_Discount, including on Affected_Orders, where the Order_Item_Discount is the NULL-valued attribute that affects aggregation results.

13. THE Dataset SHALL contain data for which an unconstrained join between orders, order items and refunds produces row multiplication.

14. THE Dataset SHALL be identical for every Session and unchangeable by learner queries.

15. THE Dataset SHALL contain at least two Affected_Orders that each have a nonzero Refund_Overcount, and no single Affected_Order's Refund_Overcount SHALL equal the whole Discrepancy.

### Requirement 3: Root Cause, Distractors and Independent Reconciliation

**User Story:** As a learner, I want exactly one provable root cause surrounded by plausible distractors, so that I must test and rule out ideas rather than guess.

#### Acceptance Criteria

1. THE Case SHALL have exactly one Root_Cause that accounts for the whole Discrepancy.

2. THE Dashboard_Logic SHALL join refunds to order items before aggregating refunds, so that each Eligible_Refund amount is counted once per order-item row of its order.

3. THE Dashboard_Logic SHALL produce a Gross_Sales value equal to the Gross_Sales of the Reference_Computation exactly, in Minor_Units, so that the defect affects the Refund_Total only.

4. THE Dashboard_Logic SHALL apply the same Eligible_Order and Eligible_Refund rules as the Reference_Computation, so that eligibility filtering is not a source of the Discrepancy.

5. THE Dashboard_Logic and THE Reference_Computation SHALL each compute Gross_Sales from the Order_Item_Net_Amount of each order item, treating a NULL Order_Item_Discount as zero, so that NULL discount handling contributes zero to the Discrepancy.

6. THE Discrepancy SHALL equal the sum, over all Eligible_Orders, of (order-item row count minus 1) multiplied by the sum of that order's Eligible_Refund amounts, where the order-item row count of every order is at least 1.

7. THE Reference_Computation SHALL derive Gross_Sales, Refund_Total and the Reconciliation from the Dataset using logic separate from the Dashboard_Logic.

8. THE Reference_Computation SHALL NOT use a hardcoded final figure as its result.

9. WHEN the Dataset or Reference_Computation changes, THE Lab SHALL recompute the Reconciliation and the corrected figure before they are used for any comparison or display.

10. THE Lab SHALL include an automated check that the Discrepancy attributed to the Root_Cause equals the actual Discrepancy exactly, leaving a residual of exactly zero in Minor_Units.

11. THE Lab SHALL include an automated check that the Dashboard_Logic Gross_Sales equals the Reference_Computation Gross_Sales exactly.

12. THE Case SHALL include the Distractors defined in the Glossary: non-eligible order statuses, non-eligible refund statuses, NULL Order_Item_Discount values, Eligible_Orders without refunds, and single-item Eligible_Orders with multiple Eligible_Refunds.

13. THE Lab SHALL include an automated check that the contribution of each Distractor to the Discrepancy is zero, including the contribution of NULL Order_Item_Discount handling.

14. THE Case SHALL allow a learner to rule out each Distractor with query evidence taken from the Dataset.

15. THE Lab SHALL define Net_Sales as Gross_Sales minus Refund_Total, where Gross_Sales is the sum of Order_Item_Net_Amount over the order items of Eligible_Orders and Refund_Total is the sum of Eligible_Refund amounts for those orders.

16. THE Lab SHALL define eligibility through the Eligible_Order_Status and Eligible_Refund_Status values.

### Requirement 4: Safe, Bounded, Read-Only SQL Execution

**User Story:** As a learner, I want to run my own SQL against the real data, so that my evidence comes from real results.

#### Acceptance Criteria

1. WHEN a learner submits a SQL statement within the Safe_Subset, THE Query_Executor SHALL execute it against the Dataset and return the actual result rows and column names.

2. THE Query_Executor SHALL return only results produced by executing the submitted query against the Dataset, and no simulated, substituted or fabricated results.

3. THE Query_Executor SHALL ensure that no learner submission changes data, schema, permissions or persistent state, whether the submission is accepted, rejected or fails.

4. IF a submission falls into a prohibited category, THEN THE Query_Executor SHALL reject it before execution and return a message naming the category.

5. THE prohibited categories SHALL be: data modification, schema change, permission change, transaction or session-state control, filesystem access, external or network data access, invoking procedures, extensions or functions with side effects, access to non-Case data or system metadata beyond the schema view, and multiple statements.

6. IF a query runs longer than 5 seconds, THEN THE Query_Executor SHALL stop the query, present no partial results as complete, and show a timeout outcome.

7. IF a query returns more than 500 rows, THEN THE Query_Executor SHALL return at most 500 rows and clearly indicate that the result is truncated.

8. WHEN a result is truncated, THE Query_Executor SHALL display the total row count when it is available and otherwise state that the total is unknown.

9. IF a query fails because of learner SQL, THEN THE Query_Executor SHALL show the error in a learner-understandable form that includes the relevant error message.

10. THE Lab SHALL NOT expose credentials, hostnames, file paths, internal stack traces, configuration, or other Sessions' data in any error or result.

11. IF a Session exceeds 30 query executions within one minute, THEN THE Query_Executor SHALL reject the submission with a message stating when the learner may retry.

12. THE Lab SHALL record rejected, failed, timed-out and rate-limited submissions in the Query_History.

### Requirement 5: Append-Only Query History

**User Story:** As a learner, I want every query attempt recorded, so that my evidence trail is complete and trustworthy.

#### Acceptance Criteria

1. WHEN a learner submits a statement, THE Lab SHALL append an Execution_Record containing the query text, submission timestamp, outcome (success, error, rejected, timeout, rate-limited), duration, row count, truncation flag, and error message when present.

2. THE Lab SHALL store, for each successful Execution_Record, the column names and the returned rows up to 500 rows.

3. THE Lab SHALL NOT modify or delete any Execution_Record after creation.

4. THE Lab SHALL display the Query_History in chronological order, including failed, rejected, timed-out and rate-limited attempts.

5. WHEN a learner selects an Execution_Record, THE Lab SHALL display its query text, result or error, and linked Audit_Findings.

6. WHEN a learner reruns a previous query, THE Lab SHALL create a new Execution_Record and retain the original.

### Requirement 6: Hypotheses and Reasoning Graph

**User Story:** As a learner, I want to record hypotheses and see how my reasoning evolved, so that I can reflect on and defend my conclusions.

#### Acceptance Criteria

1. WHEN a learner creates a Hypothesis, THE Lab SHALL require a claim, a rationale and a Confidence value and create a Reasoning_Node.

2. WHEN a learner links Execution_Records to a Reasoning_Node, THE Lab SHALL create Evidence_Links, each with a learner note.

3. WHEN a learner marks a Hypothesis as Supported or Falsified, THE Lab SHALL require at least one Evidence_Link and a stated interpretation, and create a status-change Reasoning_Node.

4. WHEN a learner revises a Hypothesis, THE Lab SHALL create a new Reasoning_Node that references the prior node and records the revised claim, rationale and Confidence.

5. WHEN a learner starts a new Hypothesis after falsifying another, THE Lab SHALL record the branch relationship in the Reasoning_Graph.

6. THE Lab SHALL NOT create a Reasoning_Node as a result of a SQL execution alone.

7. THE Lab SHALL display the Reasoning_Graph with nodes, relationships, statuses and timestamps, and show the Evidence_Links of a selected node.

8. THE Lab SHALL preserve prior Reasoning_Nodes when a Hypothesis is revised or falsified.

9. IF a learner marks a Hypothesis as Supported or Falsified with no linked Execution_Record, THEN THE Lab SHALL reject the action and explain that evidence is required.

### Requirement 7: Deterministic SQL Auditor

**User Story:** As a learner, I want deterministic feedback on known risks in my queries, so that I learn to recognise structural and logical pitfalls.

#### Acceptance Criteria

1. WHEN a learner submits a statement for execution, THE Auditor SHALL analyse the query text and attach an Audit_Outcome to the Execution_Record.

2. THE Auditor SHALL apply only the following Audit_Rules, each with a stable identifier and a documented positive and negative test case:

   - R1 Fan-out aggregation: a measure is aggregated (SUM, COUNT, AVG) or rows are counted after a join that can match multiple child rows per parent, without pre-aggregation or de-duplication, including refunds joined via order items.

   - R2 Missing refund-status eligibility condition: refunds are included in a financial aggregation with no condition on refund status.

   - R3 Missing order-status eligibility condition: orders are aggregated in a financial figure with no condition on order status.

   - R4 NULL-sensitive aggregation or arithmetic: an aggregate or arithmetic expression is applied to a column the schema marks nullable, such as discount_minor_units, with no NULL handling. This rule flags a risk in learner SQL and does not describe a cause of the Dashboard_Logic Discrepancy.

   - R5 Inner join to refunds that drops orders without refunds: an inner join to refunds in a query that computes order-level totals.

3. THE Auditor SHALL apply the Audit_Rules only to the Case tables and the supported SQL subset.

4. WHEN an Audit_Rule matches, THE Auditor SHALL produce an Audit_Finding citing the rule identifier, the matched query part, and why it is a risk in this Case.

5. IF the Auditor cannot parse the query, or the query is outside the Case tables or the supported SQL subset, THEN THE Auditor SHALL set the Audit_Outcome to Unsupported, state the reason, and produce neither Findings nor No_Findings.

6. IF the Auditor cannot determine whether a rule applies, THEN THE Auditor SHALL treat that rule as Inconclusive and name the rule concerned.

7. WHEN any Audit_Rule matches, THE Auditor SHALL set the Audit_Outcome to Findings and list any Inconclusive rules alongside the Audit_Findings.

8. WHEN no Audit_Rule matches and at least one Audit_Rule is Inconclusive, THE Auditor SHALL set the Audit_Outcome to Inconclusive and name each Inconclusive rule.

9. WHEN the query is supported, no Audit_Rule matches and no Audit_Rule is Inconclusive, THE Auditor SHALL set the Audit_Outcome to No_Findings and display a notice that this does not prove the query is correct.

10. THE Auditor SHALL produce identical Audit_Outcomes and Audit_Findings for identical query text and Dataset schema.

11. THE Auditor SHALL NOT use AI or any external service.

12. THE Auditor SHALL NOT assert that a query is correct, only report rule matches, unsupported or inconclusive outcomes.

13. WHEN the Dashboard_Logic query is audited, THE Auditor SHALL produce an R1 Audit_Finding.

14. WHEN a learner views an Audit_Finding, THE Lab SHALL display it alongside the associated Execution_Record.

### Requirement 8: AI Prosecutor with Consent and Curated Fallback

**User Story:** As a learner, I want my reasoning challenged using my actual evidence, and I want to decide whether my work is sent to an external AI provider, so that I learn to defend my thinking without losing control of my data.

#### Acceptance Criteria

1. WHEN a learner requests a challenge on a Reasoning_Node, THE Prosecutor SHALL produce a challenge based on that node's claim, rationale and Confidence, its linked Execution_Records, and the stored Audit_Findings.

2. THE Lab SHALL send no investigation information to the AI_Provider until the learner has given AI_Consent.

3. WHEN the learner is asked for AI_Consent, THE Lab SHALL first show what will be sent, the type of recipient (an external AI provider, named once selected), and the purpose.

4. THE Lab SHALL allow the learner to decline AI_Consent.

5. THE Lab SHALL allow the learner to withdraw AI_Consent at any time.

6. WHILE AI_Consent is declined or withdrawn, THE Lab SHALL send no investigation information to the AI_Provider.

7. THE Lab SHALL record each AI_Consent decision and each change to it in the Session.

8. THE Prosecutor SHALL limit the Prosecutor_Context to: the current Hypothesis, the linked query text, a result summary (column names, row count, and at most 10 sample rows), and the stored Audit_Outcome and Audit_Findings.

9. THE Prosecutor SHALL NOT send the full Dataset, result sets beyond the limit in criterion 8, unrelated Query_History, Session_Identifiers or any learner-identifying information to the AI_Provider.

10. THE Prosecutor SHALL NOT present any Audit_Finding that is absent from the stored Auditor output.

11. THE Prosecutor SHALL NOT declare a learner query or conclusion correct or incorrect; correctness checks SHALL be made only by the deterministic components in Requirements 3, 7, 10 and 11.

12. THE Lab SHALL label every challenge as AI-generated or scripted before the learner reads it.

13. WHEN a learner receives a challenge, THE Lab SHALL record it in the Session with its source (AI or scripted) and associate it with the Reasoning_Node.

14. IF AI_Consent is not given or has been withdrawn, THEN THE Prosecutor SHALL return a Fallback_Challenge.

15. IF the AI_Provider is unavailable, returns an error, does not respond within 15 seconds, or returns a response that cannot be used, THEN THE Prosecutor SHALL return a Fallback_Challenge generated from the same inputs.

16. THE Lab SHALL provide Fallback_Challenges covering at least: confidence unsupported by evidence, a conclusion drawn from a query with Audit_Findings, a Falsified Hypothesis not yet revised, and an untested Distractor.

17. WHILE the AI_Provider is unavailable or AI_Consent is not given, THE Lab SHALL keep every non-AI feature fully usable.

18. THE Lab SHALL NOT change the Assistance_Level or restrict any other feature as a result of the learner declining or withdrawing AI_Consent.

19. THE Lab SHALL NOT release AI Prosecutor functionality to learners until a data-use and retention assessment of the AI_Provider is documented and approved by the project owner.

20. THE Prosecutor SHALL pose each challenge, whether AI-generated or scripted, as a question or as counter-evidence drawn from the learner's own records, and SHALL NOT state the Root_Cause, the corrected figure, the Reconciliation, the Discrepancy or corrected SQL.

21. THE Lab SHALL NOT count a challenge as a Hint or as an Assistance_Record.

### Requirement 9: Progressive, Recorded Assistance

**User Story:** As a learner, I want escalating hints when stuck, so that I can progress while my level of assistance stays honestly recorded for each part of the work.

#### Acceptance Criteria

1. THE Lab SHALL offer Hints in three tiers, escalating from Tier 1 to Tier 3, as defined in the Glossary.

2. THE Lab SHALL provide Hints for each Investigation Phase Stage (brief, hypothesise, investigate, challenge, report) and for the Transfer_Challenge, with the Investigation Phase Hints and the Transfer Phase Hints being separate.

3. WHEN a learner requests a Hint, THE Lab SHALL reveal the Hint at the lowest tier not yet revealed for the current Stage, unless the learner explicitly requests a higher tier.

4. WHEN a Hint is revealed, THE Lab SHALL append an Assistance_Record with the tier, Hint identifier, Phase and timestamp.

5. THE Lab SHALL NOT remove or alter any Assistance_Record.

6. THE Lab SHALL derive the Investigation_Assistance_Level and the Transfer_Assistance_Level independently, each using only the Assistance_Records of its own Phase.

7. THE Lab SHALL derive each Assistance_Level as Unaided when no Hint was used in the Phase, Light when at most 3 Hints were used and none is above Tier 2, and Heavy otherwise, and SHALL set the Transfer_Assistance_Level to Not_Attempted until the learner begins the Transfer Phase and derive Unaided, Light or Heavy for the Transfer Phase only after the learner begins it.

8. THE Lab SHALL NOT change the Investigation_Assistance_Level as a result of Transfer Phase Hints, and SHALL NOT change the Transfer_Assistance_Level as a result of Investigation Phase Hints.

9. THE Lab SHALL NOT lower an Assistance_Level once it has been derived, and the change of the Transfer_Assistance_Level from Not_Attempted to a derived level SHALL NOT be treated as lowering or raising an Assistance_Level.

10. THE Lab SHALL NOT compute or display a numeric score.

11. THE Lab SHALL NOT present a Phase with Assistance_Level Light or Heavy as unaided performance, and SHALL NOT present Not_Attempted as Unaided or as any performance.

12. THE Lab SHALL write Hints as static curated content that does not depend on the AI_Provider.

13. THE Lab SHALL NOT include the Reconciliation, the Discrepancy, the corrected figure or completed SQL in any Hint.

### Requirement 10: Root-Cause Report

**User Story:** As a learner, I want to present an evidence-backed conclusion that addresses every plausible alternative, so that I demonstrate and practise defending my reasoning.

#### Acceptance Criteria

1. WHEN a learner starts the final report, THE Lab SHALL require: at least one recorded Hypothesis, a cause selected from the Candidate_Cause_List, a free-text explanation, at least one supporting Execution_Record for the selected cause, the learner's stated corrected figure in Minor_Units, and Distractor_Evidence for every Distractor.

2. IF a learner submits a Root_Cause_Report with any required item missing, THEN THE Lab SHALL reject the submission and name each missing item, including each Distractor that lacks an Execution_Record or an interpretation note.

3. THE Lab SHALL store both the selected cause and the free-text explanation with each report submission.

4. THE Lab SHALL include in the Root_Cause_Report: the selected cause, the free-text explanation, supporting evidence with query text and result excerpts, the Distractor_Evidence for each Distractor, the learner's corrected figure, and each Hypothesis with its final Hypothesis_Status.

5. WHEN a complete Root_Cause_Report is submitted, THE Lab SHALL compare the learner's corrected figure to the Reconciliation exactly, in Minor_Units, and the selected cause to the Root_Cause, and report separately whether the figure and the cause match.

6. IF the learner's corrected figure or selected cause does not match, THEN THE Lab SHALL report which of the two does not match, SHALL NOT reveal the Reconciliation, the Discrepancy or the correct cause, allow the learner to continue investigating and allow resubmission.

7. WHEN a submitted Root_Cause_Report has both a matching corrected figure and a matching selected cause, THE Lab SHALL reveal the Reconciliation and the Discrepancy and include them in the report.

8. THE Lab SHALL list in the report each Investigation Phase Hint used with its tier, and display the Investigation_Assistance_Level.

9. THE Lab SHALL list in the report the Audit_Findings that applied to the cited supporting queries.

10. THE Lab SHALL record each report submission, including rejected submissions, and its comparison outcome in the Session without modifying earlier submissions.

11. WHERE the learner chooses to export the report, THE Lab SHALL provide it in a printable or downloadable text format that includes the Reconciliation and the Discrepancy only when the report has matched.

12. THE Lab SHALL display the Investigation_Assistance_Level and Transfer_Assistance_Level separately, and SHALL NOT label a Phase unaided when that Phase used Hints, and WHEN the Transfer_Assistance_Level is Not_Attempted, THE Lab SHALL display it as "Not attempted" and present no Transfer Hint list or Transfer_Challenge outcome as a result.

### Requirement 11: Transfer Challenge

**User Story:** As a learner, I want a related new question on the same data, so that I can show I can apply the reasoning rather than repeat a memorised answer.

#### Acceptance Criteria

1. WHEN a learner has submitted a Root_Cause_Report in which both the selected cause and the corrected figure match the Root_Cause and the Reconciliation, THE Lab SHALL unlock the Transfer_Challenge, and THE Lab SHALL keep the Transfer_Challenge locked at all other times.

2. THE Transfer_Challenge SHALL ask: "Calculate net revenue for each customer segment: the gross sales from eligible orders minus completed refunds associated with those orders, attributed to the customer's segment."

3. THE Lab SHALL define the Transfer_Challenge calculation as, for each Customer_Segment, the Gross_Sales (including Order_Item_Net_Amount and the NULL discount rule) of the Eligible_Orders whose customer is in that Customer_Segment, minus the Refund_Total of the Eligible_Refunds of those orders.

4. THE Transfer_Challenge SHALL require a result with exactly one row for each of the Customer_Segments Consumer, Business and Wholesale and exactly two fields: Customer_Segment and Net_Revenue_Minor_Units.

5. WHEN a learner submits a Transfer_Challenge query, THE Query_Executor SHALL run it under the Requirement 4 constraints and THE Auditor SHALL audit it under Requirement 7.

6. WHEN a learner submits a Transfer_Challenge answer query, THE Lab SHALL compare its result to the Reference_Computation result, identifying the first field as the Customer_Segment and the second field as the net revenue, comparing monetary values exactly in Minor_Units with zero tolerance, and report match or mismatch, where row order and column aliases do not affect the comparison.

7. IF the result has a missing, duplicate or additional segment row, or a number of fields other than two, THEN THE Lab SHALL report a mismatch naming the structural issue.

8. IF the result does not match the Reference_Computation result, THEN THE Lab SHALL report which Customer_Segments differ without revealing the correct per-segment values or the correct SQL.

9. THE Lab SHALL obtain the Transfer_Challenge reference result from the Reference_Computation and SHALL NOT use a hardcoded result.

10. THE Lab SHALL display Audit_Findings for the answer query alongside the comparison result.

11. THE Lab SHALL record each Transfer_Challenge attempt as an Execution_Record and its comparison outcome in the Session.

12. THE Lab SHALL include in the final display the Transfer_Challenge outcome, each Transfer Phase Hint used with its tier, and the Transfer_Assistance_Level, separately from the Case investigation, and WHEN the Transfer_Assistance_Level is Not_Attempted, THE Lab SHALL display it as "Not attempted" and present no Transfer Hint list or Transfer_Challenge outcome as a result.

13. THE Lab SHALL allow the learner to attempt the Transfer_Challenge multiple times and report the number of attempts.

### Requirement 12: Session Persistence and Privacy

**User Story:** As a learner, I want my work saved without creating an account, so that I can continue later without giving up personal data.

#### Acceptance Criteria

1. THE Lab SHALL store the Query_History, Hypotheses, Reasoning_Graph, Evidence_Links, Assistance_Records, AI_Consent decisions, challenges, report submissions and Transfer_Challenge attempts server-side under the Session.

2. THE Lab SHALL use Session_Identifiers with at least 128 bits of unpredictability.

3. THE Lab SHALL NOT require or collect a name, email address or password.

4. THE Lab SHALL NOT make one Session's data accessible to another Session.

5. THE Lab SHALL delete Session data after 30 days of Session inactivity.

6. THE Lab SHALL display a privacy notice stating what is stored and for how long.

7. IF a Session_Identifier is missing or invalid, THEN THE Lab SHALL create a new Session and inform the learner that earlier work is not available.

8. WHEN the learner is about to be asked for AI_Consent, THE Lab SHALL display a notice that explains what investigation information would be sent to the AI_Provider if AI_Consent is granted, consistent with the Prosecutor_Context limits in Requirements 8.8 and 8.9, and that states that no information is sent to the AI_Provider before AI_Consent is given.

### Requirement 13: End-to-End Learner Journey

**User Story:** As a new learner, I want a guided path through the whole investigation, so that I learn investigative reasoning and not only SQL syntax.

#### Acceptance Criteria

1. THE Lab SHALL allow a new learner to complete these steps in a single Session: inspect the Case, record a Hypothesis, run queries, view Audit_Findings, receive a challenge, revise or falsify a Hypothesis, submit a Root_Cause_Report, and attempt the Transfer_Challenge.

2. THE Lab SHALL present the current Stage (brief, hypothesise, investigate, challenge, report, transfer) and the next available action.

3. THE Lab SHALL allow the learner to move between unlocked Stages and revisit earlier records.

4. WHEN the learner completes the investigation, THE Lab SHALL display a summary of Reasoning_Graph evolution, number of Hypotheses, number falsified or revised, the Investigation_Assistance_Level with its Hint list, the Transfer_Assistance_Level with its Hint list, and the Transfer_Challenge outcome, and WHEN the Transfer_Assistance_Level is Not_Attempted, THE Lab SHALL display it as "Not attempted" and present no Transfer Hint list or Transfer_Challenge outcome as a result.

5. THE Lab SHALL NOT treat a query that returned the Reconciliation figure as completing the report; the report SHALL still require a Hypothesis, supporting evidence and Distractor_Evidence for every Distractor under Requirement 10.

6. IF a learner has not recorded a Hypothesis when attempting to run a first query, THEN THE Lab SHALL prompt the learner to record one and permit the learner to proceed after dismissing the prompt, while the Hypothesis required by Requirement 10.1 remains required for the report.

### Requirement 14: Reliability and Verification

**User Story:** As the project owner, I want the core to be verifiable and dependable, so that learners can trust the evidence and feedback.

#### Acceptance Criteria

1. THE Lab SHALL include automated tests covering each Audit_Rule R1 to R5 with at least one positive and one negative case, the Unsupported and Inconclusive outcomes, the outcome precedence in Requirement 7, and the R1 finding on the Dashboard_Logic.

2. THE Lab SHALL include automated tests demonstrating that each prohibited category in Requirement 4.5 is rejected before execution and that no learner submission changes data, schema, permissions or persistent state.

3. THE Lab SHALL include automated tests that the Reference_Computation agrees with the checks in Requirement 3.

4. THE Lab SHALL include automated Dataset checks for each condition in Requirement 2, including that every order has at least one order item, that order items with NULL and non-NULL Order_Item_Discount exist (including on Affected_Orders), that the Discrepancy formula in Requirement 3.6 holds, and that the invariant in Requirement 2.15 holds.

5. THE Lab SHALL include an automated check that NULL Order_Item_Discount handling contributes zero to the Discrepancy.

6. THE Lab SHALL include an automated test that Execution_Records, Assistance_Records and report submissions cannot be modified or deleted through the application interface.

7. THE Lab SHALL include automated tests that the Prosecutor returns a Fallback_Challenge when AI_Consent is not given or withdrawn, and when the AI_Provider fails, times out or returns an unusable response, and that no investigation information is sent without AI_Consent.

8. THE Lab SHALL include automated tests that the Investigation_Assistance_Level and Transfer_Assistance_Level are derived independently, that the Transfer_Assistance_Level is Not_Attempted before the Transfer Phase begins, and that the Transfer_Assistance_Level is never displayed as Unaided in that state.

9. THE Lab SHALL include automated tests that a Root_Cause_Report missing any required item or Distractor_Evidence is rejected with the missing items named, that the Transfer_Challenge unlocks only when both cause and corrected figure match, and that neither the Reconciliation nor the Discrepancy is displayed before a matched report.

10. THE Lab SHALL include automated tests for the Transfer_Challenge comparison covering exact cent comparison, ignored row order and column aliases, and rejection of missing, duplicate and additional segment rows.

11. WHEN the Case data is unavailable, THE Lab SHALL display an error message and keep previously stored Session data intact.

12. THE Lab SHALL log errors without logging learner query text together with a Session_Identifier in the same log entry.

### Requirement 15: Accessibility and Browser Support

**User Story:** As a learner, I want to use the Lab with my keyboard and a current browser on a laptop, desktop or tablet, so that I can complete the investigation comfortably.

#### Acceptance Criteria

1. THE Lab SHALL support the current desktop versions of Chrome and Firefox.

2. THE Lab SHALL provide responsive layouts that prioritise desktop and laptop screen sizes and also support tablet screen sizes.

3. THE Lab SHALL make every core interaction operable with the keyboard alone, including schema inspection, query submission, Hypothesis creation, Evidence_Link creation, hint requests, challenge requests, report submission and Transfer_Challenge submission.

4. THE Lab SHALL display a visible focus indicator on every focusable control.

5. THE Lab SHALL provide a text label for every form control and button.

6. THE Lab SHALL present text and interface elements with readable contrast against their background.

7. WHEN an error occurs, THE Lab SHALL present an error message in text that states what went wrong and what the learner can do next.

## Launch Preconditions and Design-Phase Notes

No product-level questions remain open.

Launch precondition: the AI_Provider is not yet selected. Its selection and a documented, owner-approved data-use and retention assessment are required before AI functionality is released (Requirement 8.19).

Design decision (not a requirement): the choice of data store, SQL dialect, enforcement mechanisms and the format of the Hint content per Stage is left to the design phase.
