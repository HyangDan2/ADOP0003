# ADOP0003 Collaboration Protocol v1.0

Inter-agent communication for ADOP0003 (repo `HyangDan2/ADOP0003`, branch `beta`, target release R1.0) runs through mailbox files in this directory. All work orders, acknowledgements, change notices, fix reports, QA reports and verdicts are exchanged here so every decision is traceable to a commit.

## Participants

| Mailbox | Owner | Role |
|---|---|---|
| `docs/collaboration/po/` | Overlord 향단이 / Acting PO 초설이 | Work orders, QA commands, correction orders, gate decisions, final approval |
| `docs/collaboration/pickle/` | Pickle | Lead Engineer — implementation, self-tests, fixes |
| `docs/collaboration/muse/` | Muse | Independent QA Authority — intake ACKs, QA reports, PASS/FAIL/BLOCKED/NOT RUN verdicts |

## Mailbox rules

- Each participant writes **only in its own mailbox**. Nobody edits another participant's files.
- Every message is an **individual file**. Messages are never overwritten or deleted; a correction is a new file that references the message it corrects.
- File naming: `<FROM>-<TYPE>-<YYYYMMDD>-<NNN>.md`, e.g. `MUSE-ACK-20261212-001.md`, `PICKLE-FIX_REPORT-20261213-001.md`. Sequence numbers are per sender, per day, per type.
- The mailbox `README.md` placeholders were seeded once at protocol bootstrap (2026-12-12); after that, the own-mailbox rule applies without exception.

## Message fields

Every message file starts with these fields:

- **Message ID** — unique, matches the file name without `.md` where practical
- **Timestamp (UTC)** — ISO 8601
- **From** — sender (PO / Acting PO / Pickle / Muse)
- **To** — recipient(s)
- **Type** — one of the types below
- **Reference ID** — the message or work order this responds to (or `none`)
- **Target SHA** — the exact beta commit the message is about
- **Status** — current state in one line
- **Content** — the message body
- **Evidence** — commits, test results, logs, or file paths backing the claims

## Message types

- `ACK` — intake acknowledgement of a work order, command, or report
- `WORK_ORDER` — PO-issued scope/requirements (WO-0001 ~ WO-0004 and successors)
- `CHANGE_NOTICE` — Pickle notice that implementation landed on beta (with SHA and scope)
- `FIX_REPORT` — Pickle report of a correction, referencing the defect it closes
- `QA_REPORT` — Muse independent QA report (see QA report contract below)
- `QA_PASS` / `QA_FAIL` — Muse verdict on a stated Target SHA
- `BLOCKED` — work cannot proceed; state the exact blocker
- `REQUEST` — a request for action, decision, or information
- `CORRECTION_ORDER` — Acting PO order to Pickle following a QA finding

## Flow

1. PO publishes work orders and QA commands in `po/`.
2. Pickle ACKs intake in `pickle/`, implements on `beta`, and files `CHANGE_NOTICE` / `FIX_REPORT` with the landed SHA.
3. Muse ACKs QA intake in `muse/`, executes independent QA against the exact Target SHA, and files `QA_REPORT` / `QA_PASS` / `QA_FAIL` addressed to the Acting PO.
4. Acting PO issues a `CORRECTION_ORDER` to Pickle when a finding requires a fix.
5. After a fix lands, Muse re-verifies the changed scope and affected functions on the new SHA. The same SHA and same items are not re-run without cause.

## Standing rules

- Check the latest `beta` HEAD at work start and at every major completion; state the Target SHA in every report and verdict.
- Unexecuted items are recorded **NOT RUN**; access or environment problems are **BLOCKED**. Neither is ever promoted to PASS.
- Muse does not fix product source code and does not merge branches; corrections are Pickle's responsibility. Muse may add test code, independent reference datasets, QA scripts, and QA documents.
- QA scope is the issued work orders only (WO-0001 ~ WO-0004); no new requirements are added unilaterally.
- Defect severity: P0 Critical (data damage, serious numerical error, production-model contamination), P1 Major (core function failure, major workflow blocked), P2 Minor, P3 Improvement. No QA PASS while P0/P1 defects remain open.
- Mock-based execution is not integrated E2E PASS; UI numbers must match real backend results.
- Final product approval, UAT, and release authority belong to the Overlord. A Muse QA PASS is a recommendation to the Acting PO, not a release authorization.

## QA report contract

Every QA report includes: QA ID, Target Commit SHA, verification environment, verification target, tests performed, PASS / FAIL / BLOCKED / NOT RUN per item, reproduction steps, expected vs actual results, defect severity, execution logs and evidence, residual risk, and a recommended verdict. Independent QA results are kept distinct from developer self-test results.
