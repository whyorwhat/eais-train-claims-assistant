"""Your team's system. We call setup(tools) once per run, before the first request, and solve(request_text, tools) once
per request. You find the tools and the limits in TOOLS.md, and the parts that you build in README.md.

You write the code of each function below. The two functions that setup() and solve() call do nothing yet, so the file
runs as it is and files no claim. The other two raise NotImplementedError until you write them.
"""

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
             "Ask about one missing fact needed for the decision. Do not repeat questions or ask for facts already given.",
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
             "Find direct trains between two stations and their recorded delays. Search each leg separately for connections.",
             {"origin": text("Departure station name."),
              "destination": text("Arrival station name."), "date": date,
              "from_time": from_time, "to_time": to_time},
             ["origin", "destination", "date", "from_time", "to_time"]),
        tool("train_stops", "Get all stops, planned and recorded times, and cancellations for a train.",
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
             "For missed connections, identify the late incoming train that caused the missed connection. "
             "Check for acceptance before considering the claim complete.",
             {"company": company,
              "fields": {"type": "object", "additionalProperties": True,
                         "description": "Field names and values required by this company's get_form result."}},
             ["company", "fields"]),
        tool("no_claim",
             "Record that no compensation is owed with the company that would receive the claim. "
             "First verify the rules, ask for missing decision facts, and look up the train with train_stops "
             "or a complete find_trains result containing at most five trains.",
             {"company": company}, ["company"]),
    ]


def run_agent(request_text, tools):
    # Your agent loop: the message history, and the tool calls that the model asks for.
    return None


def should_stop(messages, tools):
    # Your stopping rule: when you end the loop and return from solve().
    raise NotImplementedError
