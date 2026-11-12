"""Your team's system. We call setup(tools) once per run, before the first request, and solve(request_text, tools) once
per request. You find the tools and the limits in TOOLS.md, and the parts that you build in README.md.

You write the code of each function below. The two functions that setup() and solve() call do nothing yet, so the file
runs as it is and files no claim. The other two raise NotImplementedError until you write them.
"""

import csv
import json
import re
import time
from pathlib import Path
from datetime import date, datetime, timedelta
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


_INDEX = None   # the rule index, loaded once per request (each request is its own process)


def rule_index(tools):
    """Load the cached index once. If setup left no index, RuleSearch builds one in memory from the documents."""
    global _INDEX
    if _INDEX is None:
        _INDEX = RuleSearch(tools.cache_dir, tools)
    return _INDEX


def resolve_rule_company(tools, name):
    """The index's (normalized) company for a name the model or the train data uses, or None.

    The train data calls a company by its operator name (e.g. 'DB Regio'), which can differ from the name on its
    documents and form. tools.list_rule_documents(company=...) knows these names and is free, so we ask it when our
    own index does not recognise the name."""
    index = rule_index(tools)
    try:
        listing = tools.list_rule_documents(company=name)
        docs = listing.get("documents") if isinstance(listing, dict) else None
        if docs:
            found = index.resolve_company(docs[0]["company"])
            if found:
                return found
    except Exception:
        pass
    return index.resolve_company(name)


def search_rules(tools, query, company=None, top_k=5, state=None):
    """Return relevant rule passages. For a small company (all its documents fit in one answer) the first search
    returns its COMPLETE rules, so nothing is missed for companies we have never seen."""
    index = rule_index(tools)
    note = None
    if company:
        resolved = resolve_rule_company(tools, company)
        if resolved is None:
            note = (f"No rule documents under the company name '{company}'. Companies with documents: "
                    + ", ".join(sorted(index.company_names.values())) + ". Showing results from all companies.")
            company = None
        else:
            company = index.company_names[resolved]
            full = index.full_text(resolved)
            if full is not None and state is not None:
                if resolved in state["rules_given"]:
                    note = f"The COMPLETE rules of {company} were already given above; reread them. Matching passages:"
                else:
                    state["rules_given"].add(resolved)
                    return {"company": company, "complete_rules": full,
                            "note": f"These are ALL rule documents of {company}. Read every tier, minimum, cause "
                                    "condition and ticket condition; laws and other companies' rules apply only "
                                    "where these documents say so or are silent."}
    passages = index.search(query, company=company, top_k=top_k)
    return {"note": note, "passages": passages} if note else passages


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

    cause_quote = text("Only if the REQUEST itself states the cause of the delay: the exact words from the request. "
                       "Leave out otherwise; then delay_reason must have been asked.")
    ticket_quote = text("Only if the REQUEST itself states the ticket (one through/single/return ticket or separate "
                        "tickets, its type or tariff, or where it was bought): the exact words from the request. "
                        "Leave out otherwise; then ticket_structure must have been asked.")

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
             "Free: it does not use the tool budget, but each turn does count, so batch it with other calls. "
             "With a company, results are limited to that company's documents (a train operator name also works); for a "
             "small company the first call returns its COMPLETE rules. "
             "Omit company to include laws, tariff and cross-border rules.",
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
             "First establish whether the trains share a through ticket. Do not transfer a delay between separate "
             "ticket contracts unless the retrieved rules explicitly protect that connection. "
             "The train on the form is the FIRST late OR CANCELLED train that caused the late arrival: the cancelled "
             "connecting train when the traveler reached the change station in time for it, otherwise the late incoming "
             "train; never the replacement train taken afterwards. "
             "Check for acceptance before considering the claim complete.",
             {"company": company,
              "fields": {"type": "object", "additionalProperties": True,
                         "description": "Field names and values required by this company's get_form result."},
              "cause_quote": cause_quote, "ticket_quote": ticket_quote},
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
              "cause_evidence": text("Required for cause_exclusion: exact words from the request or delay_reason answer establishing the excluded cause. An unknown cause is not evidence."),
              "cause_quote": cause_quote, "ticket_quote": ticket_quote},
             ["company", "reason", "rule"]),
    ]


MODEL = "gpt-6-luna"
MAX_TOOL_RESULT_CHARS = 6000
MAX_RULE_RESULT_CHARS = 13000   # five passages; rule text is what the decision rests on, so we cut it less
MAX_FULL_RULES_CHARS = 34000    # the complete rules of a small company
MAX_MESSAGES_CHARS = 150000     # one model call may carry 200,000 characters; stay well below

# The six companies of the starter code (normalized names). For them we know from the practice set which facts matter.
KNOWN_COMPANIES = {"sbb", "db", "sncf", "ouigo", "trenitalia", "trenord"}
# Of these, the companies whose compensation never depended on the cause of the delay.
NO_CAUSE_COMPANIES = KNOWN_COMPANIES - {"db"}
# The owners of the rule documents in the starter code. Any other owner is a company we have never seen.
KNOWN_RULE_OWNERS = KNOWN_COMPANIES | {"eu", "cross-border", "tilo", "tgv lyria"}
# A generic query, in the four languages, that finds a company's compensation rules when its documents are long.
GENERIC_RULE_QUERY = ("Entschädigung Verspätung Minuten Prozent Fahrpreis Mindestbetrag Ausschluss Ursache "
                      "indemnisation retard compensation delay minimum indennizzo ritardo")
MAX_SECONDS = 150          # the quick score allows 180 s per request
MAX_CONSECUTIVE_ERRORS = 6   # recoverable input errors (unknown station, bad time window) must not end a request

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
note to turn "today" (= the "Date:" line itself), "yesterday", "the day before yesterday", "on Tuesday" into YYYY-MM-DD. If the request gives no day, \
weekday or date for the trip (only the "Date:" line), your FIRST tool call must be ask_traveler(travel_date). Do not \
call find_trains, departures or train_stops with a guessed date, and do not scan several days to find a train that \
matches the story: the traveler's answer is required evidence for the date."""

# Step 2: find the right form and company (who handles the claim, which fields are needed).
P_FORMS = """2. The available claim forms are listed in the system note (list_forms was already called). Call get_form for the \
exact fields before filing.
Which company gets the claim: never guess it from the train type alone (a Regionalbahn, S-Bahn or regional train is \
NOT automatically DB, SNCF or Trenitalia). Look at the operator of the traveler's train in the train data. If it is a \
company other than SBB, DB, SNCF, OUIGO, Trenitalia, Trenord, a system note after the train search names that company \
and gives its rules: the claim then follows THAT company's rules, which may send it elsewhere depending on the ticket \
(who sold it, its type or tariff, e.g. a network or regional tariff ticket handled by another company). For trains of \
the six known railways decide as their rules say (country of the trip, ticket seller); there the operator field can \
name a partner railway (an ICE inside Germany may show SBB) and does not decide the company by itself.
One ticket can give claims with MORE THAN ONE company (one claim per company and ticket): a company's own guarantee \
(e.g. a punctuality promise of a regional operator) can come in addition to the statutory passenger-rights claim with \
another company such as DB. Check what the rules say about this and evaluate each company on its own."""

# Companies outside the starter code: their own documents decide everything.
P_UNSEEN_COMPANIES = """2c. Companies you do not know (any company other than SBB, DB, SNCF, OUIGO, Trenitalia, Trenord): take their \
thresholds, tiers, amounts and conditions ONLY from their own documents, never from another railway or from EU law. \
They can differ a lot: thresholds as low as 10 or \
15 minutes, fixed amounts instead of percentages, 100% tiers, tiers that depend on the CAUSE (e.g. only or more when \
the railway is at fault, such as a technical fault or repair on the train), rules by ticket type, their own minimum \
or maximum. Read their complete rules (search_rules with the company) before any question and before any decision, \
and apply each condition literally. Never decline with another company's 60-minute threshold. For these companies \
ask delay_reason before filing AND before no_claim unless the request states the cause, and ask ticket_structure \
unless the request states the ticket. Their own guarantee can exist IN ADDITION to the statutory claim: after you \
handle it, check whether their rules leave statutory rights in place or send them to another company (e.g. DB); \
if so, that company's claim for the same ticket is evaluated and filed separately, under its own rules."""

# Step 2a: map the ticket. Delay is measured at the FINAL destination, not at a change station.
P_TICKET_MAP = """2a. Identify the ticket's origin, FINAL destination and any change stations. A change station is not the ticket \
destination. For a through ticket, compensation depends on the arrival delay at the FINAL destination, not the \
delay of the incoming train at the change station. Look up the relevant train and recorded destination arrival \
using the train tools (see step 4) BEFORE asking \
ticket_price, delay_reason or payment_preference. Ask only identification facts first if needed to find the train. \
The traveler's approximate delay does not replace the recorded delay. \
For a missed connection, the train on the claim is the incoming train whose recorded arrival was too late for the \
connection: search the first leg, and when a system note lists the trains that arrived too late, choose from them \
(if several fit and the request gives no departure time for that leg, ask departure_time). Never take the first \
train of a line just because it matches the line number. If the traveler names the operator of a train \
(e.g. "in den cantus", "mit der Regiobahn"), the train of that leg is the one of that operator, and a change only \
works if the connecting train leaves after the incoming train has arrived. When the traveler gives a departure time (even a rough \
one like "shortly after half past ten"), search that leg in a window around it and take the train that leaves \
then; a search window must not end before the time you are looking for."""

# Step 2b: separate tickets are separate contracts; one ticket's delay doesn't carry over to the other.
P_SEPARATE_TICKETS = """2b. Establish ticket boundaries BEFORE combining legs. Separate bookings or explicitly separate tickets are \
separate transport contracts, even if bought from the same railway. Use each ticket's own origin, destination, \
price and applicable delay rules. If a delayed train on ticket A causes the traveler to miss an on-time train \
on separate ticket B, do not automatically transfer A's delay or the later replacement arrival to B. Search \
the company's rules on separate tickets and missed connections; only apply connection protection when those \
rules explicitly cover the separate contracts. Otherwise, evaluate A's delay at A's destination and the \
original train on B independently. An on-time train missed because of a separate-ticket delay is not itself \
a delayed or cancelled service. But if the train booked on ticket B was itself CANCELLED (or late), that is ticket B's own \
disruption: ticket B's delay is the actual arrival minus the cancelled train's planned arrival, and the cancelled train \
goes on the form. Do not ask about the replacement journey when it cannot affect compensation \
under those rules. When every ticket is ineligible, record no_claim ONCE with the responsible company; do not \
invent a claim merely because the overall personal journey ended late. If you file a claim for one ticket, never \
call no_claim for the other ticket: no_claim is only for requests where nothing at all is owed.
A request with two trains on the same day in opposite directions (there and back) is a return trip: ask \
ticket_structure unless the request states the ticket, evaluate each direction on its own delay and its own price, and file one claim per late direction."""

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
P_ASK_QUESTIONS = """3b. Order: settle the company, the verified delay and the cause BEFORE the price. If the request already states a \
cause (e.g. people on the track, weather, strike, accident, police, technical fault), search the company's rules for \
that cause first: if it is excluded there, call no_claim with reason cause_exclusion without asking for the price. \
ticket_price is the LAST question, asked only when a claim is otherwise payable (or the minimum payout check needs it).
Ask the traveler for a fact when it (a) feeds your formula, OR (b) decides WHICH company receives the claim, \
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
Ask ticket_structure (not only ticket_seller) for a trip with a change, a missed or cancelled connection or a return \
trip, unless the request states it. Ask ticket_structure or ticket_seller for a cross-border trip, when the company \
is unclear, or when the company's rules depend on the ticket type or seller. A domestic direct trip on one named train \
of SBB, DB, SNCF, OUIGO, Trenitalia or Trenord needs neither. \
Questions are limited: ask a missing fact only if its answer can change this decision or is needed for a \
payable claim. \
Do not use the extra question allowance as a reason to ask irrelevant questions. Do NOT ask about travel_class, \
travelcard, reservation or booking_date unless the rule explicitly depends on it, and NEVER ask payment_preference \
(choose a money payment on the form yourself). Ask one topic at a time, never the same \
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
question if the resulting final delay can qualify.
The train on the claim is the FIRST late or cancelled train that caused the late arrival. Go through the booked trains \
in travel order: (a) if the incoming train arrived too late for the connection (its recorded arrival plus the minimum \
change time is after the connection's planned departure), it is the incoming train; (b) if the incoming train was on \
time or only a few minutes late so the connection was still reachable, and the booked connecting train was CANCELLED \
(or itself late), it is that cancelled or late connecting train. It is never the replacement train taken afterwards. \
A cancelled connection is handled like a missed one: find the cancelled train in the onward search (dep_cancelled or \
arr_cancelled true, planned departure = the time the traveler names), take ITS planned arrival as the planned arrival, \
and the final delay is the actual arrival minus that. A cancelled booked train is a strong sign that a claim is owed; \
do not call no_claim before computing this final delay.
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
The train on the form is the first late or cancelled train that caused the late arrival (step 4: the late incoming \
train, or the cancelled connecting train when the incoming train was on time). If the filing is rejected, fix the \
fields and retry. If the request states the cause or the ticket, pass the exact words as cause_quote / ticket_quote."""

# Step 7: sanity check before no_claim (wrong date or train?), then record no_claim with the company.
P_SANITY_CHECK = """7. Before deciding that nothing is owed, check that the data matches the story. If the traveler says the train was \
late but the data shows it on time, you most likely have the wrong date or train: re-check the date with the calendar \
note and search again. A recorded delay far from the traveler's account (e.g. 16 min recorded against about \
65 reported) is a mismatch ONLY when the date or the train is not pinned down by the request. If the trip date was \
not stated, ask travel_date (never scan days yourself). If the traveler gave the date AND the planned departure \
time or train number and exactly one recorded train matches, that train is the right one: the recorded delay \
stands, even when the traveler's estimate differs. Do not hunt for another train or day, and do not stop without a \
decision: below every threshold means no_claim, otherwise file_claim. \
If no compensation is owed, call no_claim with the company that would receive the claim, \
after verifying rules and train data."""

# Step 8: finish with one short sentence once every claim is filed or no_claim is recorded.
P_FINISH = "8. When every claim is filed and accepted (or no_claim is recorded), reply with one short sentence and no tool call."

# Budget reminder.
P_BUDGET = """You have at most 20 tool calls (search_rules excluded) and only 15 turns, so do not waste them: put independent \
calls in the SAME turn (e.g. search_rules together with find_trains or get_form). Ask ask_traveler topics one per \
turn only when a later question depends on the answer. Deadlines and proof are always satisfied."""

SYSTEM_PROMPT = "\n".join([
    P_ROLE,
    "",
    "Workflow:",
    P_EXTRACT_FACTS,
    P_TRAVEL_DATE,
    P_FORMS,
    P_UNSEEN_COMPANIES,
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


def _clip(result, limit=MAX_TOOL_RESULT_CHARS):
    # Turn a tool result into JSON text for the model.
    # ensure_ascii=False keeps German/French/Italian letters readable; default=str avoids crashes on odd types.
    text = json.dumps(result, ensure_ascii=False, default=str)
    # Cut very long results: every character costs input tokens, and the run has a small cost cap.
    if len(text) > limit:
        text = text[:limit] + "...[truncated]"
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


# ======================================================
# CHECKS IN CODE (they do not depend on the model's care)
# ======================================================

NO_MORE_ANSWERS = "The traveler does not answer any more questions."
SYSTEM_NOTE = "[Note from the system, not from the traveler]\n"


def request_times(text):
    """The clock times the traveler names, as a set of 'HH:MM' (e.g. '6:15', '12h20', '18.02 Uhr').
    Two or more times usually mean two or more trains: a change, a missed connection or a return trip."""
    times = set()
    for h, m in re.findall(r"(?<![\d:.,])([01]?\d|2[0-3])\s?[:hH]\s?([0-5]\d)(?![\d:])", text):
        times.add(f"{int(h):02d}:{m}")
    for h, m in re.findall(r"(?<![\d:.,])([01]?\d|2[0-3])\.([0-5]\d)\s?Uhr", text):
        times.add(f"{int(h):02d}:{m}")
    return times


def _quote_ok(quote, state):
    """True if the model's quote really is in the traveler's request (so it cannot invent a stated fact)."""
    if not isinstance(quote, str):
        return False
    quote = " ".join(_fold(quote).split())
    return len(quote) >= 4 and quote in state["request_folded"]


def remember_trains(name, result, state):
    """Keep every train that a train tool returned: its names, its operator, and the planned departure times at
    which it was cancelled. Returns the operators in this result."""
    operators = []
    rows = result.get("trains") or result.get("departures") or []
    for row in rows if isinstance(rows, list) else []:
        if not isinstance(row, dict) or not row.get("train_id"):
            continue
        train = " ".join(str(row.get("train", "")).casefold().split())
        number = train.split(" ")[-1] if train else ""
        line = " ".join(str(row.get("line") or "").casefold().split())
        entry = state["trains"].setdefault(row["train_id"], {
            "train": row.get("train"), "train_id": row["train_id"], "cancelled_at": set(),
            "keys": {k for k in (train, number, row["train_id"].casefold(),
                                 f"{line} {train}".strip(), f"{line} {number}".strip()) if k}})
        delay = row.get("arr_delay_min")
        if isinstance(delay, (int, float)) and not isinstance(delay, bool):
            entry["arr_delay"] = max(entry.get("arr_delay", 0), int(delay))     # for other_company_note()
        # find_trains / departures rows describe one stop pair; train_stops rows hold a list of stops
        for stop in [row] + [x for x in row.get("stops", []) if isinstance(x, dict)]:
            if stop.get("dep_cancelled") or stop.get("arr_cancelled"):
                planned = str(stop.get("dep_planned") or "")
                if len(planned) >= 16:
                    entry["cancelled_at"].add(planned[11:16])
        if row.get("operator") and row["operator"] not in operators:
            operators.append(row["operator"])
    return operators


def cancelled_booked_trains(state):
    """Trains that were cancelled at a departure time the traveler names: most likely the booked train that failed."""
    return [t for t in state["trains"].values() if t["cancelled_at"] & state["times"]]


def operator_note(tools, state, operators, attach_rules):
    """After a train search: tell the model which company's rules and form belong to each new operator, and for a
    company outside the starter code attach its rules right away (complete if small), saving a search turn."""
    index = rule_index(tools)
    lines, attachments = [], []
    for operator in operators[:8]:
        if operator in state["operators"]:
            continue
        company = resolve_rule_company(tools, operator)
        state["operators"][operator] = company
        # Say nothing about the starter-set companies: the operator field can name a partner railway (an ICE inside
        # Germany may show SBB), so for them the operator alone must not steer the claim.
        if company is None:
            # No company with rule documents fits this operator: say so, so the model does not guess one.
            lines.append(f"- operator '{operator}': matches no company that has rule documents. If, after reading the "
                         "rules, it is still unclear which company handles the claim, ask ticket_seller (who sold the "
                         "ticket / which company) instead of guessing.")
            continue
        if company in KNOWN_RULE_OWNERS:
            continue
        name = index.company_names[company]
        has_form = _fold(name).strip() in state["forms"]
        lines.append(f"- operator '{operator}': a company outside the starter set. Its rules are under '{name}'; "
                     + (f"it has its own claim form '{name}'." if has_form else "it has no claim form under this name, so read the rules for who handles its claims."))
        unseen = company not in KNOWN_RULE_OWNERS
        if unseen and attach_rules and company not in state["rules_attached"] and len(state["rules_attached"]) < 2:
            state["rules_attached"].add(company)
            state["rules_read"] = True
            full = index.full_text(company)
            if full is not None:
                state["rule_text"][_fold(name).strip()] = full
            if full is not None and len(full) <= MAX_FULL_RULES_CHARS:
                state["rules_given"].add(company)
                attachments.append(f"COMPLETE rule documents of '{name}' (a company outside the starter set: apply these "
                                   f"rules literally, not another railway's):\n{full}")
            else:
                passages = index.search(GENERIC_RULE_QUERY, company=name, top_k=5)
                attachments.append(f"Rule passages of '{name}' (a company outside the starter set; its documents are long, "
                                   f"so search_rules with company='{name}' for more):\n" + _clip(passages, MAX_RULE_RESULT_CHARS))
    if not lines:
        return None
    return ("Train operators in this result that are NOT one of SBB, DB, SNCF, OUIGO, Trenitalia, Trenord. If the "
            "traveler's train is one of theirs, the claim follows THEIR rules (which may still send it to another "
            "company depending on the ticket):\n" + "\n".join(lines)
            + ("\n\n" + "\n\n".join(attachments) if attachments else ""))


# Words that name the day of a trip, in the four languages of the requests (compared after _fold(): no accents).
_RELATIVE_DAYS = ("yesterday", "today", "day before yesterday", "gestern", "vorgestern", "heute", "hier", "avant-hier",
                  "aujourd'hui", "ieri", "altro ieri", "altroieri", "oggi")
_WEEKDAY_NAMES = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday",
                  "montag", "dienstag", "mittwoch", "donnerstag", "freitag", "samstag", "sonntag",
                  "lundi", "mardi", "mercredi", "jeudi", "vendredi", "samedi", "dimanche",
                  "lunedi", "martedi", "mercoledi", "giovedi", "venerdi", "sabato", "domenica")


def request_names_trip_day(text):
    """True if the request body (without the "Date:" line, which is the writing day) names the day of the trip:
    a weekday, a relative day (yesterday...), a month name or a numeric date. Used to decide whether travel_date
    must be asked before any train search."""
    lines = text.splitlines()
    body = " ".join(line for i, line in enumerate(lines) if not (i < 5 and re.match(
        r"\s*(date|datum|data)\s*:", _fold(line))))
    folded = " ".join(_fold(body).split())
    words = set(re.findall(r"[a-z']+", folded))
    if any(day in folded for day in _RELATIVE_DAYS if " " in day or "'" in day):
        return True
    if words & {d for d in _RELATIVE_DAYS if " " not in d and "'" not in d}:
        return True
    if words & set(_WEEKDAY_NAMES) or words & set(MONTHS):
        return True
    return bool(re.search(r"\b\d{1,2}[./-]\d{1,2}[./-]\d{2,4}\b|\b\d{4}-\d{2}-\d{2}\b", folded))


_MINUTE_FIGURE = re.compile(r"(\d{1,3})\s*(?:min\b|minuten|minutes|minuti)")
_HOUR_UNIT = r"(?:h\b|std\b|stunden?|hours?|heures?|ore\b|ora\b)"
_HOUR_DIGITS = re.compile(r"(\d{1,2}(?:[.,]\d{1,2})?)\s*" + _HOUR_UNIT)
_NUMBER_WORDS = {"ein": 1, "eine": 1, "einer": 1, "one": 1, "un": 1, "une": 1, "uno": 1, "una": 1, "zwei": 2, "two": 2,
                 "deux": 2, "due": 2, "drei": 3, "three": 3, "trois": 3, "tre": 3}
_HOUR_WORDS = re.compile(r"\b(" + "|".join(_NUMBER_WORDS) + r")\s+" + _HOUR_UNIT)
# Fractions of an hour written as words (no digits), after _fold().
_HOUR_FRACTIONS = {"dreiviertelstunde": 45, "three quarters of an hour": 45, "trois quarts d'heure": 45,
                   "viertelstunde": 15, "quarter of an hour": 15, "quart d'heure": 15, "quarto d'ora": 15,
                   "halbe stunde": 30, "half an hour": 30, "demi-heure": 30, "mezz'ora": 30, "mezzora": 30}


def minute_figures(sentence):
    """All periods a sentence names, in minutes: '15 Minuten', '2 hours', '1,5 Stunden', 'eine Stunde', 'Viertelstunde'."""
    folded = _fold(sentence)
    figures = {int(m) for m in _MINUTE_FIGURE.findall(folded)}
    for m in _HOUR_DIGITS.findall(folded):
        figures.add(round(float(m.replace(",", ".")) * 60))
    for m in _HOUR_WORDS.findall(folded):
        figures.add(_NUMBER_WORDS[m] * 60)
    figures.update(minutes for word, minutes in _HOUR_FRACTIONS.items() if word in folded)
    return figures


def lower_threshold_hints(company, delay, state):
    """Soft check against a wrong decline: sentences of this company's own rules (attached or searched) that name a
    period (minutes or hours) at or below the delay. Only a hint, the model decides; empty when nothing was read."""
    text = state.get("rule_text", {}).get(_fold(company).strip(), "")
    text = text.replace("\\n", "\n")      # search results were stored as JSON text
    hints = []
    for sentence in re.split(r"(?<=[.!?\n])\s+", text):
        if any(5 <= f <= delay for f in minute_figures(sentence)):
            hints.append(" ".join(sentence.split())[:240])
        if len(hints) >= 4:
            break
    return hints


def prefiling_problem(name, args, state):
    """Facts that must be asked (or be stated in the request) before file_claim or no_claim. Returns a message for the
    model, or None when the call may go ahead. Each check fires at most twice, so it can never block a request."""
    if state["questions_closed"]:
        return None
    company = _fold(str(args.get("company", ""))).strip()
    unseen = company not in KNOWN_COMPANIES
    asked = state["answers"]
    action = "filed" if name == "file_claim" else "recorded"

    # No decision without the rules: thresholds, percentages and the minimum payout come from the documents.
    if not state["rules_read"] and state["gates"]["rules"] < 1:
        state["gates"]["rules"] += 1
        return (f"Not {action} yet: you have not read this company's rules in this request. Call search_rules with the "
                "company for its delay thresholds, percentages, minimum payout and exclusions, compare the verified "
                "delay with them, then decide again.")

    # The cause of the delay: needed for a DB claim and for anything with a company we have never seen.
    if name == "file_claim":
        need_cause = company not in NO_CAUSE_COMPANIES
    else:
        need_cause = unseen and args.get("reason") != "cause_exclusion"
    if (need_cause and "delay_reason" not in asked and not _quote_ok(args.get("cause_quote"), state)
            and state["gates"]["cause"] < 2):
        state["gates"]["cause"] += 1
        return (f"Not {action} yet: the cause of the delay is neither asked nor quoted from the request. If the request "
                "itself states the cause, repeat this call with cause_quote = its exact words. Otherwise call "
                "ask_traveler(delay_reason), check the answer against this company's rules, then decide again.")

    # The ticket: needed when the request has several trains, and for a company we have never seen.
    several_trains = len(state["times"]) >= 2
    ticket_known = ("ticket_structure" in asked or ("ticket_seller" in asked and not several_trains)
                    or _quote_ok(args.get("ticket_quote"), state))
    if (unseen or several_trains) and not ticket_known and state["gates"]["ticket"] < 2:
        state["gates"]["ticket"] += 1
        return (f"Not {action} yet: the ticket (one through/return ticket or separate tickets, its type, where bought) "
                "is neither asked nor quoted from the request. If the request itself states it (e.g. 'one ticket for the "
                "whole trip', 'two separate tickets', 'a single ticket', 'return ticket'), repeat this call with "
                "ticket_quote = its exact words. Otherwise call ask_traveler(ticket_structure), apply the answer "
                "(company, ticket boundaries, price), then decide again.")
    # Declining a company we have never seen: its own rules may pay earlier or more than the DB/EU thresholds the model
    # knows (extra tiers, tables, guarantees, tiers that depend on the cause). Once, always: make the model list every
    # tier and test each one, then let it decide. Passages with a short period are added as help when we find them.
    if (name == "no_claim" and unseen and args.get("reason") == "delay_below_threshold"
            and not state["gates"].get("threshold")):
        state["gates"]["threshold"] = 1
        try:
            delay = int(Decimal(str(args.get("final_delay_minutes"))))
        except (InvalidOperation, ValueError):
            delay = None
        hints = lower_threshold_hints(company, delay, state) if delay is not None else []
        cause = state["answers"].get("delay_reason")
        return (f"Not recorded yet: before declining {args.get('company')}, list EVERY tier in this company's own rules "
                "(tables, guarantees and extended passenger-rights sections included): its delay limit, its amount or "
                "percentage, and its conditions (ticket type, cause of the delay, price level). Never use DB or EU "
                f"thresholds for it. Test each tier against the delay ({delay} min)"
                + (f" and the cause the traveler gave ({cause})" if cause else "") + ". If one applies, ask ticket_price "
                "if the price is unknown, then call file_claim. Repeat no_claim only if NO tier applies, and quote the "
                "lowest tier you found in 'rule'."
                + (" Passages with shorter periods: " + " | ".join(hints) if hints else ""))
    return None


def cancelled_train_problem(name, args, state):
    """When the traveler names a train that our searches show as cancelled, make the model face ruling R23 once:
    the cancelled train is usually the train of the claim, and a reason to compute the final delay before declining."""
    candidates = cancelled_booked_trains(state)
    if not candidates or state["gates"]["cancelled"]:
        return None
    listing = "; ".join(f"{t['train']} (cancelled at its planned departure {', '.join(sorted(t['cancelled_at'] & state['times']))}, "
                        f"train_id {t['train_id']})" for t in candidates[:3])
    if name == "no_claim":
        state["gates"]["cancelled"] = True
        return ("Not recorded yet. A train the traveler names was CANCELLED: " + listing + ". The final delay is the "
                "actual arrival at the ticket's destination minus the planned arrival of that cancelled train. Compute it "
                "and file a claim if it reaches a threshold; repeat no_claim only if it truly does not.")
    form_fields = state["train_fields"].get(_fold(str(args.get("company", ""))).strip(), [])
    fields = args.get("fields") if isinstance(args.get("fields"), dict) else {}
    values = [" ".join(str(fields[f]).casefold().split()) for f in form_fields if f in fields]
    if not values or any(v in t["keys"] for v in values for t in candidates):
        return None     # no train field known, or the claim already names the cancelled train
    state["gates"]["cancelled"] = True
    return ("Not filed yet: check the train on the form (the FIRST late or cancelled train that caused the late arrival). "
            "A train the traveler names was CANCELLED: " + listing + ". If the traveler reached that station in time for "
            "it (the incoming train's recorded arrival plus the minimum change time is not after its planned departure), "
            "the cancelled train goes on the form, not the incoming train and never the replacement train. Keep the "
            "incoming train only if it arrived too late for that connection anyway. The planned arrival is the "
            "cancelled train's. Call file_claim again with the right train.")


# ======================================================
# STATION NAMES: "Hannover" -> "Hannover Hbf" (in code, before the call)
# ======================================================
STATIONS_FILE = Path(__file__).resolve().parent.parent / "data" / "stations.csv"
_station_keys = None      # search key -> set of station names, loaded once


def _station_key(text):
    return " ".join(re.sub(r"[^a-z0-9]+", " ", _fold(str(text))).split())


def _load_station_keys():
    global _station_keys
    if _station_keys is None:
        _station_keys = {}
        try:
            with open(STATIONS_FILE, encoding="utf-8", newline="") as f:
                for row in csv.DictReader(f):
                    for key in (row.get("search_keys") or "").split(";"):
                        key = key.strip()
                        if key:
                            _station_keys.setdefault(key, set()).add(row["station"])
        except Exception:
            _station_keys = {}      # no list: the names go to the tool unchanged
    return _station_keys


def resolve_station(name):
    """The full station name for a short one, or the name unchanged when it is already exact or not clear.
    Order: an exact name; then '<name> Hbf' (or 'HB'); then the only station whose name starts with it.
    Several possible stations are never guessed: the tool answers with its own list of suggestions."""
    keys = _load_station_keys()
    key = _station_key(name) if isinstance(name, str) else ""
    if not keys or not key or key in keys:
        return name
    for suffix in (" hbf", " hb"):
        if len(keys.get(key + suffix, ())) == 1:
            return next(iter(keys[key + suffix]))
    names = {n for k, found in keys.items() if k.startswith(key + " ") for n in found}
    return next(iter(names)) if len(names) == 1 else name


def resolve_station_args(name, args):
    """Replace the station arguments of a train search by their full names."""
    fields = {"find_trains": ("origin", "destination"), "departures": ("station",)}.get(name, ())
    return {k: resolve_station(v) if k in fields else v for k, v in args.items()}


STATUTORY_MINUTES = 60      # the EU rule pays from 60 minutes of delay at the destination


def other_company_note(company, state):
    """Once, after the first claim with a company outside the starter set, when a searched train was at least 60
    minutes late at its destination: the company's own guarantee can come in addition to the statutory
    passenger-rights claim with another company (ruling R11). Only a reminder: the model decides."""
    name = _fold(str(company or "")).strip()
    if name in KNOWN_COMPANIES or state["gates"].get("also"):
        return None
    if max((t.get("arr_delay", 0) for t in state["trains"].values()), default=0) < STATUTORY_MINUTES:
        return None
    state["gates"]["also"] = 1
    return (f"Claim with {company} accepted. A searched train was at least {STATUTORY_MINUTES} minutes late. A company's "
            "own guarantee can come IN ADDITION to the statutory passenger-rights claim (25% of the price from 60 "
            "minutes, 50% from 120, with its own minimum) with another company, usually DB for a German trip (one "
            "claim per company and ticket, same first late train). Check once, in DB's rules and in the rules of "
            f"{company}, whether the statutory rights remain or belong to another company. If this ticket also "
            "gives a claim there, get_form for that company and file it; if not, finish. Do not call no_claim.")


def _parse_minute(text):
    """'2026-10-27 09:34' or '2026-10-27 09:36:00' -> datetime, or None."""
    try:
        return datetime.strptime(str(text)[:16], "%Y-%m-%d %H:%M")
    except ValueError:
        return None


def missed_connection_note(result, state):
    """After a train search: for each clock time in the request that could be a connection (a train leaving after the
    searched trains' planned arrival, up to 90 minutes later), list the searched trains that arrived too late for
    it (recorded arrival less than 5 minutes before the connection, or after it). Those are the only trains that
    can have caused the missed connection (ruling R23). Returns a hint for the model, or None."""
    rows = result.get("trains")
    if not isinstance(rows, list):
        return None
    lines = []
    window_end = _parse_minute(result.get("to"))
    for clock in sorted(state["times"]):
        hour, minute = int(clock[:2]), int(clock[3:])
        late = []
        for row in rows:
            if not isinstance(row, dict) or row.get("arr_cancelled"):
                continue
            planned, recorded = _parse_minute(row.get("arr_planned")), _parse_minute(row.get("arr_recorded"))
            if planned is None or recorded is None:
                continue
            connection = planned.replace(hour=hour, minute=minute)
            if timedelta(0) < connection - planned <= timedelta(minutes=90) \
                    and recorded > connection - timedelta(minutes=5):
                late.append(f"{row.get('train')} (planned arrival {planned:%H:%M}, recorded {recorded:%H:%M}, "
                            f"{int((recorded - planned).total_seconds() // 60)} min late)")
        if not late:
            continue
        key = (clock, tuple(late))
        if key in state["late_notes"]:
            continue
        state["late_notes"].add(key)
        if window_end is not None and window_end < window_end.replace(hour=hour, minute=minute):
            # The search stopped before the connection: trains that left later are missing from the result.
            lines.append(f"- For the connection at {clock}: this search only covers departures until {window_end:%H:%M}, "
                         "before the connection, so later trains of the first leg are missing. Do NOT choose a train "
                         f"yet: search the leg up to {clock} (or around the departure time the traveler gives), then "
                         "decide.")
        elif len(late) == 1:
            lines.append(f"- For the connection at {clock}, the only searched train that arrived too late is {late[0]}. "
                         "It is the train that caused the missed connection: use it on the claim.")
        else:
            lines.append(f"- For the connection at {clock}, these searched trains arrived too late: "
                         + "; ".join(late) + ". Several fit, so do NOT pick the first: if the request gives no "
                         "departure time for this leg, ask departure_time to tell which one the traveler took.")
    return ("Missed connection check (done in code from the train data):\n" + "\n".join(lines)) if lines else None


def named_operator_note(result, state):
    """The traveler may name the operator of a train ("... in den cantus nach Melsungen"). After a train search, list
    the trains of that operator, so the model takes that train for the leg and not another train that happens to
    fit the time or the route. Once per list of trains. Returns a hint, or None."""
    rows = result.get("trains")
    if not isinstance(rows, list):
        return None
    named = [r for r in rows if isinstance(r, dict) and r.get("train_id")
             and state["operators"].get(r.get("operator")) and state["operators"][r["operator"]] in state["request_folded"]]
    if not named:
        return None
    key = ("named", tuple(r["train_id"] for r in named))
    if key in state["late_notes"]:
        return None
    state["late_notes"].add(key)
    company = state["operators"][named[0]["operator"]]
    listing = "; ".join(f"{r.get('train')} (planned {str(r.get('dep_planned'))[11:16]} to {str(r.get('arr_planned'))[11:16]}, "
                        f"arrival delay {r.get('arr_delay_min')} min)" for r in named[:6])
    others = [r.get("train") for r in rows if isinstance(r, dict) and r not in named][:4]
    return (f"The traveler names the operator '{company}'. Its trains in this result: {listing}. The train of that leg is "
            "one of these (the traveler's own words decide it), not a train of another operator"
            + (f" such as {', '.join(str(o) for o in others)}" if others else "")
            + ". Also check that the change is possible: the connecting train leaves AFTER the incoming train arrives.")


def station_from_suggestions(wrong, error_text):
    """The tool's "unknown station 'X'; did you mean: A, B, ..." error lists the stations that fit. Pick the one we can
    be sure of: '<X> Hbf' (or 'HB'), else the only suggestion that starts with X. None when it is not clear."""
    match = re.search(r"unknown station '(.*?)'; did you mean: (.*)$", str(error_text), re.S)
    if not match:
        return None
    key = _station_key(wrong)
    suggestions = [x.strip() for x in match.group(2).split(",") if x.strip()]
    for suffix in (" hbf", " hb"):
        found = [x for x in suggestions if _station_key(x) == key + suffix]
        if len(found) == 1:
            return found[0]
    found = [x for x in suggestions if _station_key(x).startswith(key + " ")]
    return found[0] if len(found) == 1 else None


def retry_unknown_stations(name, args, result, tools):
    """A train search that failed with "unknown station" is repeated in code with the station the error suggests
    (at most twice: origin and destination). This costs the repeated tool call but no model turn, and it works when
    data/stations.csv is not readable (e.g. in the sandbox of the grader)."""
    for _ in range(2):
        error = result.get("error") if isinstance(result, dict) else None
        if not isinstance(error, str) or "unknown station" not in error:
            break
        if tools.budget().get("tool_calls_left", 20) < 3:
            break
        wrong = re.search(r"unknown station '(.*?)'", error)
        fixed = station_from_suggestions(wrong.group(1), error) if wrong else None
        fields = [k for k in ("origin", "destination", "station")
                  if wrong and isinstance(args.get(k), str) and _station_key(args[k]) == _station_key(wrong.group(1))]
        if not fixed or not fields:
            break
        args = {**args, fields[0]: fixed}
        result = getattr(tools, name)(**args)
    return result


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
            state["rules_read"] = True
            return search_rules(tools, args.get("query", ""), company=args.get("company"),
                                top_k=int(args.get("top_k") or 5), state=state)

        # never ask the same topic twice (it costs points)
        if name == "ask_traveler":
            topic = args.get("topic")
            if topic in state["answers"]:
                # Reuse the earlier answer without calling the tool again
                return state["answers"][topic] + " (already asked; same answer)"
            # The payment form is not scored, so this question can only use up the question allowance.
            if topic == "payment_preference":
                return ("Not asked (it does not affect the claim). Use the form's value for a money payment "
                        "(bank transfer / refund) if it has one, otherwise any allowed value.")
            # Once the traveler stops answering, every further question only costs points: do not send it.
            if state["questions_closed"]:
                return NO_MORE_ANSWERS + " Decide with what you have."
            result = tools.ask_traveler(topic)
            if result == NO_MORE_ANSWERS:
                state["questions_closed"] = True
                return result + " Decide with what you have."
            # Remember good answers for later repeats
            if not _is_error(result):
                state["answers"][topic] = result if isinstance(result, str) else json.dumps(result)
                if topic == "departure_time" and isinstance(result, str):
                    state["notes"].append(
                        f"The traveler's answer about the departure time: \"{result}\". Convert it to a clock time "
                        "('kurz nach halb elf' = a little after 10:30). Search that leg AGAIN in a window of about 25 "
                        "minutes around it (e.g. 10:25 to 10:50), and take the train that really leaves in that "
                        "window, on the line the traveler named. Never keep a train from an earlier window only "
                        "because it was the last one found.")
            return result

        # All other tools: call the method with the same name on `tools`, using the model's arguments.
        # Only these names are allowed, so the model cannot call anything else.
        if name in ("departures", "find_trains", "train_stops", "list_forms", "get_form",
                    "file_claim", "no_claim"):
            if name in ("file_claim", "no_claim"):
                # A no_claim next to a claim, or a second no_claim, can only lose points (0.5 each).
                if name == "no_claim" and state["claims"] > 0:
                    return {"status": "not_recorded", "note": "A claim is already filed in this request, so no_claim "
                            "must not be called (it is only for requests where nothing at all is owed). Finish."}
                if name == "no_claim" and state["no_claims"] > 0:
                    return {"status": "not_recorded", "note": "no_claim is already recorded for this request. Finish."}
                # Our own checks cost no tool call. Skip them when too few turns are left to ask and decide again.
                left = tools.budget()
                if left.get("model_calls_left", 15) >= 2 and left.get("tool_calls_left", 20) >= 3:
                    problem = prefiling_problem(name, args, state) or cancelled_train_problem(name, args, state)
                    if problem:
                        return {"error": problem, "status": "not_filed" if name == "file_claim" else "not_recorded"}
            # No train search with a guessed date: when the request names no trip day, the traveler must give it first.
            # (Fires at most twice, so it can never block a request; it costs no tool call.)
            if (name in ("departures", "find_trains", "train_stops") and not state["questions_closed"]
                    and not state["date_named"] and "travel_date" not in state["answers"]
                    and state["gates"]["date"] < 2):
                state["gates"]["date"] += 1
                return {"error": "The request names no day for the trip (the Date line is only the writing day). "
                                 "Call ask_traveler(travel_date) first; do not guess or scan dates.",
                        "status": "not_searched"}
            if name == "no_claim":
                problem = validate_no_claim(args, state)
                if problem:
                    return {"error": problem, "status": "not_recorded"}
                # These decision fields belong to our wrapper, not the course tool API.
                args = {"company": args["company"]}
            if name == "file_claim":
                # The quotes belong to our wrapper, not the course tool API.
                args = {"company": args.get("company"), "fields": args.get("fields")}
            # A short station name ("Hannover") becomes its full name ("Hannover Hbf") before the call, in code.
            args = resolve_station_args(name, args)
            # Reading tools give the same answer for the same arguments, so an exact repeat is served from memory:
            # it costs no tool call. (file_claim and no_claim are never repeated this way.)
            key = (name, json.dumps(args, sort_keys=True, default=str))
            if name not in ("file_claim", "no_claim") and key in state["seen"]:
                return state["seen"][key]
            result = getattr(tools, name)(**args)
            if name in ("find_trains", "departures") and _is_error(result):
                result = retry_unknown_stations(name, args, result, tools)
            if name not in ("file_claim", "no_claim") and not _is_error(result):
                state["seen"][key] = result   # keep only good results, so an error can be retried
            # Count a filing only if it worked: no error, and no rejection words in the answer.
            if name in ("file_claim", "no_claim") and not _is_error(result):
                text = json.dumps(result, default=str).lower()
                if not any(w in text for w in ("reject", "invalid", "not accepted")):
                    state["filed"] += 1
                    state["claims" if name == "file_claim" else "no_claims"] += 1
                    if name == "file_claim":
                        note = other_company_note(args.get("company"), state)
                        if note:
                            state["notes"].append(note)
            if name == "search_rules" and not _is_error(result):
                key_company = _fold(str(args.get("company", ""))).strip()
                state["rule_text"][key_company] = state["rule_text"].get(key_company, "") + "\n" + json.dumps(
                    result, ensure_ascii=False, default=str)
            if not _is_error(result) and isinstance(result, dict):
                if name == "get_form":
                    # remember which form fields hold a train, for the cancelled-train check
                    state["train_fields"][_fold(str(args.get("company", ""))).strip()] = [
                        f["name"] for f in result.get("fields", []) if isinstance(f, dict) and f.get("type") == "train"]
                if name in ("departures", "find_trains", "train_stops"):
                    operators = remember_trains(name, result, state)
                    try:
                        note = operator_note(tools, state, operators, attach_rules=name != "departures")
                    except Exception:
                        note = None     # a note is a help, never a reason to fail the request
                    if note:
                        state["notes"].append(note)
                    if name == "find_trains":
                        late_note = missed_connection_note(result, state)
                        if late_note:
                            state["notes"].append(late_note)
                    named_note = named_operator_note(result, state)
                    if named_note:
                        state["notes"].append(named_note)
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
             "Unless the traveler says the trip was 'today' (heute, aujourd'hui, oggi), the trip was earlier. "
             "Resolve relative dates with this calendar:"]
    names = {0: "today, the writing day", 1: "yesterday", 2: "the day before yesterday"}
    for back in range(0, 8):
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
    # get the tool descriptions the model can use
    defs = tool_definitions()
    # Notes for this request: claims filed, answers already given, errors in a row, start time, nudge sent.
    state = {"filed": 0, "answers": {}, "seen": {}, "errors": 0, "start": time.time(), "nudged": False}
    state["request_text"] = request_text
    state.update({
        "claims": 0, "no_claims": 0,            # accepted claims and recorded no_claims
        "request_folded": " ".join(_fold(request_text).split()),
        "times": request_times(request_text),   # clock times the traveler names
        "trains": {}, "operators": {},          # trains and operators seen in train searches
        "forms": set(), "train_fields": {},     # companies with a form; train fields of the forms read
        "rules_given": set(), "rules_attached": set(), "rule_text": {}, "late_notes": set(),
        "gates": {"cause": 0, "ticket": 0, "rules": 0, "cancelled": False, "date": 0},
        "date_named": request_names_trip_day(request_text),   # the request itself says which day the trip was
        "rules_read": False,                    # search_rules was called, or an unseen company's rules were attached
        "questions_closed": False, "notes": [], "last_call_warned": False,
    })
    # Every request needs the list of forms, so we fetch it in code: one tool call, but one model turn saved.
    try:
        forms = tools.list_forms()
        if not _is_error(forms):
            state["seen"][("list_forms", "{}")] = forms
            state["forms"] = {_fold(str(f.get("company", ""))).strip() for f in forms.get("forms", [])}
            note += "\n\nClaim forms available (result of list_forms): " + _clip(forms.get("forms", []), 3000)
    except Exception:
        pass
    # Rule documents of companies that are not in the starter code: name them, so the model knows they exist.
    try:
        unseen = [d for d in rule_index(tools).documents if _fold(d["company"]).strip() not in KNOWN_RULE_OWNERS]
        if unseen:
            note += ("\n\nRule documents of companies outside the starter set (search them with search_rules and the "
                     "company name; they can also hold tariff or network rules that decide who handles a claim):\n"
                     + "\n".join(f"- {d['company']}: {d['title']} ({d['chars']} characters)" for d in unseen[:30]))
    except Exception:
        pass
    messages.append({"role": "user", "content": SYSTEM_NOTE + note})

    # Repeat until a stop rule says we are done
    while not should_stop(messages, tools, state):
        # Near the end of the turn or tool budget with nothing filed: tell the model once to decide now.
        left = tools.budget()
        if (state["filed"] == 0 and not state["last_call_warned"]
                and (left.get("model_calls_left", 15) <= 3 or left.get("tool_calls_left", 20) <= 3)):
            state["last_call_warned"] = True
            messages.append({"role": "user", "content": SYSTEM_NOTE +
                             "You are almost out of turns. Stop searching and asking. Decide with what you have: call "
                             "get_form now if you have not read the form, then file_claim; or call no_claim if nothing "
                             "is owed. A request that ends with neither scores nothing."})
        # Ask the model what to do next
        resp = tools.llm(messages, model=MODEL, tools=defs, max_tokens=2000)
        if not isinstance(resp, dict) or "error" in resp:
            # A failed call is often a network hiccup: try again, twice at most in a request, then stop.
            state["llm_errors"] = state.get("llm_errors", 0) + 1
            if state["llm_errors"] <= 2:
                time.sleep(1)
                continue
            break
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
            # Rule text may be longer than other results; when the conversation is already long, cut everything short.
            limit = MAX_TOOL_RESULT_CHARS
            if call.get("function", {}).get("name") == "search_rules":
                limit = MAX_FULL_RULES_CHARS + 500 if isinstance(result, dict) and "complete_rules" in result else MAX_RULE_RESULT_CHARS
            if sum(len(str(m.get("content") or "")) for m in messages) > MAX_MESSAGES_CHARS:
                limit = 1500
            messages.append({"role": "tool", "tool_call_id": call["id"], "content": _clip(result, limit)})
        # Notes from our own code (operator -> company, rules of an unseen company) follow the tool results.
        if state["notes"]:
            messages.append({"role": "user", "content": SYSTEM_NOTE + "\n\n".join(state["notes"])})
            state["notes"] = []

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
