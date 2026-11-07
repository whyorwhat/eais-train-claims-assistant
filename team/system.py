"""Your team's system. We call setup(tools) once per run, before the first request, and solve(request_text, tools) once
per request. You find the tools and the limits in TOOLS.md, and the parts that you build in README.md.

You write the code of each function below. The two functions that setup() and solve() call do nothing yet, so the file
runs as it is and files no claim. The other two raise NotImplementedError until you write them.
"""

import json
import re
import time
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation

from rule_search import RuleSearch, build_rule_index as _build_rule_index


def setup(tools):
    # We call setup(tools) once per run, before the first request, in a process of its own.
    build_rule_index(tools)


def solve(request_text, tools):
    # We call solve(request_text, tools) once per request, in a new process. You file claims with tools.file_claim,
    # and when nothing is owed, you call tools.no_claim.
    return run_agent(request_text, tools)


def build_rule_index(tools):
    # Your search over the rule documents: you build it here, in setup(), and save it in tools.cache_dir.
    return _build_rule_index(tools)


def search_rules(tools, query, company=None, top_k=5):
    """Load the cached index and return relevant rule passages."""
    index = RuleSearch(tools.cache_dir)
    return index.search(query, company=company, top_k=top_k)


def tool_definitions():
    # How you describe each tool in the starter code, and your own rule search, to the model.
    def text(description):
        return {"type": "string", "description": description}

    def tool(name, description, properties, required):
        return {
            "type": "function",
            "function": {
                "name": name,
                "description": description,
                "parameters": {
                    "type": "object",
                    "properties": properties,
                    "required": required,
                    "additionalProperties": False,
                },
            },
        }

    company = text("Company name returned by list_forms or found in rule documents.")
    date = text("Travel date in YYYY-MM-DD format.")
    from_time = text("Start of the planned departure window, HH:MM.")
    to_time = text("End of the planned departure window, HH:MM.")

    return [
        tool("ask_traveler",
             "Ask about ONE fact that feeds the compensation formula, decides which company gets the claim, or decides whether a "
             "claim is allowed (e.g. delay_reason, ticket_seller or ticket_structure), and that the request does not already state. "
             "Verify the delay at the ticket's FINAL destination before asking price or cause. For missed connections, "
             "ask train_after_missed_connection or arrival_time when the actual onward journey is missing. "
             "If the verified final delay already rules out every applicable "
             "compensation rule, skip facts that cannot change that decision. "
             "When cause exclusions can affect the decision, ask delay_reason before filing; an omitted cause is not an unknown answer. "
             "Do not ask arrival_time to confirm an available recorded destination arrival for a direct trip. "
             "Questions are limited: skip facts that change nothing, do not repeat a topic, and do not ask before reading the rules.",
             {"topic": {
                 "type": "string",
                 "enum": ["travel_date", "departure_time", "route", "ticket_structure",
                          "ticket_seller", "ticket_price", "travel_class", "travelcard",
                          "reservation", "booking_date", "train_after_missed_connection",
                          "arrival_time", "delay_reason", "payment_preference"],
                 "description": "The single topic to ask the traveler about.",
             }}, ["topic"]),
        tool("departures", "Find departures from a station in a planned time window.",
             {"station": text("Departure station name."), "date": date,
              "from_time": from_time, "to_time": to_time},
             ["station", "date", "from_time", "to_time"]),
        tool("find_trains",
             "Find direct trains between two stations and their recorded delays. Search each leg separately for connections. "
             "For an onward leg after a missed connection, start the window at or before the connection's planned departure so the missed train appears.",
             {"origin": text("Departure station name."),
              "destination": text("Arrival station name."), "date": date,
              "from_time": from_time, "to_time": to_time},
             ["origin", "destination", "date", "from_time", "to_time"]),
        tool("train_stops", "Get all stops, planned and recorded times, and cancellations for a train. "
             "You need the train number (e.g. 'ICE 201' or '7853'); if you only know the station and time, use departures first.",
             {"train": text("Train name or number, for example ICE 201."),
              "date": text("Service date when the train started, YYYY-MM-DD.")},
             ["train", "date"]),
        tool("search_rules",
             "Search railway rules using keywords in the documents' language. Returns source passages. "
             "Omit company to include laws and cross-border rules; company filters match document company names exactly, ignoring case and accents.",
             {"query": text("Keywords describing the applicable compensation rule."),
              "company": company,
              "top_k": {"type": "integer", "minimum": 1, "maximum": 10,
                        "description": "Number of passages to return; default 5."}},
             ["query"]),
        tool("list_forms", "List available claim companies and forms, including newly supplied companies.",
             {}, []),
        tool("get_form", "Read a company's form fields, allowed values and instructions before filing.",
             {"company": company}, ["company"]),
        tool("file_claim",
             "File one claim per company and ticket using the exact fields from get_form. "
             "Use the traveler's ticket price and a train found earlier in this request. "
             "Before filing, compare the calculated compensation with the applicable minimum payout in the company's rules. "
             "If it is below that minimum, call no_claim instead. "
             "Before filing, check cause exclusions and ask delay_reason if relevant and not already stated or asked. "
             "A payment_preference answer does not replace a required eligibility answer. "
             "For missed connections, identify the late incoming train that caused the missed connection. "
             "First establish whether the trains share a through ticket. Do not transfer a delay between separate "
             "ticket contracts unless the retrieved rules explicitly protect that connection. "
             "Check for acceptance before considering the claim complete.",
             {"company": company,
              "fields": {"type": "object", "additionalProperties": True,
                         "description": "Field names and values required by this company's get_form result."}},
             ["company", "fields"]),
        tool("no_claim",
             "Record that no compensation is owed with the company that would receive the claim. "
             "This does not submit a compensation claim. Give the rule and the reason for declining. "
             "This includes calculated compensation below the applicable minimum payout in that company's rules. "
             "A short delay at a change station cannot justify delay_below_threshold for a through ticket: "
             "first establish the planned and actual arrival at the ticket's final destination after any missed connection. "
             "First verify the rules, ask for missing decision facts, and look up the train with train_stops "
             "or a complete find_trains result containing at most five trains.",
             {"company": company,
              "reason": {"type": "string", "enum": ["below_minimum", "delay_below_threshold",
                                                     "cause_exclusion", "other_rule_exclusion"]},
              "rule": text("Explain the applicable retrieved rule and why nothing is payable."),
              "compensation_amount": {"type": "number", "minimum": 0,
                                      "description": "Required for below_minimum: calculated compensation, not ticket price."},
              "final_delay_minutes": {"type": "number", "minimum": 0,
                                      "description": "Required for delay_below_threshold: actual minus PLANNED arrival at the ticket's final destination. For a missed connection the planned arrival is that of the originally booked onward train, not of the train taken."},
              "threshold_minutes": {"type": "number", "minimum": 0,
                                    "description": "Required for delay_below_threshold: the lowest delay threshold that applies to this train and ticket."},
              "planned_arrival_train": text("Required for delay_below_threshold: the train whose planned arrival you used."),
              "minimum_payout": {"type": "number", "minimum": 0,
                                 "description": "Required for below_minimum: the rule's minimum payout, in the same currency."},
              "cause_evidence": text("Required for cause_exclusion: exact words from the request or delay_reason answer establishing the excluded cause. An unknown cause is not evidence.")},
             ["company", "reason", "rule"]),
    ]


MODEL = "gpt-6-luna"
MAX_TOOL_RESULT_CHARS = 6000
MAX_SECONDS = 150          # the quick score allows 180 s per request
MAX_CONSECUTIVE_ERRORS = 3

# =============
# SYSTEM PROMPT
# =============

# Role: who the model is and what the overall job is.
P_ROLE = """You are a claims assistant for late trains in Switzerland, Germany, France and Italy. \
A traveler describes a trip. You decide whether compensation is owed and file the claims."""

# Step 1: extract facts. Read what the traveler already said and never ask for it again.
P_EXTRACT_FACTS = """1. Read the request and note which facts it already states (date, route, times, ticket, price, seller). \
Do NOT ask for anything it states."""

# Step 1b: travel date. "Yesterday" etc. is resolved using the calendar note added to the first message.
P_TRAVEL_DATE = """1b. The travel date: the "Date:" line is the day the traveler WROTE, not the day of the trip. Use the calendar \
note to turn "yesterday", "the day before yesterday", "on Tuesday" into YYYY-MM-DD. If the request gives no day, \
weekday or date for the trip (only the "Date:" line), your FIRST tool call must be ask_traveler(travel_date). Do not \
call find_trains, departures or train_stops with a guessed date, and do not scan several days to find a train that \
matches the story: the traveler's answer is required evidence for the date."""

# Step 2: find the right form and company (who handles the claim, which fields are needed).
P_FORMS = "2. list_forms / get_form to see which company handles the claim and the exact fields."

# Step 2a: map the ticket. Delay is measured at the FINAL destination, not at a change station.
P_TICKET_MAP = """2a. Identify the ticket's origin, FINAL destination and any change stations. A change station is not the ticket \
destination. For a through ticket, compensation depends on the arrival delay at the FINAL destination, not the \
delay of the incoming train at the change station. Look up the relevant train and recorded destination arrival \
using the train tools (see step 4) BEFORE asking \
ticket_price, delay_reason or payment_preference. Ask only identification facts first if needed to find the train. \
The traveler's approximate delay does not replace the recorded delay."""

# Step 2b: separate tickets are separate contracts; one ticket's delay doesn't carry over to the other.
P_SEPARATE_TICKETS = """2b. Establish ticket boundaries BEFORE combining legs. Separate bookings or explicitly separate tickets are \
separate transport contracts, even if bought from the same railway. Use each ticket's own origin, destination, \
price and applicable delay rules. If a delayed train on ticket A causes the traveler to miss an on-time train \
on separate ticket B, do not automatically transfer A's delay or the later replacement arrival to B. Search \
the company's rules on separate tickets and missed connections; only apply connection protection when those \
rules explicitly cover the separate contracts. Otherwise, evaluate A's delay at A's destination and the \
original train on B independently. An on-time train missed because of a separate-ticket delay is not itself \
a delayed or cancelled service. Do not ask about the replacement journey when it cannot affect compensation \
under those rules. When every ticket is ineligible, record no_claim with the responsible company; do not \
invent a claim merely because the overall personal journey ended late."""

# Step 3: read the rules before asking anything. search_rules is free (not counted in the tool budget).
# Finds thresholds, percentages, minimum payout and exclusions.
P_SEARCH_RULES = """3. search_rules (free, does not use the tool budget) to find the company's compensation rules, BEFORE you ask the \
traveler anything. Query in the \
documents' language. Find the exact formula: the delay thresholds, the percentages and what they are applied to, \
AND the applicable minimum payout, its currency and any exclusions. If the minimum payout is unclear, search \
again with the company filter and terms such as Mindestbetrag, Bagatellgrenze, minimum payout or montant minimum."""

# Step 3a: eligibility check (cause exclusions: force majeure, strikes, weather)
# plus the early stop: no_claim with delay_below_threshold when the verified delay is under every threshold.
P_ELIGIBILITY_EARLY_STOP = """3a. Check eligibility separately from the amount. If the retrieved passages do not establish the applicable \
cause exclusions, make a separate company-filtered search for them, using terms in the documents' language \
(e.g. außergewöhnliche Umstände, Ausschluss Entschädigung, force majeure, exclusions, circostanze eccezionali). \
A passage containing the percentage and minimum payout alone is not a complete eligibility check.
Before asking further questions, compare the verified delay at the ticket's FINAL destination with ALL \
compensation thresholds applicable to \
the actual train product and ticket. If the verified delay is below every applicable threshold, and the company \
and ticket are established, call no_claim with reason delay_below_threshold. Price, cause and payment cannot \
make that delay qualify: do not ask them just because a claim form contains those fields. Do not apply the \
threshold of another product (e.g. a high-speed train's bonus to an Intercity). This early decision takes \
precedence over the cause-question instructions below; still ask any missing fact that could change the decision. \
This early stop is NOT allowed based only on an intermediate leg's delay. If a connection was missed, resolve \
the onward journey and final arrival first: even a small incoming delay can cause a compensable final delay. \
An unresolved final delay is missing information to investigate, not evidence that nothing is owed."""

# Step 3b: which questions to ask the traveler, and which not to ask.
# "I don't know" is final; an unknown cause alone is not grounds for no_claim.
P_ASK_QUESTIONS = """3b. Ask the traveler for a fact when it (a) feeds your formula, OR (b) decides WHICH company receives the claim, \
OR (c) decides WHETHER a claim is allowed at all, and the request does not already state it. Typical cases: \
ticket_price when the verified delay can qualify and compensation is a share of the price or a payable claim's \
form asks for it; \
delay_reason whenever the rules say compensation depends on the cause (force majeure, strikes, weather, exclusions) \
- ask it before you file or decline WHEN the cause can affect the outcome; skip it if the verified delay already \
rules out compensation regardless of cause, even if cause exclusions exist elsewhere in the rules; \
distinguish NOT STATED AND NOT ASKED from ASKED AND ANSWERED UNKNOWN: if the cause is not stated and you have \
not asked delay_reason yet, you MUST ask it when cause exclusions can affect this decision. Never assume the \
traveler does not know \
just because the initial request omits the cause; \
if the traveler does not know the delay's cause or heard no announcement, treat the cause as unknown. \
An unknown cause alone is NOT grounds for no_claim. Apply a cause-based exclusion only when the reported \
facts match an exclusion in the company's rules. Otherwise, continue with the claim if the other conditions \
are satisfied. Do not ask delay_reason again after an unknown answer; \
ticket_structure or ticket_seller when the trip is international or cross-border, has a change, or the claim could go \
to more than one company (who sold the ticket and whether it is one through ticket decide the company and the \
ticket); \
train_after_missed_connection or arrival_time ONLY when the request or the train data shows a missed connection \
(never for a direct trip with no change); \
departure_time whenever the request gives neither a planned departure time nor a train number: ask it even if a \
search shows only one candidate train, because the traveler's answer is what identifies the train; \
travel_date when the date cannot be worked out. \
Ask ticket_structure or ticket_seller only for a trip with a change, a cross-border trip, or when the company is \
unclear: a domestic direct trip on one named train needs neither. \
Questions are limited: ask a missing fact only if its answer can change this decision or is needed for a \
payable claim. \
Do not use the extra question allowance as a reason to ask irrelevant questions. Do NOT ask about travel_class, \
travelcard, reservation, booking_date \
or payment_preference unless the rule or the form explicitly depends on it. Ask one topic at a time, never the same \
topic twice, and treat "I don't know." as final. Stop asking once the amount, the company and the eligibility \
are settled."""

# Step 4: verify the delay with train data (train_stops / find_trains), including the
# missed-connection procedure and the minimum change times per station.
P_VERIFY_DELAY = """4. Verify the delay with train data: train_stops or find_trains (search each leg of a connection separately). \
Delay = recorded minus planned time, whole minutes rounded down. Use the data's times, not the traveler's memory. \
Apply the following missed-connection procedure only within one through-ticket contract or where the retrieved \
rules establish protection across separate contracts; otherwise use the separate-ticket evaluation in step 2b.
For a missed connection on a through ticket: look up the originally planned onward train to establish the \
planned arrival at the final destination. Search the onward leg with a window that STARTS AT OR BEFORE the connection's \
planned departure (the time the traveler gives, or the incoming train's planned arrival at the change station), \
never after the late arrival: a window that starts later hides the missed train, and you would then use the wrong \
train's planned arrival. First note the missed train and its planned arrival; only then look at the trains after it. If not already stated, ask train_after_missed_connection (or arrival_time \
if it resolves the actual onward journey). Look up the train actually taken and its recorded final arrival. \
Calculate final delay as ACTUAL onward arrival minus ORIGINALLY PLANNED onward arrival; never use only the \
incoming train's delay or the replacement train's own arr_delay_min. The PLANNED arrival always belongs to the \
originally booked onward train (the one the traveler missed), never to the train actually taken: if the traveler \
took a later train, its own planned arrival (and its own arr_delay_min) is irrelevant. Worked pattern: missed train \
planned 21:15; train taken arrived 23:01 -> final delay 106 min, even though the train taken was only 46 min late \
against its own timetable. If the traveler only states an arrival time, use that as the ACTUAL arrival and still \
subtract the missed train's planned arrival. Ask ticket_price and any required cause \
question if the resulting final delay can qualify. Keep the late incoming train as the train on the claim.
For a direct trip with a recorded arrival at the ticket destination, do not ask arrival_time to confirm or \
override it, even if the traveler estimated a different delay. If the train identity is genuinely uncertain, \
resolve the identity with date, route and planned departure searches rather than asking for a remembered arrival. \
When the request has no planned departure time or train number, ask departure_time. NEVER choose the \
train because its recorded delay matches the traveler's estimate: that is circular and ignores the real train. \
Use arrival_time only when the relevant recorded destination arrival is unavailable or the actual onward \
journey after a missed connection or cancellation remains unresolved.
For a missed connection, the minimum change time is 5 min unless: Bern/Lausanne/Brig/Lugano 5; Basel SBB/Zuerich HB 7; \
Geneve/Frankfurt Hbf/Strasbourg/Stuttgart Hbf 8; Milano C./Muenchen Hbf/Lyon Part Dieu/Torino PS/Bologna C./Firenze SMN 10; \
Paris stations/Roma Termini 15. If the traveler does not know the train taken after, use the first direct train that \
leaves at least the minimum change time after the late arrival (never a cancelled one)."""

# Step 5: compute the compensation from the price paid, in the currency paid.
P_COMPUTE = """5. Compute the amount under the company's rules from the price the traveler paid, in the currency paid. \
Select ONE tier: the highest threshold that the verified final delay in whole minutes REACHES, using the rule's exact \
boundary wording (from / over / at least). A delay below the higher threshold gets only the lower tier. \
Before calling file_claim or no_claim, write one line: "final delay = X min -> tier Y% (threshold Z) x price P = amount A; \
minimum M". Then act on it."""

# Step 5b: compare the compensation (not the ticket price) with the company's minimum payout.
# Below the minimum -> no_claim; at or above -> file_claim.
P_MINIMUM_PAYOUT = """5b. BEFORE filing, compare the calculated COMPENSATION (not the ticket price) with the applicable minimum payout \
found in the company's rules, following their rounding and boundary conditions. A qualifying delay alone does \
not guarantee a payout. If the compensation is below the minimum, do NOT file a claim: call no_claim(company) \
after verifying the required train data and missing decision facts. Do not round the compensation up to the minimum. \
For example, if the rules say amounts below EUR 4 are not paid, EUR 11.90 at 25% gives EUR 2.98, so call no_claim. \
Apply the actual company's rule; do not assume every company has the same minimum. \
The minimum check is mandatory on EVERY payable-looking claim: if you have not yet found the minimum payout in the \
rules, search for it now. If A < M in your calculation line, your next tool call MUST be no_claim with reason \
below_minimum, compensation_amount and minimum_payout, never file_claim.
If compensation meets the applicable minimum and no exclusion is established, use file_claim, not no_claim. \
For example, EUR 16.90 at 25% gives EUR 4.23, which meets a EUR 4 minimum."""

# Step 5c: pre-filing checklist. delay_reason must already have been asked when exclusions apply.
P_PRE_FILING_CHECK = """5c. Before file_claim, review each missing fact needed for the amount, company or eligibility. Each must already \
have an ask_traveler answer, including an explicit unknown answer where applicable. In particular, if cause \
exclusions apply and the request gives no cause, ask delay_reason BEFORE filing, even when the price, train and \
amount are already known. Asking payment_preference does not satisfy this requirement."""

# Step 6: file once per company and ticket, with the first late train. If rejected, fix the fields and retry.
P_FILE_CLAIM = """6. Only if compensation is payable after step 5b, file_claim once per company and ticket, for the total amount, \
with the exact fields from get_form. \
The train on the form is the first late or cancelled train that caused the late arrival (for a missed connection, \
the late incoming train). If the filing is rejected, fix the fields and retry."""

# Step 7: sanity check before no_claim (wrong date or train?), then record no_claim with the company.
P_SANITY_CHECK = """7. Before deciding that nothing is owed, check that the data matches the story. If the traveler says the train was \
late but the data shows it on time, you most likely have the wrong date or train: re-check the date with the calendar \
note and search again. A recorded delay far from the traveler's account (e.g. 16 min recorded against about \
65 reported) is a mismatch: do NOT call no_claim on it. If the trip date was not stated, ask travel_date (never \
scan days yourself); otherwise search the neighbouring days and the other trains of that route. Record no_claim for \
a mismatch only after that. \
If no compensation is owed, call no_claim with the company that would receive the claim, \
after verifying rules and train data."""

# Step 8: finish with one short sentence once every claim is filed or no_claim is recorded.
P_FINISH = "8. When every claim is filed and accepted (or no_claim is recorded), reply with one short sentence and no tool call."

# Budget reminder.
P_BUDGET = """You have at most 20 tool calls (search_rules excluded), so do not waste them. \
Deadlines and proof are always satisfied."""

SYSTEM_PROMPT = "\n".join([
    P_ROLE,
    "",
    "Workflow:",
    P_EXTRACT_FACTS,
    P_TRAVEL_DATE,
    P_FORMS,
    P_TICKET_MAP,
    P_SEPARATE_TICKETS,
    P_SEARCH_RULES,
    P_ELIGIBILITY_EARLY_STOP,
    P_ASK_QUESTIONS,
    P_VERIFY_DELAY,
    P_COMPUTE,
    P_MINIMUM_PAYOUT,
    P_PRE_FILING_CHECK,
    P_FILE_CLAIM,
    P_SANITY_CHECK,
    P_FINISH,
    "",
    P_BUDGET,
])


def _clip(result):
    # Turn a tool result into JSON text for the model.
    # ensure_ascii=False keeps German/French/Italian letters readable; default=str avoids crashes on odd types.
    text = json.dumps(result, ensure_ascii=False, default=str)
    # Cut very long results: every character costs input tokens, and the run has a small cost cap.
    if len(text) > MAX_TOOL_RESULT_CHARS:
        text = text[:MAX_TOOL_RESULT_CHARS] + "...[truncated]"
    return text


def _is_error(result):
    # The tools report problems as a dict like {"error": "reason"}.
    return isinstance(result, dict) and "error" in result


def validate_no_claim(args, state):
    """Validate the model's reason before making an irreversible scored declaration."""
    reason = args.get("reason")
    if reason not in ("below_minimum", "delay_below_threshold", "cause_exclusion", "other_rule_exclusion"):
        return "Choose a specific no_claim reason. Use file_claim to request payable compensation."
    if not isinstance(args.get("rule"), str) or not args["rule"].strip():
        return "Explain the retrieved rule that establishes no compensation is payable."
    if reason == "below_minimum":
        try:
            amount = Decimal(str(args["compensation_amount"]))
            minimum = Decimal(str(args["minimum_payout"]))
        except (KeyError, InvalidOperation, ValueError):
            return "Provide compensation_amount and minimum_payout in the same currency."
        if not amount.is_finite() or not minimum.is_finite() or amount < 0 or minimum < 0:
            return "Amounts must be finite and non-negative."
        if amount >= minimum:
            return "Compensation meets the minimum. Complete eligibility checks and use file_claim if eligible."
    # Declining because the delay is under the compensation threshold (the same idea as the below_minimum check above):
    # the model must give the numbers behind its decision, so we can reject an inconsistent one.
    if reason == "delay_below_threshold":
        # Both numbers are required and must be readable as numbers (a missing or non-numeric value is an error).
        try:
            delay = Decimal(str(args["final_delay_minutes"]))
            threshold = Decimal(str(args["threshold_minutes"]))
        except (KeyError, InvalidOperation, ValueError):
            return "Provide final_delay_minutes, threshold_minutes and planned_arrival_train."
        # The model must name the train whose planned arrival it used. This makes it face the choice (after a missed
        # connection it must be the originally booked onward train); we cannot check that the choice is right.
        if not isinstance(args.get("planned_arrival_train"), str) or not args["planned_arrival_train"].strip():
            return "Name planned_arrival_train. For a missed connection it is the originally booked onward train, not the train taken."
        # Sanity limits: no infinity/NaN, no negative delay, and a threshold of 0 would make every delay "reach" it.
        if not delay.is_finite() or not threshold.is_finite() or delay < 0 or threshold <= 0:
            return "Delay and threshold must be finite numbers."
        # The core check: if the model's own delay reaches the threshold, declining contradicts itself.
        if delay >= threshold:
            return "The delay reaches the threshold. Compute the amount and use file_claim if eligible."
    if reason == "cause_exclusion":
        evidence = args.get("cause_evidence")
        if not isinstance(evidence, str) or not evidence.strip():
            return "Quote the traveler's excluded cause; ask delay_reason if the cause is missing."
        evidence = " ".join(_fold(evidence).split())
        unknown = ("don't know", "do not know", "unknown", "no announcement", "heard no",
                   "keine durchsage", "nicht bekannt", "weiss nicht", "weiß nicht",
                   "je ne sais pas", "pas entendu", "aucune annonce", "non so", "non ho sentito")
        if any(phrase in evidence for phrase in unknown):
            return "An unknown cause is not an exclusion. Use file_claim if other conditions are satisfied."
        sources = [state.get("request_text", ""), state["answers"].get("delay_reason", "")]
        if not any(evidence in " ".join(_fold(source).split()) for source in sources):
            return "The excluded cause must come from the traveler, not from a rule's example."
    return None


def dispatch(call, tools, state):
    """
    Run one model tool call and return a JSON-able result
    """
    # The model's call looks like {"id": ..., "function": {"name": ..., "arguments": "<json text>"}}.
    fn = call.get("function", {})
    name = fn.get("name")

    # Arguments arrive as JSON text: parse them, and require a JSON object (a dict).
    # On failure, send the error back to the model as the tool result, so it can try again
    try:
        args = json.loads(fn.get("arguments") or "{}")
        if not isinstance(args, dict):
            raise ValueError("arguments must be an object")
    except Exception as e:
        return {"error": f"invalid arguments: {e}"}

    try:
        # Rule search runs on our own local index. 
        # It is free: it does not use the 20 tool calls.
        if name == "search_rules":
            return search_rules(tools, args.get("query", ""), company=args.get("company"),
                                top_k=int(args.get("top_k") or 5))

        # never ask the same topic twice (it costs points)
        if name == "ask_traveler":
            topic = args.get("topic")
            if topic in state["answers"]:
                # Reuse the earlier answer without calling the tool again
                return state["answers"][topic] + " (already asked; same answer)"
            result = tools.ask_traveler(topic)
            # Remember good answers for later repeats
            if not _is_error(result):
                state["answers"][topic] = result if isinstance(result, str) else json.dumps(result)
            return result

        # All other tools: call the method with the same name on `tools`, using the model's arguments.
        # Only these names are allowed, so the model cannot call anything else.
        if name in ("departures", "find_trains", "train_stops", "list_forms", "get_form",
                    "file_claim", "no_claim"):
            if name == "no_claim":
                problem = validate_no_claim(args, state)
                if problem:
                    return {"error": problem, "status": "not_recorded"}
                # These decision fields belong to our wrapper, not the course tool API.
                args = {"company": args["company"]}
            # Reading tools give the same answer for the same arguments, so an exact repeat is served from memory:
            # it costs no tool call. (file_claim and no_claim are never repeated this way.)
            key = (name, json.dumps(args, sort_keys=True, default=str))
            if name not in ("file_claim", "no_claim") and key in state["seen"]:
                return state["seen"][key]
            result = getattr(tools, name)(**args)
            if name not in ("file_claim", "no_claim") and not _is_error(result):
                state["seen"][key] = result   # keep only good results, so an error can be retried
            # Count a filing only if it worked: no error, and no rejection words in the answer.
            if name in ("file_claim", "no_claim") and not _is_error(result):
                text = json.dumps(result, default=str).lower()
                if not any(w in text for w in ("reject", "invalid", "not accepted")):
                    state["filed"] += 1
            return result

        return {"error": f"unknown tool {name}"}
    except TypeError as e:          # wrong or missing argument names
        return {"error": f"bad arguments for {name}: {e}"}
    except Exception as e:
        # Any other failure goes back to the model as an error result.
        # The budget/time limit errors are not caught here, so they still end the request.
        return {"error": f"{name} failed: {e}"}


# Month and weekday names in the four languages of the requests, for the "Date:" line at the top.
# One row per month: the number, then the names in English, German, French and Italian.
# The names have no accents and are lowercase, because _fold() removes accents before we look a name up.
MONTH_TABLE = {
    1:  ("january",   "januar",    "janvier",   "gennaio"),
    2:  ("february",  "februar",   "fevrier",   "febbraio"),
    3:  ("march",     "marz",      "mars",      "marzo"),
    4:  ("april",     "april",     "avril",     "aprile"),
    5:  ("may",       "mai",       "mai",       "maggio"),
    6:  ("june",      "juni",      "juin",      "giugno"),
    7:  ("july",      "juli",      "juillet",   "luglio"),
    8:  ("august",    "august",    "aout",      "agosto"),
    9:  ("september", "september", "septembre", "settembre"),
    10: ("october",   "oktober",   "octobre",   "ottobre"),
    11: ("november",  "november",  "novembre",  "novembre"),
    12: ("december",  "dezember",  "decembre",  "dicembre"),
}
# name -> month number, used by written_date()
MONTHS = {name: number for number, names in MONTH_TABLE.items() for name in names}
WEEKDAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]


def _fold(text):
    # lowercase without accents, so "März", "février" and "mercoledì" match the tables above
    import unicodedata
    text = unicodedata.normalize("NFKD", text).casefold()
    return "".join(c for c in text if not unicodedata.combining(c))


def written_date(request_text):
    """The day the traveler wrote the request, from a line that starts with "Date:", "Datum:" or "Data:", or None.

    Only a labelled line counts: a date in the body ("I travelled on 20 October 2026") is a travel date,
    not the writing date, so we must not take it as the anchor for "yesterday".
    """
    for line in request_text.splitlines()[:5]:
        folded = _fold(line)
        if not re.match(r"\s*(date|datum|data)\s*:", folded):
            continue
        m = re.search(r"(\d{1,2})\.?\s+([^\W\d_]+)\s+(\d{4})", folded)
        if m and m.group(2) in MONTHS:
            try:
                return date(int(m.group(3)), MONTHS[m.group(2)], int(m.group(1)))
            except ValueError:
                return None
    return None


MONTH_NAMES = ["January", "February", "March", "April", "May", "June", "July", "August", "September",
               "October", "November", "December"]


def with_date_line(request_text):
    """If the message has no "Date:" line (e.g. a live chat message), put today's date from the system clock
    at the top, in the same format as the practice requests, so written_date() can read it.

    Returns (text, added), where added says that we used the clock."""
    if written_date(request_text) is not None:
        return request_text, False
    today = date.today()
    line = f"Date: {WEEKDAYS[today.weekday()]}, {today.day} {MONTH_NAMES[today.month - 1]} {today.year}"
    return line + "\n\n" + request_text, True


def date_note(request_text):
    """A small calendar of the days before the writing day, so the model can resolve "yesterday",
    "the day before yesterday" or "last Monday" without doing date arithmetic itself (ruling R1)."""
    day = written_date(request_text)
    if day is None:
        # Safety net only: run_agent adds a Date line first, so this should not happen.
        return ("The request has no writing date. If the traveler gives an explicit date (e.g. '20 October'), "
                "use it. If the date is relative ('yesterday', 'on Monday') or missing, ask travel_date: do not guess.")
    lines = [f"The request was WRITTEN on {WEEKDAYS[day.weekday()]} {day.isoformat()}. "
             "This is not the travel date: the trip was earlier. Resolve relative dates with this calendar:"]
    names = {1: "yesterday", 2: "the day before yesterday"}
    for back in range(1, 8):
        d = day - timedelta(days=back)
        label = names.get(back, f"{back} days earlier")
        lines.append(f"- {WEEKDAYS[d.weekday()]} {d.isoformat()} ({label})")
    lines.append("A weekday name alone (e.g. 'on Monday', 'last Tuesday') means the most recent such day BEFORE the writing day. "
                 "If the traveler gives an explicit date (e.g. '20 October'), use that date instead.")
    return "\n".join(lines)


def run_agent(request_text, tools):
    # A message without a "Date:" line gets today's date from the system clock, so the date logic below always works.
    request_text, _ = with_date_line(request_text)
    # The conversation so far: the instructions, then the traveler's request.
    messages = [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": request_text},
    ]
    # Add the calendar of the days before the writing day, worked out in code (dates are easy to get wrong).
    note = date_note(request_text)
    if note:
        messages.append({"role": "user", "content": "[Note from the system, not from the traveler]\n" + note})
    # get the tool descriptions the model can use
    defs = tool_definitions()
    # Notes for this request: claims filed, answers already given, errors in a row, start time, nudge sent.
    state = {"filed": 0, "answers": {}, "seen": {}, "errors": 0, "start": time.time(), "nudged": False}
    state["request_text"] = request_text

    # Repeat until a stop rule says we are done
    while not should_stop(messages, tools, state):
        # Ask the model what to do next
        resp = tools.llm(messages, model=MODEL, tools=defs, max_tokens=2000)
        if not isinstance(resp, dict) or "error" in resp:
            break   # the model call failed: stop
        msg = resp["choices"][0]["message"]
        messages.append(msg)    # unchanged: keeps encrypted_reasoning???

        # Tool calls the model wants us to run (empty if it just wrote text)
        calls = msg.get("tool_calls") or []
        if not calls:
            # The model thinks it is done. If nothing was filed, remind it once and keep going
            if state["filed"] == 0 and not state["nudged"]:
                state["nudged"] = True
                messages.append({"role": "user", "content":
                                 "Nothing is filed yet. Call file_claim, or no_claim if nothing is owed."})
                continue
            break

        # Run each requested tool and give the result back to the model.
        for call in calls:
            result = dispatch(call, tools, state)
            # Count errors in a row: +1 on an error, back to 0 on a success.
            state["errors"] = state["errors"] + 1 if _is_error(result) else 0
            # The tool message must carry the same id as the call it answers.
            messages.append({"role": "tool", "tool_call_id": call["id"], "content": _clip(result)})

    # Return the model's last text, only for our own logs (it is not graded)
    last = messages[-1]
    return last.get("content") if last.get("role") == "assistant" else None


def should_stop(messages, tools, state):
    """
    Stop when out of budget, out of time, or stuck in errors. 
    The model ending its turn is handled in run_agent.
    """
    # Too much time used
    if time.time() - state["start"] > MAX_SECONDS:
        return True
    # Too many errors in a row
    if state["errors"] >= MAX_CONSECUTIVE_ERRORS:
        return True
    left = tools.budget()   # free call: how many model and tool calls remain
    # No model calls left
    if left.get("model_calls_left", 1) <= 0:
        return True
    # No tool calls left and something is already filed: nothing more to do
    if left.get("tool_calls_left", 1) <= 0 and state["filed"] > 0:
        return True
    return False
