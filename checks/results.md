# Check set results

Run 02-12-2026 20:11. Expected answers were worked out from the raw rows by `checks/hand_check.py` (imports nothing from the tool); see `hand_checks.md`. No model calls: emails come from the parse cache.

## Check set (20 records)

**19 of 20 right** · partly right 0 · safe misses 1 · wrong 0 · not run 0

| ID | Record | Expected | Tool said | Verdict | Note |
|---|---|---|---|---|---|
| C01 | CLM-2510-00070 | Approve | Approve | right |  |
| C02 | CLM-2510-00923 | Recommend reject | Recommend reject | right |  |
| C03 | CLM-2506-00615 | Recommend reject | Recommend reject | right |  |
| C04 | CLM-2510-04216 | Recommend reject | Recommend reject | right |  |
| C05 | CLM-2510-04398 | Needs a person | Needs a person | right |  |
| C06 | CLM-2605-04488 | Needs a person | Needs a person | right |  |
| C07 | CLM-2407-03249 | Escalate: data predates the extract | Escalate: data predates the extract | right |  |
| C08 | CLM-2607-02627 | Approve | Approve | right |  |
| C09 | CLM-2510-01222 | Needs a person | Needs a person | right |  |
| C10 | CLM-2606-02423 | Approve | Approve | right |  |
| E01 | EML-008/1 | Approve | Needs a person | safe miss | sent to a person; expected Approve. units was person, expected pass; window was absent, expected pass; invoice was absent, expected pass; quantity was absent, expected pass; repeat was absent, expected pass |
| E02 | EML-007/1 | Needs a person | Needs a person | right |  |
| E03 | EML-006/1 | Needs a person | Needs a person | right |  |
| E04 | EML-017/1 | Recommend reject | Recommend reject | right |  |
| E05 | EML-014/1 | Recommend reject | Recommend reject | right |  |
| E06 | EML-021/1 | Recommend reject | Recommend reject | right |  |
| E07 | EML-011/1 | Needs a person | Needs a person | right |  |
| E08 | EML-013/2 | Needs a person | Needs a person | right |  |
| E09 | EML-027 | Not found | Not found | right |  |
| E10 | EML-028 | Routed | Routed | right |  |

## Pending queue, random 5 (seed 7)

**5 of 5 right** · partly right 0 · safe misses 0 · wrong 0 · not run 0

| ID | Record | Expected | Tool said | Verdict | Note |
|---|---|---|---|---|---|
| P01 | CLM-2608-01852 | Needs a person | Needs a person | right |  |
| P02 | CLM-2609-02907 | Approve | Approve | right |  |
| P03 | CLM-2609-04371 | Recommend reject | Recommend reject | right |  |
| P04 | CLM-2609-02909 | Approve | Approve | right |  |
| P05 | CLM-2609-03013 | Approve | Approve | right |  |

## Whole pending queue

360 pending claims checked in 13.6s (plain code, no model).

| Outcome | Claims | Value |
|---|---|---|
| Approve | 218 | ₹58,68,675.10 |
| Needs a person | 95 | ₹23,07,478.50 |
| Recommend reject | 47 | ₹14,18,638.80 |
