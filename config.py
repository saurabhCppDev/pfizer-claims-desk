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
    "TOOL_DECISIONS_COUNT": {
        "value": True, "status": "assumed", "doc": "Pilot design", "clause": "our default", "page": None,
        "text": "Nothing writes to the register, so a claim decided in this tool still says Pending there. On a claim's "
                "own page and in its review, earlier claims on the same stockist and batch are taken as the tool "
                "decided them: one rejected here no longer counts in the §5.5 total, one approved here counts as "
                "approved, and email claim lines in the review log count for register claims too."},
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
    "PREDATES_DATA_TO_PERSON": {
        "value": True, "status": "confirmed", "doc": D58, "clause": "Neha Bansal, 20 Nov", "page": None,
        "text": "Batches from before the ERP migration were archived. Send those claims to a person with "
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
    "CONFIRM_WHAT_WAS_ASSUMED": {
        "value": True, "status": "assumed", "doc": "Pilot design", "clause": "our default", "page": None,
        "text": "Where the tool assumed something about an email line (who sent it, a batch worked out from our "
                "invoices, or the packs in a unit the email leaves unclear), approving the line needs the person to "
                "record what they confirmed, naming the value the checks used. A line the tool couldn't check can't "
                "be approved: ask the stockist."},
    "MODEL_ONLY_READS": {
        "value": True, "status": "confirmed", "doc": D58, "clause": "Rohan Mehta, 20 Nov", "page": None,
        "text": "A mainstream hosted model may read the extracts for the pilot. It only fills in a form; every "
                "value it returns must appear in the email, and code makes every decision."},
    # ---- stock at the C&Fs (Stock view: Kavita Rao, the RDMs, Hooghly)
    "CNF_TARGET_MONTHS": {
        "value": 2, "status": "policy", "doc": CFA, "clause": "Schedule 2 §2.2", "page": 3,
        "text": "The Agent's stock is topped up to two months of its allocated volume. Kavita (21 Nov): anything "
                "above two months is excess."},
    "OUTWARD_FROM_SALES": {
        "value": True, "status": "confirmed", "doc": D58, "clause": "Kavita Rao, 21 Nov", "page": None,
        "text": "avg_monthly_outward_packs is unreliable; calculate outward from primary_sales (dispatches incl. "
                "free). Normal demand = dispatches outside scheme lines; months of stock are judged against it."},
    "MIN_RSL_AT_DISPATCH": {
        "value": 0.60, "status": "policy", "doc": POLICY, "clause": "§7.1", "page": 4,
        "text": "Stock billed to a stockist must have RSL of at least 60% of total shelf life on the invoice date."},
    "FLAG_SHORT_DISPATCH": {
        "value": True, "status": "confirmed", "doc": D58, "clause": "Kavita Rao, 20 Nov", "page": None,
        "text": "There are no approved exceptions: flag every dispatch below 60% RSL, don't block it. Stock below 60% "
                "goes out only if the stockist agrees (§7.1)."},
    "BLOCK_DAYS_TO_EXPIRY": {
        "value": 60, "status": "policy", "doc": POLICY, "clause": "§7.1-7.2", "page": 4,
        "text": "C&Fs must not dispatch stock with less than 60 days to expiry; it moves to blocked stock and is "
                "destroyed."},
    "EARLY_WARNING_RSL": {
        "value": 0.70, "status": "confirmed", "doc": D58, "clause": "Kavita Rao, 20 Nov", "page": None,
        "text": "Weekly at 70% RSL is enough. Each RDM gets their own region; Kavita sees all. Decide within a week: "
                "sell first, return, or reallocate."},
    "FEFO_REQUIRED": {
        "value": 1.0, "status": "policy", "doc": CFA, "clause": "Schedule 2 §2.3 and Schedule 4", "page": 3,
        "text": "The WMS proposes the batch in FEFO order; FEFO compliance target 100%, remedy a root cause "
                "report within 7 days. Kavita (18 Nov): the Schedule 4 figures are self-declared; check what was "
                "shipped against what was held."},
    "FEFO_TEST": {
        "value": True, "status": "confirmed", "doc": D58, "clause": "Kavita Rao, 25 Nov", "page": None,
        "text": "For each month, compare the batch each C&F shipped with the oldest batch it held at the previous "
                "month-end. Only batches that can still be billed (§7.1) count as the oldest."},
    "PICK_LIST_FOR_HOOGHLY": {
        "value": 2, "status": "confirmed", "doc": D58, "clause": "Hooghly C&F, 20 Nov", "page": None,
        "text": "FEFO can't be set in the WMS before January. A manual oldest-batch pick list from the tool works; "
                "Pradip picks the flagged lots first and confirms within 2 days."},
    "RETURN_TRANSIT_DAYS": {
        "value": 14, "status": "policy", "doc": CFA, "clause": "Schedule 2 §2.5", "page": 3,
        "text": "No transfers between Agents; the RDM may request a return to the CDC, approved by the Head of "
                "Supply Chain. A return takes 10 to 14 days."},
    "RETURN_RULE": {
        "value": {"min_rsl_after_transit": 0.60, "min_value_per_sku": 500000}, "status": "confirmed", "doc": D58,
        "clause": "Kavita Rao, 22 Nov", "page": None,
        "text": "Return only batches that will still have 60% shelf life after 10 to 14 days in transit, and not "
                "less than ₹5 lakh per SKU, where another C&F has unmet orders for it."},
    "RETURN_NEEDS_HEAD_SC": {
        "value": "Kavita Rao", "status": "policy", "doc": CFA, "clause": "Schedule 2 §2.5", "page": 3,
        "text": "The RDM may request a return to the CDC; the request needs the approval of the Head of Supply Chain "
                "(Kavita Rao, CE-BRF-2026-07 §4, page 2). Anyone else approving a return here records her written "
                "approval."},
    # ---- allocation (Kavita Rao, Vaishali)
    "ALLOCATION_BASIS": {
        "value": 6, "status": "confirmed", "doc": D58, "clause": "Kavita Rao, 20 Nov", "page": None,
        "text": "New shares: ordered packs including free, repeats counted once, over the last six months, with "
                "the scheme spikes smoothed. Reviewed quarterly."},
    "CURRENT_SHARES_FY25": {
        "value": True, "status": "confirmed", "doc": D58, "clause": "Vaishali, 20 Nov; reply of 22 Nov", "page": None,
        "text": "The shares are FY25's, unchanged since; the shares implied by FY25 dispatches are the current split."},
    "REORDER_COUNTED_ONCE": {
        "value": 30, "status": "confirmed", "doc": D58, "clause": "Kavita Rao, 21 Nov", "page": None,
        "text": "The C&F cancels what it can't fill and the stockist orders again (Schedule 2 §2.4): count the "
                "unmet need once. A line within 30 days of a cut line re-asks for the shortfall."},
    # ---- schemes (Arjun Sethi, the CFO)
    "FOC_CAP": {
        "value": 0.03, "status": "policy", "doc": POLICY, "clause": "§4.4", "page": 2,
        "text": "Free goods under all schemes in a quarter, at PTS, must not exceed 3% of the quarter's primary "
                "sales value. Above the cap needs the CFO (§4.3)."},
    "SCHEME_STOCK_NORM": {
        "value": 2.5, "status": "policy", "doc": POLICY, "clause": "§4.5", "page": 3,
        "text": "No scheme on an SKU to a stockist whose closing stock exceeds 2.5 months. Arjun (18 Nov): estimate "
                "it from what the stockist bought against his normal monthly purchases, and label it an estimate."},
    # ---- what the real messages raise (messages/real_messages.json, agent/answers.py)
    "NO_SALEABLE_RETURNS": {
        "value": True, "status": "policy", "doc": POLICY, "clause": "§5.1", "page": 3,
        "text": "No saleable returns. The only returns accepted are non-saleable returns under Section 5 (NE, expired, "
                "BED), received only at the CFA that billed the stock."},
    "TAKE_BACK_TO_ARJUN": {
        "value": True, "status": "confirmed", "doc": D58, "clause": "Arjun Sethi, 20 Nov", "page": None,
        "text": "Promising a stockist that stock will be taken back is not policy (§5.1). Arjun wants to know who is "
                "doing it, so every such message goes to him."},
    "MRP_RISE_PRINTED": {
        "value": True, "status": "policy", "doc": POLICY, "clause": "§6.3", "page": 4,
        "text": "Where a revision raises the MRP, stock already in the trade is sold at the MRP printed on the pack. "
                "The company does not take back stock because of a price revision. Regulatory Affairs confirms each "
                "year whether any relabelling is required."},
    "SUB_STOCKIST_CLAIM_TO_FINANCE": {
        "value": True, "status": "assumed", "doc": "Pilot design", "clause": "our default, until Neha rules", "page": None,
        "text": "A credit note can go only to the stockist the goods were invoiced to (§8.3), so a sub-stockist's stock "
                "can only ever be claimed by, and credited to, that stockist. Whether it qualifies at all the policy "
                "doesn't say: the tool checks the invoice, batch, window and quantity, and Neha rules.",
        "open": "Can a stockist claim near-expiry stock it sold on to a sub-stockist (Om Distributors, 12 Oct)?"},
    "CREDIT_ONLY_TO_INVOICED_STOCKIST": {
        "value": True, "status": "policy", "doc": POLICY, "clause": "§8.3", "page": 4,
        "text": "No scheme, discount or credit note may be offered to any person other than the stockist to whom the "
                "goods are invoiced."},
    "VERIFICATION_IN_REMARKS": {
        "value": True, "status": "policy", "doc": CFA, "clause": "Schedule 2 §2.6 step 4", "page": 3,
        "text": "Carry out a physical verification within 10 working days and record the result in the remarks column."},
    "VERIFIED_BEFORE_CREDIT": {
        "value": True, "status": "policy", "doc": CFA, "clause": "Schedule 2 §2.6 steps 4-5", "page": 3,
        "text": "Only the verified claim goes to Commercial Finance for the credit note. A register claim with a blank "
                "remark hasn't been verified, so approving it needs the C&F's result, recorded in the review: who "
                "checked, when, and the packs found (327 credited claims were credited in part after verification)."},
    "DESTRUCTION_CERTIFICATE": {
        "value": True, "status": "policy", "doc": CFA, "clause": "Schedule 2 §2.6 step 6, §2.7", "page": 4,
        "text": "Verified stock is held in quarantine until destruction. Expired and claimed stock is destroyed once a "
                "month by an SPCB-authorised vendor; a certificate listing every batch and quantity, with the vendor's "
                "manifest, goes to Commercial Finance. QA asked for 12 months of certificates for November (22 Sep)."},
    "CN_HOLDS_UP_PAYMENT": {
        "value": True, "status": "policy", "doc": POLICY, "clause": "§3.3 (page 2), §5.6 (page 4)", "page": None,
        "text": "Credit notes are adjusted against the stockist's outstanding balance in the month they are issued (§3.3), "
                "within 30 days of the claim (§5.6). A late one holds up collections: Matrix Medicos is withholding "
                "payment of current invoices until its claim is credited (10 Sep)."},
    "RETURNS_PROVISION_Q1": {
        "value": {"opening": 2.10e7, "charged": 1.62e7, "utilised": 1.27e7, "closing": 2.45e7, "raised": 0.9e7,
                  "logged_q1": 1.41e7},
        "status": "policy", "doc": "FIN-QBR-FY27Q1-GM Quarterly Business Review", "clause": "§2, §3.2", "page": 2,
        "text": "Provision for returns (Ind AS 115 refund liability), Q1 FY27: opening ₹2.10 cr, charged ₹1.62 cr, "
                "utilised against credit notes ₹1.27 cr, closing ₹2.45 cr. Raised by ₹0.9 cr at the half-year on the "
                "auditors' advice; NE/expiry claims logged ₹1.41 cr; GTN leakage from returns and FOC above 6% of gross."},
    "PROVISION_INPUTS_ONLY": {
        "value": True, "status": "assumed", "doc": "Pilot design", "clause": "our default", "page": None,
        "text": "The tool doesn't set the provision. It gives Finance the inputs from the extracts: claims logged and "
                "credited by quarter, the pending claims by the tool's verdict, and what the desks would stop or recover."},
    "OVERLAY_FROM_HISTORY": {
        "value": 4, "status": "assumed", "doc": "Pilot design", "clause": "our default, for Vaishali's ask of 23 Oct",
        "page": None,
        "text": "Scheme overlay per SKU and C&F = the average of the last four quarter-end months' dispatches above that "
                "C&F's normal (non-scheme) month. It replaces one national number per SKU from Sales; it is history, "
                "not a forecast."},
    "SCHEME_IMPACT_ESTIMATE": {
        "value": True, "status": "assumed", "doc": "Pilot design", "clause": "our default, for Rohan Mehta's ask of 25 Aug",
        "page": None,
        "text": "Expiry impact of a scheme that repeats an earlier one: that quarter's scheme sales of each SKU x the "
                "SKU's NE/expiry claim rate on scheme stock over 30 months. An estimate, and a low one: recent scheme "
                "stock has not reached expiry yet."},
    "EXPIRY_TARGET": {
        "value": 0.01, "status": "confirmed", "doc": D58, "clause": "Rohan Mehta, 25 Nov", "page": None,
        "text": "Expiry returns back towards 1%: NE/expiry claims logged as a % of primary sales at PTS. Split it by "
                "scheme origin and shelf life to show what can be closed and who owns it."},
}

# Region of each C&F, for the weekly early warning (each RDM sees their own; Kavita sees all).
REGIONS = {"CF-N01": "North", "CF-N02": "North", "CF-E01": "East", "CF-S01": "South", "CF-S02": "South",
           "CF-W01": "West"}

# What each remark in the claims register says about the C&F's verification (Schedule 2 §2.6 step 4). The register
# holds only these ten phrases, so a lookup table does it; no model is needed.
REMARK_KINDS = {"names_check": "names what was checked", "generic": "says nothing about what was checked",
                "stockist_word": "the stockist's word only", "duplicate": "flags a duplicate", "none": "no remark"}
REMARK_EVIDENCE = {
    "Stock counted at C&F": "names_check", "Verified against invoice": "names_check",
    "Checked with stockist ledger": "names_check", "Physical verification done": "names_check",
    "Inv ref missing, verified on batch": "names_check",
    "Invoice copy not attached, accepted on stockist ledger": "names_check",
    "Verified": "generic", "OK as per policy": "generic",
    "Party says invoice misplaced": "stockist_word", "Duplicate of earlier claim": "duplicate",
}

# Each C&F agent and the names people use for it in messages (CE-BRF-2026-07 §3: agent, city, territory).
CNF_NAMES = {
    "CF-N01": ("Arvind Pharma Logistics", ["gurugram", "gurgaon", "arvind"]),
    "CF-N02": ("Awadh Medisupply Agencies", ["lucknow", "awadh"]),
    "CF-E01": ("Hooghly Carrying and Forwarding", ["kolkata", "hooghly"]),
    "CF-W01": ("Konkan Healthcare Distribution", ["bhiwandi", "konkan"]),
    "CF-S01": ("Coromandel Pharma Agencies", ["chennai", "coromandel"]),
    "CF-S02": ("Deccan Medilinks", ["hyderabad", "deccan"]),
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
