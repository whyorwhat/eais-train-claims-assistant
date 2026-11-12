# Changelog: problem and solution per commit

Newest first.

---

## 12/11/2026 - Take the train of the operator that the traveler names

**Problem (NV08).** Petra's request (DB Flexpreis Göttingen to Melsungen EUR 38.40, ICE 15:02 to Kassel-Wilhelmshöhe, "dort in den cantus nach Melsungen umgestiegen", "fast eine Stunde zu spät"). We expected no claim and a `no_claim` for DB. The assistant filed EUR 9.60 on ICE 589 (-0.5 for the claim, and the request got no points).

**Cause.** The search Kassel-Wilhelmshöhe to Melsungen (15:15 to 17:00) returned several trains. The model took RT 20523 (planned 15:23 to 15:52, 68 min late, operator "RT"): it leaves only 2 minutes after the ICE arrives (planned 15:21), so no one can change onto it, and its operator is not the cantus that the traveler named. The traveler's "almost an hour" fits the cantus train, whose delay is below 60 minutes, so nothing is owed. The cantus was in the result (a note about its rules was attached), but nothing linked the traveler's word to that train.

**Solution.** In `team/system.py`: after a train search, `named_operator_note()` finds the trains whose operator maps to a company whose name is in the request ("cantus"), and adds a one-time system note listing them (planned times and arrival delay). It says the train of that leg is one of them and not a train of another operator, and that the connecting train must leave after the incoming train arrives. Step 2a of the prompt says the same. It is a hint, the model decides.

**Check.** Not run, and the explanation above comes from the trace (the result text was cut off), so it is not confirmed. The change is untested; a rerun of this request and a full practice run are needed.

---

## 12/11/2026 - Use the traveler's departure time to pick the first-leg train after a missed connection

**Problem.** Felix request again (S28 Düsseldorf-Bilk to Düsseldorf Hbf, missed the 10:40 RE 1 to Düren, EinzelTicket NRW EUR 25.80). The company (DB) and the amount (EUR 6.45) were right now, but the claim named train R 77183 and we expected 77185 (-1). The traveler had answered "kurz nach halb elf" for the S28.

**Cause.** The first search for the S28 covered 08:00 to 10:30, so S28 trains leaving after 10:30 (the real one, 77185) were not in the result. The missed-connection note then listed only a train from that incomplete result, and after the traveler's answer the model did not search again around 10:30 but kept the last S28 it had found (it even called `train_stops` on 77183).

**Solution.** In `team/system.py`: (1) `missed_connection_note()` now checks the end of the searched window: when the window ends before the connection (here 10:30 before 10:40) it does not name a train, and tells the model that later trains are missing and to search up to the connection time before it decides. (2) After the traveler answers `departure_time`, a system note gives the answer, asks the model to convert it to a clock time and to search that leg again in a window of about 25 minutes around it, taking the train that really leaves then, on the named line. (3) Step 2a of the prompt says the same: use the departure time the traveler gives (even a rough one), and a search window must not end before the time looked for.

**Check.** Not run. The change is untested; a rerun of the Felix request, then a full practice run with the missed-connection requests (e.g. P014 and P038), are needed.

---

## 12/11/2026 - Repeat a train search with the station that the "unknown station" error suggests

**Problem.** Leonie request (S28 Wuppertal Hbf to Neuss): the model searched "Neuss" and got `unknown station 'Neuss'; did you mean: Neuss Hbf, ...`, so it lost a tool call and a model turn, and the request later ran out of turns. The earlier change "Resolve short station names in code" did not help in the quick score.

**Cause.** That change reads `data/stations.csv` next to `team/`. The grader runs the system in a sandbox that mounts only the system folder, `p2/` and `topics.json` (`p2/isolation.py`), so the file is not readable there and the names went to the tool unchanged.

**Solution.** In `team/system.py`: when `find_trains` or `departures` returns `unknown station 'X'; did you mean: ...`, `retry_unknown_stations()` repeats the call in code with the station that the error suggests: "<X> Hbf" (or "HB") if it is in the suggestions, otherwise the only suggestion that starts with X. If it is not clear, nothing is guessed and the model gets the error as before. At most two repeats (origin and destination), and only with at least 3 tool calls left. It costs the repeated tool call but no model turn, and it needs no file. The `stations.csv` lookup stays as the first step where the file can be read.

---

## 12/11/2026 - Remind about the statutory claim whenever the delay is 60 minutes or more

**Problem (Y04).** Regiobahn request again (Daniel, VRR EinzelTicket price level C EUR 19.80, 64 min late). We expected two claims: Regiobahn EUR 3.80 and DB EUR 4.95 (25% of 19.80), both on train 77271. The assistant filed only the Regiobahn claim (-1 for the missing DB claim), although in its own text it had worked out "the separate statutory formula would be 25% of 19.80 = 4.95".

**Cause.** The reminder added in "A company's own guarantee can come in addition to the statutory claim" only fired when the company's rules contained words like "unberührt" or "zusätzlich". Those words were not in the Regiobahn text, so after the accepted claim nothing reminded the model, and it finished.

**Solution.** In `team/system.py`: `remember_trains()` now keeps the largest recorded arrival delay of each searched train (`arr_delay`). `other_company_note()` no longer looks for words in the rules: after the first accepted claim with a company outside the starter set, if a searched train was at least 60 minutes late, it adds a one-time system note. The note says that the statutory claim (25% from 60 minutes, 50% from 120, own minimum), usually with DB, can come in addition to the company's own guarantee, with the same first late train. It tells the model to check DB's rules and the company's rules once, to get the form and file that claim if the ticket gives one, and otherwise to finish. A delay under 60 minutes gives no note, so single-claim requests such as AG01 to AG03 (16, 29 and 43 min) are not touched.

---

## 12/11/2026 - Always ask once for every tier before declining a company outside the starter set

**Problem (AG03).** agilis request (Markus, single ticket EUR 25.60, Ingolstadt to Ulm, 29 min late, technical fault on the train). We expected one claim with agilis for EUR 12.80 (50%) on train 84286. The assistant recorded `no_claim` with the 60 min / 25% scheme (-1 and -0.5). The same failure as AG01 and AG02.

**Cause.** The previous soft check only fired when `lower_threshold_hints()` found a sentence with a number next to a unit of time. It did not fire here, most likely because the tiers sit in a table or list where the unit is in the header, so the decline went through although the agilis rules were attached in full.

**Solution.** In `team/system.py`, `prefiling_problem()`: for `no_claim` with `delay_below_threshold` for a company outside the starter set, the first call is always sent back once (after the cause and ticket checks). The message asks the model to list every tier of the company's own rules (tables, guarantees, extended passenger rights), with its delay limit, amount and conditions (ticket type, cause, price level), to test each against the delay and the cause the traveler gave, never to use DB or EU thresholds, to ask `ticket_price` and file if one applies, and to repeat `no_claim` only if none applies, quoting the lowest tier in `rule`. The passages with shorter periods from `lower_threshold_hints()` are added when found. It fires once per request and the model keeps the decision. It costs one extra model turn on these declines.

---

## 12/11/2026 - Find the train that caused a missed connection from the train data

**Problem (Y08).** Felix request (S28 Düsseldorf-Bilk to Düsseldorf Hbf, missed the 10:40 RE 1 to Düren, EinzelTicket NRW EUR 25.80, 60 min late). We expected one claim with DB for EUR 6.45 on train 77185 and a `departure_time` question. The assistant filed with Regiobahn for EUR 6.45 on train R 77177 (-1 for the missing DB claim).

**Cause (train).** The traveler gave no time for the S28. The assistant searched 09:30 to 10:30 and took the first S28, R 77177, which arrived at 09:36 (about 2 min late) and could not have caused the missed 10:40 connection. The late S28 (77185) was never identified, and `departure_time` was not asked.

**Solution.** In `team/system.py`: after each `find_trains`, `missed_connection_note()` takes every clock time of the request as a possible connection. It lists the searched trains whose planned arrival is up to 90 minutes before that time and whose recorded arrival is later than 5 minutes before it. With one such train, the note says it caused the missed connection and goes on the claim. With several, it says not to pick the first and to ask `departure_time` if the request has no departure time for that leg. With none, it says nothing. Step 2a of the prompt now says the same: for a missed connection, take the incoming train that arrived too late, and never the first train of a line only because the line number matches. It is a hint: the model decides.

**Not fixed here.** The company: the assistant filed with Regiobahn although the Regiobahn form does not cover an EinzelTicket NRW (the statutory claim belongs to DB).

---

## 12/11/2026 - Match short operator codes ("R" to Regiobahn) and say when an operator is unknown

**Problem (Y05).** Leonie request (S28 Wuppertal Hbf to Neuss, missed the RE to Mönchengladbach, VRR EinzelTicket EUR 19.80). We expected one claim with Regiobahn for EUR 3.80 on train 77283 and a `delay_reason` question. The assistant searched DB, VRR and NX rules, called `no_claim` for VRR (rejected, no form) and for DB, and asked 4 questions (limit 3). -1 for the missing Regiobahn claim and -0.5 for the wrong `no_claim`.

**Cause.** The train data gives the operator as "R". `RuleSearch.resolve_company()` accepted any company whose name contains the text, so "R" matched the first company with an "r" in its name (probably "Cross-border"), a starter-set owner for which the code says nothing. The model never saw a note naming Regiobahn and its rules. Operators that match nothing (e.g. "NX") were skipped silently.

**Solution.** (1) `team/rule_search.py`: for text shorter than 3 characters, `resolve_company()` returns only the one company whose name starts with it ("r" gives Regiobahn, "ag" gives agilis) and None when none or several do. (2) `team/system.py`, `operator_note()`: an operator that matches no company with rule documents now gets a line in the system note saying so, and telling the model to ask `ticket_seller` if it is still unclear which company handles the claim, instead of guessing. There is no topic for the operator itself, so `ticket_seller` is the closest one.

---

## 12/11/2026 - A company's own guarantee can come in addition to the statutory claim

**Problem (Y04).** Regiobahn request (Daniel, VRR EinzelTicket price level C, EUR 19.80, S28 Neuss to Wuppertal, 64 min late). We expected two claims on the same ticket: Regiobahn EUR 3.80 (its punctuality promise) and DB EUR 4.95 (25% of 19.80, statutory passenger rights). The assistant filed only the Regiobahn claim (-1 for the missing DB claim).

**Cause.** The prompt treated the choice of company as either/or ("may send it elsewhere depending on the ticket") and said to assume nothing from EU law for companies outside the starter set, so the model never asked whether another company also owed money for the same ticket. Ruling R11 allows one claim per company and ticket. After the first accepted claim the code let the run finish.

**Solution.** In `team/system.py`: (1) the prompt (steps 2 and 2c) now says that one ticket can give claims with more than one company, that a company's own guarantee can come in addition to the statutory claim with another company such as DB, and that each is evaluated on its own. Step 2c now limits "only their own documents" to thresholds, tiers, amounts and conditions. (2) `other_company_note()` adds a one-time system note after the first accepted `file_claim` for a company outside the starter set, only if its rules contain wording about other or additional rights ("unberührt", "zusätzlich", "in addition", ...). The note tells the model to check once whether the statutory rights remain or belong to another company, and to file that claim too if the same ticket gives one. It is a reminder: it fires once and the model decides.

---

## 12/11/2026 - Resolve short station names in code before the train search

**Problem (NT06).** The model often searches with a city name ("Hamburg", "Hannover") and gets `unknown station ...; did you mean: Hannover Hbf, ...`. Each failed call uses one of the 20 tool calls and a model turn, and in the Priya request it was one of the four errors in a row that ended the run.

**Solution.** In `team/system.py`: `resolve_station()` reads `data/stations.csv` (next to `team/`, loaded once, using its `search_keys`) and `dispatch` replaces the station arguments of `find_trains` (`origin`, `destination`) and `departures` (`station`) with the full name before the call. Order: an exact name stays as it is; then "<name> Hbf" (or "HB") if it exists; then the only station whose name starts with the given name. If several stations fit, nothing is guessed and the name goes to the tool unchanged, which answers with its own suggestions. If the file is missing, names are sent unchanged. No model call and no tool call is added. Not done yet: the equal `from_time`/`to_time` window.

**Practice requests that name a city without "Hbf"** (found by comparing the request texts with `data/stations.csv`; each should now search without a failed call): P002 (Karlsruhe), P003 (Mannheim, Stuttgart), P004 (Ulm; its origin "Stuttgart Hbf" is already exact), P006 (Düsseldorf, Nürnberg), P010 (Mannheim), P028 (Hannover, Düsseldorf), P034 (Kassel), P041 (Mannheim, Stuttgart). Best example: P028, "the 18:31 ICE from Hannover to Düsseldorf", where both stations need resolving. The model may still use a name that is not in the request text, so this list is not complete.


---

## 12/11/2026 - Relax the consecutive-error limit from 3 to 6

**Problem (NT06).** DB request (Priya, 19:43 ICE Hamburg-Harburg to Hannover, connection made, EUR 49.90 in the app). We expected `ask_traveler(ticket_structure)` and a `no_claim` for DB. The assistant filed nothing and called no `no_claim`, so the request got 0.

**Cause.** The model made two `find_trains` calls per turn. Both failed with "unknown station 'Hannover'", and after it corrected the name both failed again with "to_time must differ from from_time" (same start and end time). That made four tool errors in a row, `MAX_CONSECUTIVE_ERRORS` was 3, and `should_stop` ended the run before the model could read the rules, ask or decide.

**Solution.** In `team/system.py`, `MAX_CONSECUTIVE_ERRORS` goes from 3 to 6. The other stops (20 tool calls, 15 model calls, `MAX_SECONDS`) are unchanged. Not done yet: fixing the time window and the station name in code, and a nudge before stopping on errors.


---

## 12/11/2026 - Soft check before declining a company outside the starter set

**Problem (AG02).** agilis request (single machine ticket, Regensburg to Ingolstadt, about 16 min late, repair on board). We expected one claim of EUR 8.70 on train 84164 and a `ticket_price` question. The assistant recorded `no_claim` (-1 for the missing claim, -0.5 for the wrong `no_claim`).

**Cause.** agilis's complete rules were attached to the conversation, but the model declined with a 60 min threshold ("25% from 60, 50% from 120"), which is the DB/EU scheme, not the company's own. `validate_no_claim` only checks the delay against the threshold the model itself wrote, so the wrong threshold passed.

**Solution.** In `team/system.py`: we keep the rule text of each company outside the starter set (attached rules and `search_rules` results, `state["rule_text"]`). When the model calls `no_claim` with `delay_below_threshold` for such a company, `prefiling_problem` looks in that text for sentences that name a period between 5 minutes and the delay (`lower_threshold_hints`, with `minute_figures()` reading minutes, hours such as "2 hours" or "1,5 Stunden", "eine Stunde", and "Viertelstunde" / "halbe Stunde" in the four languages). If it finds any, it sends the passages back once and tells the model to use the company's own tiers, ask `ticket_price` and file if one applies, or else repeat `no_claim` and quote the threshold. The check is a hint: it fires once, never again, and the model keeps the final decision. It is general and has no company-specific rule.

---

## 12/11/2026 - Resolve "today" as the trip day in the calendar note

**Problem.** When a traveler says the trip was "today" (heute, aujourd'hui, oggi), the assistant did not turn it into a date.

**Cause.** `request_names_trip_day()` already counted "today" as naming the trip day, so no `travel_date` question was forced. But the calendar note given to the model started at yesterday and said the trip "was earlier", so "today" had no date.

**Solution.** In `team/system.py`: `date_note()` now lists today (the "Date:" line itself) as the first calendar entry, and its text says the trip was earlier unless the traveler says "today". Step 1b of the prompt now says "today" means the "Date:" line.

---

## 11/11/2026 - Ask travel_date before train searches and limit the delay-mismatch rule to unpinned trains

**Problem.** Full run scored 33.5/36 with two failures. P032 (-0.50): the request names no trip day; the model guessed 2026-10-22, scanned 21 and 23 Oct itself, found 16, 12 and 0 min delays and recorded `no_claim` without asking `travel_date`. P039 (0): the traveler gave the date and the 16:31 Intercity; the record shows 51 min (below Trenitalia's 60) against "over an hour" reported. The assistant treated the gap as a mismatch, searched other trains and days, found a different train with 68 min and ended with neither a claim nor a `no_claim`.

**Cause.** P032: the prompt rule "ask travel_date first" is only advice and the model ignored it; the step 7 text "search the neighbouring days" also invited the scan. P039: the mismatch rule added for P032 was too broad. It fired although the date and departure time identified exactly one train.

**Solution.** In `team/system.py`: (1) `request_names_trip_day()` checks whether the request body, without the "Date:" line, names a weekday, a relative day, a month or a numeric date. If not, `dispatch` makes `find_trains`, `departures` and `train_stops` return an error telling the model to call `ask_traveler(travel_date)` first. It costs no tool call and fires at most twice, like the existing gates. (2) Step 7 now treats a delay gap as a mismatch only when the date or train is not pinned down; with date and departure time or train number matching exactly one recorded train, the recorded delay stands and the model must decide.

**Check.** Offline only: the date detector returns "no day named" for P032 and a price/time-only text, and "named" for P003, P025, P038, P039 and P045 and for a "hier" request. `team/system.py` parses. Model reruns of P032 and P039, then a full 36-case run, are still needed.

---

## 11/11/2026 - Generalize to unseen companies and cancelled connections (checkpoint's hidden-request feedback)

### 1. Wrong train on the claim when a connection was cancelled

**Problem.** Example: *"ICE 12:20 Munich→Stuttgart, on time. My connection at 14:34 was cancelled. I took the 15:36 IC."* The assistant put the first train (ICE 916) or the replacement train on the form. The grader expected the **cancelled** train (710). Ruling R23 says the form gets the *first late or cancelled* train. The first train was on time, so the first failure is the cancelled one.

**Why.** The prompt said *"keep the late incoming train as the train on the claim."* That's right only when the first train was late.

**Solution.**
- The prompt now says: walk through the trains in order and take the first one that was late or cancelled.
- In code: after each train search, we remember which trains were cancelled at a time the traveler mentions (here 14:34). If the model then files with a different train, the claim is sent back once with the message "train X was cancelled, it probably belongs on the form."

### 2. `no_claim` for new companies (agilis, Regiobahn) when money was owed

**Problem.** Example: *"agilis train, about 15 minutes late."* The assistant said nothing is owed, but agilis pays from a much shorter delay. The model was applying the habits of DB and EU law (60 minutes) to companies it had never seen.

**Why.** It barely read those companies' rules:
- `search_rules` returned at most 6,000 characters, roughly two passages.
- If the model wrote the company name slightly differently (e.g. "agilis Verkehrsgesellschaft"), it got nothing.

**Solution.**
- When building the index, we keep the **complete text** of every small company's rules (`team/rule_search.py`). The first search for that company returns all of it, so nothing is missed.
- After a train search, if the train's operator is a company outside the six we know, the code **automatically attaches that company's rules** with a note: "apply these rules, not another railway's."
- Company names are matched loosely, and operator names like "DB Regio" are resolved too.
- A new prompt section says unknown companies can have short thresholds, fixed amounts or cause-dependent rules, so read them and don't assume.

### 3. Missing questions (`ticket_structure`, `delay_reason`)

**Problem.** Example: the return-trip requests (TGV there at 6:15, back at 12:18). The claims were right, but the points were lost because the assistant never asked whether it was one ticket or two. In other requests it filed or declined without asking the cause of the delay.

**Why.** The prompt asked for these questions, but the model often forgot them.

**Solution.** A check in code now runs right before `file_claim` or `no_claim`:
- **Cause:** if the company is DB or a new company and `delay_reason` wasn't asked, the call is sent back with "ask `delay_reason` first."
- **Ticket:** if the request mentions two or more clock times (a change, connection or return trip) or the company is new, and `ticket_structure` wasn't asked, the call is sent back the same way.
- **Already stated:** if the traveler already said it (e.g. *"one ticket for the whole trip"*), the model can skip the question by quoting those words. The code checks that the quote really is in the request.
- Each check fires at most twice, so it can never block a request forever.

### 4. `no_claim` called next to a claim (−0.5 each)

**Problem.** Example: *"Brescia→Roma, missed connection"*. In one run it filed the claim **and** called `no_claim`, losing 0.5.

**Solution.** The code simply refuses `no_claim` once a claim has been accepted, and refuses a second `no_claim`.

### 5. Running out before filing / asking too many questions

**Problem.** Some runs ended with nothing filed. Some asked one question more than allowed (−0.25), e.g. the ÖBB and Düsseldorf requests.

**Solution.**
- **More turns:** `list_forms` is now called by the code at the start, saving the model one of its 15 turns.
- **Last-turn warning:** with about 3 turns left and nothing filed, the model is told "decide now."
- **No wasted questions:**
  - `payment_preference` is never sent to the traveler. It isn't scored and was eating the question allowance in almost every request.
  - Once the traveler says "no more questions," the code stops sending questions.
- **Retries:** if a model call fails on a network error (this happened in practice request P028), it's retried instead of giving up.

### One thing we had to undo

At first we told the model which company owns *every* operator. That broke practice request P037: an ICE inside Germany is listed with operator "SBB" in the data, so the model sent the claim to the SBB form. Now the note appears only for companies **outside** the six known ones.

**Check.** 36/36 on the full practice run, previously 34.5, with no question over the limit (cost $0.075). The new-company fixes were tested only with an invented stub company; they can only be truly tested on the Gradescope quick score.

**Note.** We also tried removing the lists of known companies (`KNOWN_COMPANIES`, `NO_CAUSE_COMPANIES`, `KNOWN_RULE_OWNERS`) so that every company gets the same checks. It made the results worse on both test sets: 32.5 of 36 on the practice requests and 8.75 and 9.00 of 10 on the quick score, against 10.00 of 10 twice for this version. So we kept the lists.

---

## 06/11/2026 - Fix P038 missed-connection reference train and validate delay_below_threshold declines

**Proposed commit name.** Fix P038 reference train after a missed connection and validate delay_below_threshold declines.

**Problem.** P038 (missed connection Stuttgart-Köln-Hamburg) was flaky. In a failing rerun (score 0, 0.50 penalty) the assistant searched the onward leg from 17:23, after the late arrival, so the missed ICE 106 (planned 21:15) never appeared. It took the replacement ICE 516's own planned arrival (22:15) as the reference and recorded `no_claim` for a 45-46 minute delay. The correct reference is the missed ICE 106, giving 106 minutes and a 22.75 EUR claim, which a passing run (search from 17:00) did file. The `delay_below_threshold` decline was also unchecked, and it named no train, so the wrong reference could not be seen.

**Cause.** Step 4 did not fix the onward-leg search window or say whose planned arrival to subtract. A search window starting after the late arrival hides the missed train.

**Solution.** In `team/system.py`:
- `P_VERIFY_DELAY` (step 4): search the onward leg with a window that starts at or before the connection's planned departure, never after the late arrival, and note the missed train and its planned arrival first. The planned arrival always belongs to the originally booked onward train, never to the train taken. A worked pattern is included (missed train planned 21:15, train taken arrives 23:01, final delay 106 min). A traveler-stated arrival time is the actual arrival only.
- `find_trains` tool description: same search-window rule for an onward leg.
- `no_claim` schema: `delay_below_threshold` now requires `final_delay_minutes`, `threshold_minutes` and `planned_arrival_train`.
- `validate_no_claim()`: rejects missing or non-numeric values, an empty `planned_arrival_train`, non-finite or negative delays, a threshold of 0 or less, and any delay at or above the threshold.

**Limit.** The validator forces the model to name the train it used but cannot prove it chose the right one.

**Check.** Python syntax parses. The reruns of P038 are not yet confirmed; a full 36-case run is still needed to check that the stricter `no_claim` fields do not cause extra failed declines.

---

## 06/11/2026 - Enforce minimum payout, tier choice, travel date and train identification (fixing P003, P032, P038, P045, P025)

**Proposed commit name.** Tighten minimum-payout, tier, date and train-identification rules in the prompt.

**Problem.** The full practice run `runs/20261106-154827-62364-system` scored 30.75/36 with five cases below full marks:
- P003 (-0.50 penalty): filed 3.08 EUR for an 80-minute delay on a 12.30 EUR DB ticket, below DB's 4 EUR minimum. It should have been `no_claim`.
- P032 (-0.50 penalty): the request gave only the writing date. The assistant assumed the trip was the day before, found ICE 693 only 16 minutes late (the traveler reported about 65) and recorded `no_claim` with 0 questions. It should have filed.
- P038 (0): missed connection Stuttgart-Köln-Hamburg. The final delay was correctly computed as 106 minutes, but the assistant filed 50% (45.50 EUR) instead of the 25% tier (22.75 EUR).
- P045 (0): no departure time was given and 17 trains matched Brig-Olten. The assistant picked ICE 278 because its 71-minute delay matched the traveler's estimate, without asking `departure_time`.
- P025 (-0.25): 4 questions against a limit of 3. It asked `train_after_missed_connection` and `ticket_structure` for a direct domestic TGV.

**Cause.** The rules for these cases were already in the prompt but too soft for the model to apply reliably, or missing. The minimum-payout check had no mandatory action, tier selection had no explicit procedure, the date rule did not cover a request with only a writing date, the sanity check did not stop `no_claim` on a large delay mismatch, and nothing forbade identifying a train from its delay. Missed-connection and ticket-structure questions were not restricted to cases that need them.

**Solution.** In `team/system.py`:
- `P_MINIMUM_PAYOUT`: the minimum check is mandatory. If the minimum is not yet found, search for it. If the calculated amount is below it, the next call must be `no_claim` with reason `below_minimum`, never `file_claim`.
- `P_COMPUTE`: select the highest tier whose threshold the final delay in whole minutes reaches, using the rule's boundary wording. The model must write one line, "final delay = X min -> tier Y% x price P = amount A; minimum M", before filing or declining.
- `P_TRAVEL_DATE`: if the request gives no day, weekday or date for the trip, ask `travel_date` before searching trains.
- `P_SANITY_CHECK`: a recorded delay far from the traveler's account is a mismatch. Do not call `no_claim` on it before asking for the date or searching neighbouring days and other trains.
- `P_VERIFY_DELAY` and `P_ASK_QUESTIONS`: ask `departure_time` when no planned departure is given and several trains match; never pick a train because its delay matches the traveler's estimate. `train_after_missed_connection` and `arrival_time` only when a missed connection is shown; `ticket_structure` and `ticket_seller` only for a change, a cross-border trip or an unclear company.
No route, company, price or amount is hardcoded.

**Second iteration.** A rerun of the first patch (`runs/20261106-161258-69206-system`) fixed the amounts but both P025 and P032 still scored 0 on provenance. P025 skipped `departure_time` because my exception ("do not ask if exactly one train matches") let the model identify the train by itself. P032 guessed the date 2026-10-19 and scanned for a matching train instead of asking `travel_date`; it filed the right claim but without the required answer. Changes: step 1b now requires `ask_traveler(travel_date)` as the first tool call when the request names no trip day, and forbids guessed or scanned dates; `departure_time` must be asked whenever the request gives neither a planned departure nor a train number, even if a search shows one candidate; the step 7 mismatch rule says never to scan days instead of asking.

**Check.** First iteration: P025 and P032 scored 0 on provenance as described above (P003, P038, P045 results not yet reported). Second iteration not yet run. Python syntax parses. A full 36-case run is still needed to check the stricter `departure_time` and `travel_date` rules do not add questions to requests that were already identifiable.

## 06/11/2026 - Keep separate-ticket connection claims independent (fixing P024)

**Proposed commit name.** Respect separate ticket contracts when evaluating missed connections.

**Problem.** P024 originally scored 0.75 because of excess questions. A fresh evaluation exposed a more serious error: the assistant filed a 4.13 EUR claim for a later arrival in Stuttgart after missing a connection, despite the traveler explicitly having separate Dortmund–Mannheim and Mannheim–Stuttgart tickets. This scored 0 with a 0.50-point penalty. The first ticket's train arrived only 26 minutes late in Mannheim, and the originally booked onward train was not itself delayed enough to qualify.

**Cause.** The model applied through-ticket final-arrival reasoning across separate transport contracts, attributing the first train's disruption and replacement-journey delay to the second ticket. DB's supplied rules say each ticket is an independent contract and compensation is evaluated separately.

**Solution.** In `team/system.py`, the workflow now establishes ticket boundaries before combining legs. Separate tickets retain their own origin, destination, price and delay assessment even when bought from the same railway. A delay cannot be transferred to an on-time train missed on another ticket unless the retrieved rules explicitly protect that connection. The through-ticket missed-connection procedure is now explicitly conditional on such protection. The prompt also skips replacement-journey questions when they cannot affect the separate-contract decision, and the `file_claim` description reinforces these requirements. No route, company threshold or practice answer is hardcoded.

**Check.** Before the patch, live tests showed P030 and P031 already scored 1/1 with no excess questions. After the patch, P024 scored 1/1 with zero questions and no claim filed, P014 retained 1/1 for its protected through-ticket connection, and P030 and P031 both retained 1/1. Total: 4/4, no excess questions or filing penalties, cost $0.0076. The initial three-request evaluation cost $0.0058. Python syntax and `git diff --check` passed. The verification log is `runs/20261106-130835-8635-system/log.jsonl`.

## 06/11/2026 - Evaluate missed connections at the final ticket destination (fixing P014)

**Proposed commit name.** Use final arrival delay for through-ticket missed connections.

**Problem.** P014 scored 0 with a further 0.50-point penalty in the full practice run. The traveler had a through ticket from Frankfurt to Würzburg via Köln and missed the connection. The assistant looked up only the incoming ICE 314, saw a 13-minute delay in Köln, and incorrectly recorded `no_claim` without establishing the final arrival in Würzburg.

**Cause.** The early-stop rule introduced to avoid unnecessary questions in P039 did not sufficiently distinguish a direct trip's destination from an intermediate change station. A small delay on the incoming leg does not rule out a large final delay after a missed connection. Missing final-arrival information was incorrectly treated as evidence that the compensation threshold was not met.

**Solution.** In `team/system.py`, the prompt now explicitly identifies the ticket's final destination and limits below-threshold early stopping to the verified delay there. For missed connections on a through ticket, it requires looking up the originally planned onward train, asking about the actual onward journey when missing, and calculating the recorded actual final arrival minus the originally planned final arrival. The replacement train's own delay and the incoming train's delay at the change station are not substitutes. The incoming late train remains the train on the claim. The `ask_traveler` and `no_claim` descriptions reinforce this distinction without hardcoding P014's route or amounts.

**Check.** In a live targeted rerun, P014 scored 1/1 with no penalty: the assistant established a final delay of 126 minutes, asked the three required topics, and filed an accepted 28.00 EUR claim with DB using ICE 314. P039, P041 and P043 also scored 1/1; P039 asked zero questions. Total: 4/4, no extra filings or excess questions, cost $0.0066. P041's payment preference did not match the expected value, but payment is not scored. Python syntax and `git diff --check` passed. The test log is `runs/20261106-130144-4404-system/log.jsonl`.

## 06/11/2026 - Verify delay before asking unnecessary questions (addressing P039)

**Proposed commit name.** Check train delay before requesting compensation facts.

**Problem.** P039 (Napoli Centrale to Roma Termini, IC 95072) correctly recorded `no_claim` but scored only 0.75 of 1 because it asked three questions against a limit of two. It asked `ticket_price` and `delay_reason` before looking up the train, then asked `arrival_time` even after searches established the recorded destination arrival. The train arrived at 19:25 instead of 18:34: 51 minutes late, below the applicable Intercity compensation threshold of 60 minutes. No traveler questions were needed for that decision.

**Cause.** The workflow placed questions before train verification and told the model to ask about cause exclusions without checking whether the cause could affect an already ineligible delay. It also treated the traveler's estimate of over an hour as a reason to ask for an arrival time despite authoritative recorded data. The extra-question allowance wording encouraged unnecessary questions.

**Solution.** In `team/system.py`, the prompt and `ask_traveler` description now require looking up the train and destination delay before requesting price, cause or payment facts, except for identification questions needed to find the train. Once the verified delay is below every compensation threshold applicable to the actual product and the company and ticket are established, the assistant should record `no_claim` with reason `delay_below_threshold` without asking facts that cannot change the outcome. Cause questions remain required when they can affect eligibility, including payable claims such as P041. For direct trips with a recorded destination arrival, the assistant must use that data rather than ask the traveler to confirm it. Missing recorded arrivals and unresolved onward journeys remain valid reasons to ask `arrival_time`. The prompt no longer encourages using the extra question allowance.

**Check.** Reviewed the P039 run log and confirmed both `find_trains` searches returned a 51-minute arrival delay. Python syntax and `git diff --check` passed. The full model-driven rerun remains unverified; expected behavior is the same correct `no_claim` decision without irrelevant traveler questions. P041 should also be rerun to check that necessary cause questions remain intact.

## 06/11/2026 - Validate no_claim decisions before recording (addressing P041)

**Proposed commit name.** Validate no-claim reasons and compensation thresholds.

**Problem.** P041 (Mannheim Hbf to Stuttgart Hbf, ICE 225) repeatedly scored -0.50 because the assistant called `no_claim("DB")` despite correctly calculating 4.23 EUR compensation for a 97-minute delay on a 16.90 EUR ticket. This exceeds DB's 4 EUR minimum. Another attempt filed the correct amount but scored 0 because it asked `payment_preference` instead of the required `delay_reason`.

**Cause.** Prompt instructions alone did not reliably control the final action. The model sometimes treated an unknown delay cause (the traveler heard no announcement) as grounds to decline, or skipped the cause question entirely. The dispatcher previously forwarded `no_claim` without checking the decision behind it.

**Solution.** In `team/system.py`, the prompt now distinguishes a cause that has not been asked about from an explicit unknown answer, requires checking cause exclusions separately, and reviews required questions before filing. The `no_claim` tool definition now requests a reason and the applicable rule, plus compensation and minimum payout for a below-minimum decision, or traveler evidence for a cause exclusion. New `validate_no_claim()` checks these fields before dispatch: it rejects missing reasons or rule explanations, invalid amounts, below-minimum decisions where compensation meets or exceeds the supplied minimum, unknown-cause evidence, and cause evidence not quoted from the request or the stored traveler answer. Rejected decisions return an error to the model without calling the course tool. Valid decisions forward only `company`, preserving the course API. The minimum remains supplied from the retrieved company rules; no DB-specific threshold is hardcoded.

**Check.** Offline dispatch checks passed: 2.98 EUR below a 4 EUR minimum was allowed; 4.00 EUR and 4.23 EUR were blocked as below-minimum reasons; unexplained decisions were blocked; German, Italian and English unknown-cause answers were rejected as exclusion evidence; a reported excluded cause was allowed, while invented evidence was blocked. `git diff --check` passed. These checks validate the guard, not the full model-driven workflow; a live rerun of P041 and P043 remains necessary because course credentials were unavailable in this session.

## 06/11/2026 - Check minimum payout before filing (fixing P043)

**Proposed commit name.** Check minimum compensation payout before filing.

**Problem.** P043 (Leipzig Hbf to Erfurt Hbf, ICE 507) scored -0.50. The assistant correctly found a 63-minute delay and calculated 25% of the 11.90 EUR ticket price, rounded to 2.98 EUR, but filed a claim even though DB does not pay compensation below 4 EUR. The correct action was `no_claim("DB")`.

**Cause.** The retrieved DB passage included the minimum payout, but the model overlooked it. The prompt emphasized delay thresholds and percentages without explicitly requiring a comparison between the calculated compensation and the minimum payable amount. The form accepted the fields, but form acceptance does not establish that compensation is owed.

**Solution.** In `team/system.py`, `SYSTEM_PROMPT` now requires retrieving the applicable minimum payout and currency, then comparing the calculated compensation (not the ticket price) against it before filing. Below the minimum, the assistant must call `no_claim` after verifying train data and missing decision facts. It must not round the compensation up to the minimum. The `file_claim` and `no_claim` tool descriptions reinforce this distinction. The rule is read from each company's documents rather than assuming the same minimum for every company. The prompt includes the example 11.90 EUR at 25% = 2.98 EUR, below a 4 EUR minimum.

**Check.** Python syntax and `git diff --check` passed. A subsequent course-app screenshot showed P043 scoring 1.00 of 1 after the minimum payout change.

## 06/11/2026 - improved question asking (fixing P002)

**Problem.** P002 (Karlsruhe to Basel SBB, EC 9) scored 0. Company, train and amount (4.63 EUR) were right, but the model asked 0 questions, so the required topics `ticket_seller` or `ticket_structure`, and `delay_reason`, were missing before the filing (provenance check).

**Cause.** Item 1 from previous commit over-corrected. "Ask only for facts the formula uses" made the model skip facts that do not feed the amount but decide the company (a cross-border ticket goes to DB or SBB depending on the seller) or whether a claim is allowed (cause exclusions). It got DB right by luck.

**Solution.** In `team/system.py`, step 3b of `SYSTEM_PROMPT` and the `ask_traveler` description now say to ask
when a fact (a) feeds the formula, (b) decides which company gets the claim, or (c) decides whether a claim is
allowed. `delay_reason` is asked whenever the rules have cause exclusions, and `ticket_seller` or `ticket_structure` for international trips, trips with a change, or when more than one company could be responsible. It also says that the first two questions beyond the needed facts never cost points (the limit is the facts needed plus 2).

**Check.** To rerun: `python3 -I run_practice.py --system team/system.py --only P002,P001`. Expected: P002 asks
`delay_reason` and a ticket topic, and P001 still asks only `ticket_price`.

## 06/11/2026 - Fewer questions, and dates worked out in code

### 1. Too many questions to the traveler

**Problem.** In P001 (OUIGO, Toulon to Nice), the model asked `ticket_price`, `travel_class` and `travelcard`.
Only `ticket_price` was needed. The question limit is the `number_of_facts_needed + 2`, so the model used the
whole allowance (3 of 3) on one request, and any further question would have cost 0.25 points.

**Cause.** The prompt told the model to ask first and read the rules later, so it asked about everything that
sounded relevant. Nothing told it which topics are rarely needed.

**Solution.** In `team/system.py`:
- `SYSTEM_PROMPT`: new order. Note what the request already states (step 1), read the form and the rules
  (steps 2 and 3), and only then ask (step 3b).
- Step 3b: ask only for a fact that the rule's formula or the form uses and that the request does not state.
  It lists when each common topic is needed. It says not to ask about `travel_class`, `travelcard`,
  `reservation`, `booking_date` or `payment_preference` unless a rule or the form depends on them.
- The `ask_traveler` tool description says the same, because the model reads it on every call.

### 2. Wrong travel date led to a wrong no_claim

**Problem.** P001 still scored −0.50. The model called `no_claim` to OUIGO, although OUIGO owes 12.50 EUR
(50% of 25.00 EUR for a 130-minute delay).

**Cause.** The request says "Date: Thursday, 22 October 2026 ... The day before yesterday I travelled". The model searched 2026-10-22, the day the email was written, instead of 2026-10-20. On 22 October OUIGO 7853 was on time, so the model decided nothing was owed. It also wasted a tool call with `train_stops("OUIGO")`, which has no train number.

**Solution.** In `team/system.py`:
- `written_date()` reads the writing date from a line that starts with "Date:", "Datum:" or "Data:", in
  English, German, French or Italian.
- `date_note()` lists the 7 days before the writing date with weekday names, marking "yesterday" and "the day
  before yesterday". `run_agent()` adds this to the conversation, so the model looks the date up instead of
  calculating it.
- New prompt step 1b: the "Date:" line is the day the traveler wrote, not the day of the trip.
- New check in prompt step 7: if the traveler says the train was late but the data shows it on time, re-check
  the date and search again before calling `no_claim`.
- The `train_stops` description says that it needs a train number, and to use `departures` first otherwise.

**Check.** `written_date()` returns the right writing date for all 36 practice requests. In all of them, the
trip is 1 to 5 days before the writing date, never on it.

### 3. No date line in live chat

**Problem.** In live chat (`chat.py` or the course app), a message may have no "Date:" line, so there is no
writing date to anchor "yesterday" or "on Monday". The first version of the parser also took any
"day month year" in the first lines as the writing date, so "I travelled on 20 October 2026…" would have been
read as the writing date and every relative date would have been wrong.

**Solution.** In `team/system.py`:
- `written_date()` accepts only a line labelled "Date:", "Datum:" or "Data:".
- `with_date_line()`: if the message has no such line, it puts `Date: <weekday>, <day> <month> <year>` at the beginning of the message, using today's date from the system clock, in the same format as the practice requests. `run_agent()` calls it
  first, so `written_date()` and `date_note()` work the same for practice requests and for live chat.
  Messages that already have a date line are never changed.
- An explicit date from the traveler (e.g. "20 October") overrides the calendar. For example: *"Yesterday my train was late"* with writing date 22 October means 21 October, taken from the calendar. *"On 20 October my train was late"* means 20 October, taken straight from the message, and the calendar isn't used.
- The "no writing date" branch in `date_note()` stays only as a safety net.

**Check.** All 36 practice requests keep their own date (0 changed). "Yesterday my ICE from Basel to Bern was
40 minutes late." gets `Date: Friday, 6 November 2026` and a calendar starting at 2026-11-05.

**Limit.** The train data covers only 19 to 26 October, and the system clock is later than that. In live chat,
relative dates ("yesterday") therefore point outside the data and the train tools return an error with the days
that they have. To test live chat, give an explicit date inside 19 to 26 October, or start the message with a
`Date:` line in that range.
