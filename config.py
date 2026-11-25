"""Every policy number the pilot uses, with where it comes from.

status:
  policy    - written in a client document (doc, clause, page)
  confirmed - the client's answer in GitHub discussion 58 (who, date)
  assumed   - our own default where the client has not ruled (the 25 Nov answers closed open items O1-O8)

Rules in agent/rules.py read their numbers from here. Change a value here, not in a rule.
"""
from datetime import date

POLICY = "CO-POL-014 v4.2 Trade Terms, Schemes and Returns Policy"
CFA = "SC-AGR-CF-003 C&F Agreement and Operating Procedure"
OVERVIEW = "CE-BRF-2026-07 Company and Channel Overview"
D58 = "GitHub discussion 58"

RULES = {
    # ---- claim windows (§5.2)
    "NE_WINDOW_DAYS_BEFORE_EXPIRY": {
        "value": 90, "status": "policy", "doc": POLICY, "clause": "§5.2", "page": 3,
        "text": "Near expiry: from 90 days before expiry to the expiry date."},
    "EXPIRED_WINDOW_DAYS_AFTER_EXPIRY": {
        "value": 90, "status": "policy", "doc": POLICY, "clause": "§5.2", "page": 3,
        "text": "Expired: from the expiry date to 90 days after expiry. Claims dated more than 90 days "
                "after the expiry date are not accepted under any circumstances."},
    "TRANSIT_CLAIM_WINDOW_DAYS": {
        "value": 7, "status": "policy", "doc": POLICY, "clause": "§5.2", "page": 3,
        "text": "Breakage in transit and short supply: within 7 days of the invoice."},
    "TRANSIT_FLAG_IN_PROPORTION": {
        "value": True, "status": "confirmed", "doc": D58, "clause": "Neha Bansal, 25 Nov", "page": None,
        "text": "Keep the 7 days from the invoice and flag late claims, but keep it in proportion: breakage is tiny. "
                "The real leakage is in expiry claims: the same stockist claiming the same batch twice, claims more "
                "than 90 days after expiry, and quantities above what was invoiced. POD dates and transit times "
                "are not in the pack."},
    "WINDOW_FROM": {
        "value": "claim_date", "status": "confirmed", "doc": D58, "clause": "Neha Bansal, 18 Nov", "page": None,
        "text": "Use the claim date; the window is measured from it. Ignore the month in the claim number."},
    "TYPE_FROM_DATES": {
        "value": True, "status": "confirmed", "doc": D58, "clause": "reply of 21 Nov", "page": None,
        "text": "Take the expiry date from the batch master and decide the claim type from the dates, "
                "not the stockist's label."},
    # ---- invoice and quantity (§5.3-5.5)
    "INVOICE_REQUIRED": {
        "value": True, "status": "policy", "doc": POLICY, "clause": "§5.3", "page": 3,
        "text": "A valid claim quotes the original Pfizer invoice number on which the stock was supplied."},
    "NO_INVOICE_CONDITIONS": {
        "value": ["batch invoiced to this stockist", "quantity within what was invoiced",
                  "written Area Manager approval naming the claim number"],
        "status": "confirmed", "doc": D58, "clause": "Neha Bansal, 20 Nov (on §5.4, page 3)", "page": None,
        "text": "A claim with no invoice reference can pass only if all three hold. An email that just says "
                "'Approved.' isn't enough."},
    "NO_INVOICE_TO_FINANCE": {
        "value": True, "status": "confirmed", "doc": D58, "clause": "Neha Bansal, 25 Nov", "page": None,
        "text": "Send every claim without an invoice reference to Finance. Before it gets there, the tool checks "
                "whether that batch was ever invoiced to that stockist and whether the claimed quantity is more "
                "than was invoiced."},
    "QTY_LIMIT_INCLUDES_FREE": {
        "value": True, "status": "policy", "doc": POLICY, "clause": "§5.5", "page": 3,
        "text": "The quantity claimed for a batch must not exceed the packs of that batch Pfizer invoiced to "
                "that stockist, including free packs."},
    "QTY_IS_CUMULATIVE": {
        "value": True, "status": "confirmed", "doc": D58, "clause": "Neha Bansal, 20 Nov", "page": None,
        "text": "Link a resent claim to the first one, judge the window on the original date, and never "
                "credit the same goods twice."},
    "EARLIER_CLAIM_NEEDS_PERSON": {
        "value": True, "status": "policy", "doc": CFA, "clause": "Schedule 2 §2.6 step 3", "page": 3,
        "text": "Search the register for any earlier claim on the same stockist and batch. "
                "Neha (20 Nov): a likely repeat must always reach a person."},
    "NO_VALUE_LIMIT": {
        "value": True, "status": "confirmed", "doc": D58, "clause": "Neha Bansal, 20 Nov", "page": None,
        "text": "A value limit doesn't help: a small duplicate is still a wrong payment."},
    "PERSON_MAY_REJECT": {
        "value": True, "status": "confirmed", "doc": D58, "clause": "Neha Bansal, 20 Nov", "page": None,
        "text": "The person can reject. The tool still recommends 'reject' and cites the clause."},
    # ---- data coverage
    "SALES_DATA_START": {
        "value": date(2024, 4, 1), "status": "policy", "doc": OVERVIEW, "clause": "§5 data dictionary", "page": 3,
        "text": "Primary sales extract starts April 2024."},
    "BATCH_DATA_START": {
        "value": date(2023, 10, 1), "status": "policy", "doc": OVERVIEW, "clause": "§5 data dictionary", "page": 3,
        "text": "Batch master covers batches manufactured from Oct 2023. Earlier batches were archived."},
    "PREDATES_DATA_ESCALATE": {
        "value": True, "status": "confirmed", "doc": D58, "clause": "Neha Bansal, 20 Nov", "page": None,
        "text": "Batches from before the ERP migration were archived. Escalate those claims with "
                "'batch predates the data'; don't reject them."},
    # ---- value and settlement
    "VALUE_AT_PTS": {
        "value": True, "status": "policy", "doc": POLICY, "clause": "§5.7", "page": 4,
        "text": "Claims are valued at the PTS in force on the date of the claim."},
    "CURRENT_PTS": {
        "value": True, "status": "confirmed", "doc": D58, "clause": "Neha Bansal, 25 Nov", "page": None,
        "text": "There is no PTS history in the extract. Use the current PTS and flag it: the April change is only "
                "about 0.65%, so it changes no decision."},
    "CN_DAYS_FROM_CLAIM": {
        "value": 30, "status": "policy", "doc": POLICY, "clause": "§5.6", "page": 4,
        "text": "Commercial Finance approves and raises the credit note within 30 days of receipt of the claim."},
    "REVERSE_AGAINST_BALANCE": {
        "value": True, "status": "confirmed", "doc": D58, "clause": "Neha Bansal, 20 Nov (on §3.3, page 2)", "page": None,
        "text": "Double credits are reversed against the stockist's outstanding balance. The RSM tells the stockist."},
    # ---- emails (slice 2)
    "UNITS_FROM_SKU_MASTER": {
        "value": True, "status": "confirmed", "doc": D58, "clause": "Neha Bansal, 20 Nov", "page": None,
        "text": "'1 box' varies by SKU. Use the pack size in the SKU master. If the email doesn't make it clear, "
                "send the claim to a person."},
    "EMAIL_INPUT_AND_DRAFTS": {
        "value": True, "status": "confirmed", "doc": D58, "clause": "Neha Bansal, 20 Nov", "page": None,
        "text": "For the pilot, pasted email text and register rows are fine. Replies are drafts only; her team sends them."},
    "EMAIL_DATE_IS_PROVISIONAL": {
        "value": True, "status": "confirmed", "doc": D58, "clause": "Neha Bansal, 18 Nov", "page": None,
        "text": "The claim date is when the complete claim, with the goods, reached the C&F. An email's date is "
                "only provisional until the C&F logs the goods."},
    "WRITTEN_APPROVAL_ONLY": {
        "value": True, "status": "confirmed", "doc": D58, "clause": "Neha Bansal, 20 Nov", "page": None,
        "text": "Approval must be written and name the claim number. A phone approval, or an email that just says "
                "'Approved.', is not enough."},
    "SENDER_MUST_BE_KNOWN": {
        "value": True, "status": "assumed", "doc": "Pilot design", "clause": "our default", "page": None,
        "text": "A claim from an address the mailbox rule can't map to a stockist goes to a person, even if the "
                "signature names one. Nobody is credited on an unverified sender."},
    "MODEL_ONLY_READS": {
        "value": True, "status": "confirmed", "doc": D58, "clause": "Rohan Mehta, 20 Nov", "page": None,
        "text": "A mainstream hosted model may read the extracts for the pilot. It only fills in a form; every "
                "value it returns must appear in the email, and code makes every decision."},
}

# Stockist states served over long road transit from Kolkata (Subhajit's interview; inbox 28 Aug and 9 Oct).
# Used only for a note on late breakage claims; the window itself stays 7 days from the invoice (25 Nov).
LONG_TRANSIT_STATES = {"Assam", "Odisha"}


def value(name):
    return RULES[name]["value"]


def cite(name):
    """The reference shown next to a rule result on screen."""
    r = RULES[name]
    where = r["clause"] + (f", page {r['page']}" if r.get("page") else "")
    return {"rule": name, "source": r["doc"], "where": where, "status": r["status"], "text": r["text"],
            **({"open": r["open"]} if r.get("open") else {})}
