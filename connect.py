"""Use the Chat tab of the course app with your assistant, which runs on this computer.

Put connect.py in your starter code folder, next to chat.py, and start it from there:
  python3 -I connect.py [--system team/system.py] [--max-cost-usd 0.25] [--trains data/trains.sqlite]
                        [--timeout-s 600] [--questions 6] [--sandbox] [--out DIR]
                        [--rules-extra DIR ...] [--forms-extra DIR ...]
Then open the Chat tab on the Project 2 page of the course app.

connect.py uses the same P2_BASE_URL and P2_TOKEN as run_practice.py. It connects to the course app over HTTPS and
waits for what you do in the Chat tab, e.g. a new request or an answer to the traveler. Your assistant runs on this
computer, as with chat.py, with the same options, tools and budgets. Your model calls go to your team's budget, as
before. The logs go to runs/ in the starter code folder, and connect.py prints each request from the Chat tab.

If the course app restarts or your network drops, connect.py connects again by itself, and a request keeps running
on this computer in the meantime. You can connect one copy of connect.py at a time. If you start another one with your
token, on another computer or in another terminal, we disconnect the first one.

As with chat.py, we run your setup(tools), if you have one, with the first request after connect.py starts. We run
it again after you save a file in team/ or in the starter code folder (for example the rules, the forms or the train
store), after a build that failed, or after you press Rebuild on the Chat tab.

Stop connect.py with Ctrl+C.
"""
import argparse
import collections
import hashlib
import importlib
import json
import os
import queue
import random
import re
import socket
import ssl
import sys
import threading
import time
import traceback
import urllib.error
import urllib.request
from http.client import HTTPException
from pathlib import Path
from urllib.parse import urlsplit

HERE = Path(__file__).resolve().parent
PROTOCOL = 1                 # docs/P2-HOSTED-CHAT.md in the course app's repository
CLIENT = "connect.py"
WAITS = (1, 2, 4, 8, 15, 30)  # seconds between tries after a network error or a 5xx answer, plus a random part
GONE_S = 75                  # the app drops a computer it hasn't heard from for this long (goneAfterMs of hello)
POLL_MARGIN_S = 15           # read timeout of a long poll beyond the app's pollMs, at least 40 seconds in all
SEND_TIMEOUT_S = 30
BATCH_BYTES = 1 << 20        # about 1 MB of chunks per upload
BATCH_CHUNKS = 5_000
MESSAGE_TEXT_MAX = 8_000     # with an older course app only: characters of one message text of a data-llm chunk
CALL_TEXT_MAX = 64 << 10     # with an older course app only: characters of all message texts of one data-llm chunk
PIECE_BYTES = 900_000        # bytes of JSON of one piece of a chunk or system message that is too long for one upload
GATHER_S = 0.2               # we wait this long after a wake-up, so that one upload takes the chunks of a burst
STALLS_MAX = 5               # uploads in a row that the app doesn't take before we give up on a request
ACKS_KEPT = 1_000            # acks we keep, to answer a command that the app sends again (at least 200)
ACKS_PER_UPLOAD = 50         # the app takes at most 50 acks in one events request
HARD_TEXT, HARD_ITEMS, HARD_MAX = 1_000, 100, 256 << 10  # hard_cut(): a chunk that alone is too long for an upload
CUT = {"type": "_cut"}       # in place of a chunk we can't send at all; the app counts it and never shows it
FLUSH_S = 3                  # seconds we give the last chunks after Ctrl+C
STATE_MAX = 16_000           # bytes of JSON of the state we send
INFO_MAX = 250_000           # bytes of JSON of hello's info (the app takes up to 256 KB)
PAGE_PATH = "/projects/project-2?tab=chat"  # the Chat tab, on the host of P2_BASE_URL when it ends in /api/p2
# The fields of Hub.state() that change while we run; the others, except messages, are the static info of hello.
STATE_KEYS = ("version", "run", "cap", "spent", "budgetLeft", "setup", "modelProblem")
NOT_INFO = {"messages", *STATE_KEYS} - {"cap"}

# Everything a student can read from connect.py, in one place. The app's own error messages are printed as they come.
M = {
    "not_starter": "Put connect.py in your starter code folder, next to chat.py, and start it from there: "
                   "python3 -I connect.py",
    "no_system": "There is no assistant at {system}. Give the file of your assistant with --system, e.g. "
                 "python3 -I connect.py --system team/system.py",
    "no_base": "P2_BASE_URL isn't set in this terminal. Copy the two lines with P2_BASE_URL and P2_TOKEN from the "
               "Project 2 page of the course app into this terminal, with your own token, and run connect.py again.",
    "bad_base": "P2_BASE_URL must be an address that starts with https://. Copy the two lines with P2_BASE_URL and "
                "P2_TOKEN from the Project 2 page of the course app into this terminal, and run connect.py again.",
    "no_token": "P2_TOKEN isn't set in this terminal. Copy the two lines with P2_BASE_URL and P2_TOKEN from the "
                "Project 2 page of the course app into this terminal, with your own token, and run connect.py again.",
    "bad_token": "We don't accept this token. Make a new token on the Project 2 page of the course app, copy the two "
                 "lines into this terminal again, and run connect.py again. When you make a new token, we stop "
                 "accepting the old one.",
    "redirect": "The address in P2_BASE_URL answers with a redirect to another address, and we don't follow it, so that "
                "your token goes only to the course app. Copy the two lines with P2_BASE_URL and P2_TOKEN from the "
                "Project 2 page of the course app into this terminal again, and run connect.py again.",
    "closed": "The Chat tab isn't open yet. Until it opens, use chat.py on your computer.",
    "outdated": "This connect.py doesn't match the course app. Download connect.py again from the Chat tab on the "
                "Project 2 page, and put it in place of this one.",
    "tls": "Python on this computer can't check the course app's certificate ({why}). On a Mac, run \"Install "
           "Certificates.command\" in your Python's folder in Applications, or run python3 -m pip install certifi, and "
           "run connect.py again.",
    "connecting": "Connecting to the course app at {host} ...",
    "connected": "Connected. Open the Chat tab on the Project 2 page of the course app, and keep this terminal open "
                 "while you chat.",
    "connected_at": "Connected. Open the Chat tab on the Project 2 page of the course app ({page}), and keep this "
                    "terminal open while you chat.",
    "connected_again": "Connected again.",
    "waiting": "Waiting for a request from the Chat tab.",
    "unreachable": "We can't reach the course app at {host} ({why}). Check your internet connection. We try again in "
                   "{wait}.",
    "lost": "We lost the connection to the course app ({why}), so we connect again in {wait}.",
    "restarting": "The course app is restarting, so we connect again in {wait}.",
    "asleep": "We were away from the course app for over a minute, e.g. while this computer slept, so we connect "
              "again in {wait}.",
    "wait": "{message} We try again in {wait}.",
    "keeps_running": "Your request keeps running on this computer.",
    "replaced": "Another connect.py connected with your token, on another computer or in another terminal, maybe a "
                "teammate's, so we disconnected this one. Only one connect.py per student can be connected. To use "
                "this terminal again, run connect.py here again.",
    "request_replay": "Request {n} from the Chat tab: practice request {rid}{human}.",
    "you_answer": ", and you answer the assistant's questions",
    "request_free": "Request {n} from the Chat tab: your own request, {chars:,} characters.",
    "answer": "Answer from the Chat tab to question {number} ({topic}).",
    "stop": "Stop from the Chat tab.",
    "rebuild": "You pressed Rebuild on the Chat tab. We run setup(tools) again before your next request.",
    "ended": "Request {n} ended: {claims}, ${usd:.4f}.",
    "too_large": "{message} We don't send more of request {n} to the Chat tab. Log: {log}",
    "refused_chunks": "The course app refused the steps of request {n} ({message}), so we can't send them to the Chat "
                      "tab. Please tell us on Slack. Log: {log}",
    "storage_full": "Request {n}: {message}",
    "length_required": "The course app didn't get the length of what we sent (HTTP 411), maybe because of a proxy on "
                       "the way. Please tell us on Slack, and copy the last lines of this terminal into your message.",
    "refused_upload": "The course app refused what we sent ({message}). Please tell us on Slack, and copy the last "
                      "lines of this terminal into your message.",
    "unknown_command": "This connect.py doesn't know this command. Download connect.py again from the Chat tab on the "
                       "Project 2 page.",
    "command_failed": "connect.py failed on this command ({error}). See the terminal where connect.py runs.",
    "stopping": "\nStopping.",
    "stopping_ack": "connect.py is stopping. Start it again to send requests.",
    "stopped_saved": "We stopped your running request and saved it in the Chat tab.",
    "stopped": "We stopped your running request.",
}


def seconds(s):
    n = max(1, round(s))
    return f"{n} second" if n == 1 else f"{n} seconds"


def claims_text(n):
    return f"{n} claim" if n == 1 else f"{n} claims"


# ---- the course app ----------------------------------------------------------------------------------------------

class AppError(Exception):
    """An error answer of the app: {"error": {"code", "message"}} with its HTTP status and Retry-After."""

    def __init__(self, status, code, message, retry_after=None):
        super().__init__(f"HTTP {status} {code}")
        self.status, self.code, self.message, self.retry_after = status, code, message, retry_after


class Unreachable(Exception):
    """No answer from the app, or an answer that isn't JSON. tls: the certificate check failed."""

    def __init__(self, why, tls=False):
        super().__init__(why)
        self.why, self.tls = why, tls


def describe(e):
    """(a short reason for a failed connection, without addresses or headers; whether the certificate check failed)."""
    reason = getattr(e, "reason", e)
    if isinstance(reason, ssl.SSLCertVerificationError):
        return "the certificate check failed", True
    if isinstance(reason, ConnectionRefusedError):
        return "connection refused", False
    if isinstance(reason, TimeoutError) or "timed out" in str(reason):
        return "no answer in time", False
    if isinstance(reason, socket.gaierror):
        return "the address isn't found", False
    return (str(reason) or type(reason).__name__)[:200], False


def verdict(e, hello=False):
    """What an AppError means (docs/P2-HOSTED-CHAT.md, Errors), as one of
    ("stop", message):              stop for good;
    ("retry", (key, wait, reason)): wait (None: the next backoff) and send the same again, on the same session;
    ("hello", (key, wait, reason)): wait and say hello again."""
    if 300 <= e.status < 400:  # a redirect, which we don't follow
        return "stop", M["redirect"]
    if e.code in ("replaced", "bye"):
        return "stop", M["replaced"] if e.code == "replaced" else None
    if e.status == 411:  # a proxy that drops Content-Length: every request would get the same answer
        return "stop", e.message or M["length_required"]
    if e.status == 401 or e.code == "bad_token":
        return "stop", e.message or M["bad_token"]
    if e.status == 403:
        return "stop", e.message or M["closed"]
    if hello and e.status in (400, 404, 405, 410):  # a hello we can't make: another protocol, or no relay at all
        return "stop", M["outdated"]
    if e.status == 429 or e.status >= 500:
        why = ("restarting", e.retry_after, None) if e.code == "restarting" or not e.message else \
            ("wait", e.retry_after, e.message)
        return ("hello" if hello else "retry"), why
    if e.status == 404 or e.code == "gone":
        return "hello", ("lost", None, "it restarted or dropped this connection")
    return "hello", ("lost", None, e.message or f"HTTP {e.status}")


class NoRedirect(urllib.request.HTTPRedirectHandler):
    """We follow no redirect, so that the token goes only to the address of P2_BASE_URL: a 3xx answer is an HTTPError."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def opener_for(context=None):
    """urllib's opener with our TLS context (certifi, as the starter code's llm.py) and without redirects."""
    return urllib.request.build_opener(urllib.request.HTTPSHandler(context=context), NoRedirect())


def model_post(llm, opener):
    """http_post of the starter code's llm.py, with the same answers and HTTPFailure, but without redirects."""
    def post(url, headers, body, timeout):
        req = urllib.request.Request(url, data=json.dumps(body).encode(), method="POST",
                                     headers={"content-type": "application/json", **headers})
        try:
            with opener.open(req, timeout=timeout) as r:
                return json.loads(r.read())
        except urllib.error.HTTPError as e:
            raise llm.HTTPFailure(e.code, e.read().decode(errors="replace")[:4000]) from None
        except (urllib.error.URLError, TimeoutError, OSError, ValueError) as e:
            refused = isinstance(getattr(e, "reason", None), ConnectionRefusedError)
            raise llm.HTTPFailure(None, f"could not reach {url}: {e}", refused=refused) from None
    return post


class App:
    """POST JSON to <P2_BASE_URL>/relay/<route> with the student's token. open(request, timeout) defaults to
    opener_for().open, which follows no redirects."""

    def __init__(self, base, token, open=None):
        self.base, self._token, self._open = base, token, open or opener_for().open

    def redact(self, text):
        return str(text).replace(self._token, "***") if self._token else str(text)

    def post(self, route, body, timeout):
        data = json.dumps(body, default=str, separators=(",", ":")).encode()
        req = urllib.request.Request(f"{self.base}/relay/{route}", data=data, method="POST", headers={
            "Content-Type": "application/json", "Authorization": f"Bearer {self._token}",
            "User-Agent": f"{CLIENT}/{PROTOCOL}"})
        try:
            with self._open(req, timeout=timeout) as r:
                raw = r.read()
        except urllib.error.HTTPError as e:
            try:
                err = json.loads(e.read() or b"{}").get("error")
            except (ValueError, AttributeError, OSError, HTTPException):
                err = None
            err = err if isinstance(err, dict) else {}
            try:
                retry = float(e.headers.get("Retry-After")) if e.headers and e.headers.get("Retry-After") else None
            except ValueError:
                retry = None
            message = err.get("message") if isinstance(err.get("message"), str) else ""
            raise AppError(e.code, str(err.get("code") or ""), self.redact(message)[:1000], retry) from None
        except (urllib.error.URLError, HTTPException, OSError, ValueError) as e:
            why, tls = describe(e)
            raise Unreachable(self.redact(why), tls) from None
        try:
            answer = json.loads(raw or b"{}")
        except ValueError:
            raise Unreachable("the answer isn't JSON") from None
        if not isinstance(answer, dict):
            raise Unreachable("the answer isn't JSON")
        return answer


class Backoff:
    """Waits that grow, 1, 2, 4, 8, 15 and then 30 seconds, plus a random part; reset after an answer."""

    def __init__(self, waits=WAITS, rand=random.random):
        self.waits, self.rand, self.n = waits, rand, 0

    def next(self):
        w = self.waits[min(self.n, len(self.waits) - 1)]
        self.n += 1
        return w * (1 + 0.25 * self.rand())

    def reset(self):
        self.n = 0


# ---- what we send --------------------------------------------------------------------------------------------------

def llm_messages(chunk):
    """The messages (the model's input) of a data-llm chunk of a model call that ended, or None."""
    data = chunk.get("data") if isinstance(chunk, dict) and chunk.get("type") == "data-llm" else None
    messages = data.get("messages") if isinstance(data, dict) else None
    return messages if isinstance(messages, list) else None


REPLY_TEXT_MIN = 200  # characters of a cut text that must agree with a model's answer to link a call to that answer


def joined_parts(parts):
    """The text of a message's content parts, e.g. [{"type": "text", "text": "..."}], as the starter code joins them."""
    return "\n".join(p["text"] if isinstance(p, dict) and isinstance(p.get("text"), str)
                     else json.dumps(p, ensure_ascii=False, default=str) for p in parts)


def reply_marks(reply):
    """(tool call ids, text) of a model's answer (a data-llm chunk's `reply`, or a cut preview of it)."""
    if isinstance(reply, dict) and reply.get("cut") and isinstance(reply.get("preview"), str):
        ids = {i for i in re.findall(r'"id":\s*"([^"\\]{1,200})"', reply["preview"]) if not i.startswith("chatcmpl")}
        return ids, ""
    if not isinstance(reply, dict):
        return set(), ""
    calls = reply.get("tool_calls")
    ids = {c["id"] for c in calls if isinstance(c, dict) and isinstance(c.get("id"), str) and c["id"]} \
        if isinstance(calls, list) else set()
    content = reply.get("content")
    if isinstance(content, list):
        content = joined_parts(content)
    return ids, content.strip() if isinstance(content, str) else ""


def reply_answer(reply):
    """A model's answer (a data-llm chunk's `reply`) as message_answer() reads the same answer sent back as a message,
    the way the starter code's message_view writes it; None if we have only a cut preview of it, or no answer."""
    if not isinstance(reply, dict) or reply.get("cut"):
        return None
    content = reply.get("content")
    text = "" if content is None else content if isinstance(content, str) else joined_parts(content) \
        if isinstance(content, list) else json.dumps(content, default=str)
    calls = []
    tool_calls = reply.get("tool_calls")
    for c in tool_calls if isinstance(tool_calls, list) else []:
        c = c if isinstance(c, dict) else {"function": c}
        fn = c.get("function")
        fn = fn if isinstance(fn, dict) else {"arguments": fn}
        args = fn.get("arguments")
        calls.append((c.get("id") or "", fn.get("name") or "",
                      args if isinstance(args, str) else json.dumps(args, ensure_ascii=False, default=str)))
    return text, reply.get("name") or None, calls


def message_answer(m):
    """(text, name, tool calls) of an assistant message of a model call's input, to compare with reply_answer()."""
    calls = m.get("toolCalls")
    calls = [(c.get("id"), c.get("name"), c.get("arguments")) if isinstance(c, dict) else c for c in calls] \
        if isinstance(calls, list) else []
    return m.get("text"), m.get("name"), calls


def is_answer_of(m, before):
    """Whether the message m is exactly the answer of the earlier model call `before` (an entry of place()'s earlier),
    so that we can leave it out and lose nothing: the same text, name and tool calls with their arguments. A message
    that only starts with the answer, or has the answer's tool call ids and something else, is new text."""
    return isinstance(m, dict) and m.get("role") == "assistant" and before["answer"] is not None and \
        message_answer(m) == before["answer"]


def same_text(a, b):
    """Two texts of one model answer, either of them maybe cut at its end. For which call a call continues (carries());
    is_answer_of() decides what we leave out."""
    a, b = a.strip(), b.strip()
    if not a or not b:
        return False
    short, long_ = (a, b) if len(a) <= len(b) else (b, a)
    return short == long_ or (len(short) >= REPLY_TEXT_MIN and long_.startswith(short))


def carries(messages, before):
    """Whether a model call's input holds the answer to an earlier model call (`before`, an entry of place()'s
    earlier): a tool result or an assistant message with the id of a tool call it asked for, or an assistant message
    with its text. Code that shortens, summarizes or edits the history keeps these, else the model wouldn't know what it
    asked for. The ids are the model's own and unique, so this holds for calls of threads and interleaved calls too."""
    ids, text = before["marks"]
    for m in messages:
        if not isinstance(m, dict):
            continue
        if ids and (m.get("toolCallId") in ids or any(isinstance(c, dict) and c.get("id") in ids
                                                     for c in m.get("toolCalls") or [])):
            return True
        if text and m.get("role") == "assistant" and isinstance(m.get("text"), str) and same_text(m["text"], text):
            return True
    return False


def shared_start(a, b):
    k = 0
    while k < min(len(a), len(b)) and a[k] == b[k]:
        k += 1
    return k


def grown(messages, before, k):
    """Whether the input is the earlier input with only its last message longer, e.g. a transcript in one message
    that the student's code extends with each step."""
    if k != len(before) - 1 or k >= len(messages):
        return False
    a, b = before[k], messages[k]
    return isinstance(a, dict) and isinstance(b, dict) and a.get("role") == b.get("role") and \
        isinstance(a.get("text"), str) and isinstance(b.get("text"), str) and \
        len(b["text"]) > len(a["text"]) > 0 and b["text"].startswith(a["text"])


def place(messages, earlier):
    """Where a model call's input belongs among the earlier model calls of the same request (earlier: entries of
    entry(), oldest first): {"conversation", "skipped", "continues", "unsure", "dropped"}. A request's model calls form
    conversations: the agent loop is one; a model call that the student's code makes on the side (a rule compile, a
    checker, a sub-agent, a vote) starts another. A call continues the earlier call `continues` (its chunk id), with the
    evidence in this order:
    1. its input holds that call's answer (carries(): by tool call id, or the answer's text as an assistant message),
       even when the history was shortened, summarized or edited; among several, the one with the most messages in
       common at the start, then the newest;
    2. that call's whole input is the start of its own (an answer that the code doesn't send back, e.g. results as a
       user message); an input that is the same as that of a call that got an answer is a new conversation (a vote, a
       second sample), but a call sent again after an error continues it;
    3. that call's input with only its last message grown (a transcript in one message);
    4. the same first two messages (e.g. the system message and the request) with the rest rewritten: a guess, as a
       sub-agent can start the same way, so `unsure`.
    Else a new conversation: one shared system message alone is no evidence, as sub-agents and checkers often share one.
    `unsure` also when the best evidence fits calls of two conversations equally (e.g. two votes with the same input,
    both continued); we take the newest. skipped: the messages in common at the start with that call, and one more when the
    next one is exactly that call's answer (is_answer_of), which the page shows already. We send the input from there on,
    all of it for a new conversation. dropped: how many messages of that call's input after the messages in common the student's code
    removed or rewrote before this call (a summary in place of old turns, a sliding window, an edit), 0 when it only
    added messages."""
    def pick(cands):
        """The best of (key, entry) candidates, and whether another conversation's call has the same key."""
        best_key = max(key for key, _ in cands)
        best = [e for key, e in cands if key == best_key]
        top = best[-1]
        return top, any(e["conversation"] != top["conversation"] for e in best)

    found = None
    linked = [((e["k"], i), e) for i, e in enumerate(earlier) if carries(messages, e)]
    if linked:
        found = pick([((k, 0), e) for (k, _), e in linked])
    # An input the same as that of a call that got an answer: a vote or a second sample, which starts a conversation.
    earlier_ = earlier
    earlier = [e for e in earlier if not (e["answered"] and e["k"] == len(e["messages"]) == len(messages))]
    if found is None:
        whole = [((len(e["messages"]),), e) for e in earlier if 0 < e["k"] == len(e["messages"])]
        found = pick(whole) if whole else None
    if found is None:
        longer = [((e["k"],), e) for e in earlier if grown(messages, e["messages"], e["k"])]
        found = pick(longer) if longer else None
    guess = False
    if found is None:
        start = [((e["k"],), e) for e in earlier if e["k"] >= 2]
        found, guess = (pick(start), True) if start else (None, False)
    if found is None:
        return {"conversation": max((e["conversation"] for e in earlier_), default=0) + 1, "skipped": 0,
                "continues": None, "unsure": False, "dropped": 0}
    e, unsure = found
    k = e["k"]
    # A transcript in one message that grows with each step (grown()) only added text: nothing dropped.
    dropped = 0 if grown(messages, e["messages"], k) else removed(e["messages"][k:], messages[k:])
    if k == len(e["messages"]) and len(messages) > k and is_answer_of(messages[k], e):
        k += 1
    return {"conversation": e["conversation"], "skipped": k, "continues": e["id"], "unsure": unsure or guess,
            "dropped": dropped}


def removed(before, after):
    """How many of the messages `before` are not among `after` (a message of `after` stands for one of `before` at most)."""
    rest = list(after)
    n = 0
    for m in before:
        if m in rest:
            rest.remove(m)
        else:
            n += 1
    return n


def resent_reply(m, earlier, conversation):
    """Whether the message m is exactly the answer of an earlier model call of the conversation, sent again
    (is_answer_of), e.g. the last turn kept after a summary. It isn't new: the page shows that answer with its own call."""
    return any(e["conversation"] == conversation and is_answer_of(m, e) for e in earlier)


def with_starts(messages, earlier):
    """earlier with each entry's k: the messages it has in common with this input at the start."""
    return [{**e, "k": shared_start(e["messages"], messages)} for e in earlier]


def entry(chunk, messages, earlier):
    """earlier with the data-llm chunk of a model call that ended added (place)."""
    data = chunk["data"]
    placed = place(messages, with_starts(messages, earlier))
    reply = data.get("reply")
    return earlier + [{"id": chunk.get("id"), "messages": messages, "conversation": placed["conversation"],
                       "marks": reply_marks(reply), "answer": reply_answer(reply), "answered": reply is not None and data.get("state") != "error"}]


def earlier_inputs(chunks, end):
    """The model calls of a request before chunks[end], oldest first (place)."""
    earlier = []
    for c in chunks[:end]:
        messages = llm_messages(c)
        if messages is not None:
            earlier = entry(c, messages, earlier)
    return earlier


def text_hash(text):
    return hashlib.sha256(text.encode("utf-8", "replace")).hexdigest()


def slim(chunk, earlier=(), systems=None):
    """The chunk as we send it. A data-llm chunk carries, in place of its messages (the model's input), only the
    messages that are new since the model call it continues (place: `conversation`, `continues`, `skipped` and
    `newMessages`, `conversationUnsure` when we can't tell, and `dropped` when the student's code removed or rewrote
    earlier messages), each in full. An earlier model call's answer sent again unchanged is not new, so we leave it out.
    earlier: the request's model calls before it (earlier_inputs). A
    system message goes as its SHA-256 (`system`), and its text once per team (systems: hash -> text, which we fill).
    The chunk in run.chunks stays as it is."""
    messages = llm_messages(chunk)
    if messages is None:
        return chunk
    earlier = list(earlier)
    placed = place(messages, with_starts(messages, earlier))
    skipped = placed["skipped"]
    fresh = [m for m in messages[skipped:] if not resent_reply(m, earlier, placed["conversation"])]
    out = []
    for m in fresh:
        if isinstance(m, dict) and m.get("role") in ("system", "developer") and isinstance(m.get("text"), str) and m["text"]:
            h = text_hash(m["text"])
            if systems is not None:
                systems.setdefault(h, m["text"])
            m = {k: v for k, v in m.items() if k != "text"}
            m["system"] = h
        out.append(m)
    data = {k: v for k, v in chunk["data"].items() if k != "messages"}
    where = {"conversation": placed["conversation"], "skipped": skipped,
             **({"continues": placed["continues"]} if placed["continues"] is not None else {}),
             **({"conversationUnsure": True} if placed["unsure"] else {}),
             **({"dropped": placed["dropped"]} if placed["dropped"] else {})}
    return {**chunk, "data": {**data, **where, "newMessages": out}}


def slim_legacy(chunk):
    """The chunk as we send it to an older course app (no fullTrace in hello's answer): a data-llm chunk's messages (the
    model's input) cut to MESSAGE_TEXT_MAX characters per text and CALL_TEXT_MAX in all. Each message keeps chars, its
    full length. The chunk in run.chunks stays as it is."""
    data = chunk.get("data") if chunk.get("type") == "data-llm" else None
    messages = data.get("messages") if isinstance(data, dict) else None
    if not isinstance(messages, list):
        return chunk
    left = [CALL_TEXT_MAX]

    def cut(text):
        if not isinstance(text, str):
            return text
        out = text[:max(0, min(MESSAGE_TEXT_MAX, left[0]))]
        left[0] -= len(out)
        return out

    out = []
    for m in messages:
        if isinstance(m, dict):
            m = {**m, "text": cut(m.get("text"))} if "text" in m else dict(m)
            if isinstance(m.get("toolCalls"), list):
                m["toolCalls"] = [{**t, "arguments": cut(t.get("arguments"))} if isinstance(t, dict) else t
                                  for t in m["toolCalls"]]
        out.append(m)
    return {**chunk, "data": {**data, "messages": out}}


def size(value):
    return len(json.dumps(value, default=str, separators=(",", ":")))


def cut_value(value):
    """value, or {cut, chars, preview}, the form that the page notes as cut, if hard_cut's limits would change it or
    it is long even so, e.g. many short texts in lists of lists."""
    if size(value) <= HARD_MAX // 4 and short(value, HARD_TEXT, HARD_ITEMS) == value:
        return value
    if isinstance(value, dict) and value.get("cut") and isinstance(value.get("preview"), str):  # cut before: its full length
        return {"cut": True, "chars": value.get("chars"), "preview": value["preview"][:HARD_TEXT]}
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, default=str)
    return {"cut": True, "chars": len(text), "preview": text[:HARD_TEXT]}


def marked(value, limit=HARD_TEXT, items=HARD_ITEMS):
    """value with each text over limit characters and, with items, each list and dict over that many items as
    {cut, chars, preview}, the form that the page notes as cut. Nothing gets shorter without its full length."""
    if isinstance(value, str):
        return value if len(value) <= limit else {"cut": True, "chars": len(value), "preview": value[:limit]}
    if not isinstance(value, (dict, list)):
        return value
    if isinstance(value, dict) and value.get("cut") and isinstance(value.get("preview"), str):  # cut before: its full length
        return {"cut": True, "chars": value.get("chars"), "preview": value["preview"][:limit]}
    if items is not None and len(value) > items:
        text = json.dumps(value, ensure_ascii=False, default=str)
        return {"cut": True, "chars": len(text), "preview": text[:limit]}
    if isinstance(value, dict):
        return {k: marked(v, limit, items) for k, v in value.items()}
    return [marked(v, limit, items) for v in value]


def hard_message(m):
    """A message of a data-llm chunk for hard_cut. Its text and its calls' arguments are cut, and keep their full length
    in `chars`, as the app reads them. Calls past the limit become one empty call with their length."""
    if not isinstance(m, dict):
        return marked(m)
    out = marked({k: v for k, v in m.items() if k not in ("text", "toolCalls")})
    text = m.get("text")
    if "text" in m:
        out["text"] = short(text, HARD_TEXT)
    if isinstance(text, str) and len(text) > HARD_TEXT:
        out.setdefault("chars", len(text))
    calls = m.get("toolCalls")
    if isinstance(calls, list):
        def call(t):
            if not isinstance(t, dict):
                return marked(t)
            args = t.get("arguments")
            more = {"chars": len(args)} if isinstance(args, str) and "chars" not in t else {}
            return {**marked({k: v for k, v in t.items() if k != "arguments"}), "arguments": short(args, HARD_TEXT), **more}
        out["toolCalls"] = [call(t) for t in calls[:HARD_ITEMS]]
        if len(calls) > HARD_ITEMS:
            rest = json.dumps(calls[HARD_ITEMS - 1:], ensure_ascii=False, default=str)
            out["toolCalls"][-1] = {"id": "", "name": "", "arguments": rest[:HARD_TEXT], "chars": len(rest)}
    return out


def hard_cut(chunk):
    """A chunk as we send it (slim), which alone was too long for one upload (413 too_long): each text over HARD_TEXT
    characters and each list over HARD_ITEMS items as {cut, chars, preview} (marked), or, if that is still over HARD_MAX
    bytes of JSON, a placeholder that keeps its number. The page says what we cut: an input, a result, a model's answer or
    a claim's fields becomes {cut, chars, preview} (cut_value), a company, a step's name or an error too (marked), a
    message keeps its full length in `chars` (hard_message), messages past the limit become one empty message with their
    length, and a cut printed output or traceback keeps its full length (stdoutChars, traceChars)."""
    c = marked(chunk)
    kind, data = chunk.get("type"), chunk.get("data")
    for k in {"tool-input-available": ("input",), "tool-output-available": ("output",)}.get(kind, ()):
        if k in chunk:
            c[k] = cut_value(chunk[k])
    if not isinstance(data, dict):
        return c if size(c) <= HARD_MAX else CUT
    for k in {"data-llm": ("reply",), "data-step": ("args", "result"), "data-result": ("key",)}.get(kind, ()):
        if k in data:
            c["data"][k] = cut_value(data[k])
    if kind == "data-result":
        for k in ("stdout", "trace"):
            text = data.get(k)
            if isinstance(text, str) and len(text) > HARD_TEXT:
                c["data"][k] = text[:HARD_TEXT]
                c["data"][f"{k}Chars"] = len(text)
    for k in ("newMessages", "messages"):
        fresh = data.get(k)
        if kind == "data-llm" and isinstance(fresh, list):
            c["data"][k] = [hard_message(m) for m in fresh[:HARD_ITEMS]]
            if k == "newMessages" and len(fresh) > HARD_ITEMS:
                rest = json.dumps(fresh[HARD_ITEMS - 1:], ensure_ascii=False, default=str)
                c["data"][k][-1] = {"role": "?", "text": rest[:HARD_TEXT], "chars": len(rest)}
    claims = data.get("claims")
    if kind == "data-claims" and isinstance(claims, list) and isinstance(c["data"]["claims"], list):
        for out, claim in zip(c["data"]["claims"], claims):
            if isinstance(claim, dict) and "fields" in claim:
                out["fields"] = cut_value(claim["fields"])
    return c if size(c) <= HARD_MAX else CUT


def fit(chunks, max_bytes=BATCH_BYTES, max_chunks=BATCH_CHUNKS, hard=(), earlier=(), systems=None, full=False):
    """The first chunks, slimmed, up to about max_bytes of JSON and max_chunks chunks (always at least one). hard: the
    positions in chunks of the chunks that we send hard_cut(). earlier: the request's model calls before chunks[0]
    (earlier_inputs). full: the app takes new messages in full (slim), else slim_legacy."""
    out, total = [], 0
    earlier = list(earlier)
    for i, c in enumerate(chunks[:max_chunks]):
        messages = llm_messages(c)
        sent = slim(c, earlier, systems) if full else slim_legacy(c)
        c = hard_cut(sent) if i in hard else sent
        if messages is not None:
            earlier = entry(chunks[i], messages, earlier)
        n = size(c)
        if out and total + n > max_bytes:
            break
        out.append(c)
        total += n
    return out


def piece_of(text, at, max_bytes=PIECE_BYTES):
    """The piece of text that starts at `at`, at most max_bytes of JSON."""
    n = max(1, max_bytes // 2)
    while n > 1 and size(text[at:at + n]) > max_bytes:
        n //= 2
    return text[at:at + n]


# What the team's process runs before it starts (keep_whole_output). A copy of everything it prints goes straight to
# its child-output.txt, because a process that we kill never sends what it printed. A lone surrogate in what it printed
# or in a traceback becomes "?", so that it can't end the request or lose the error. Only a tool call stays strict: its
# arguments must reach the tool as they are, and the student's code gets the error at the call.
KEEP_PRINTED = """
import io, os, types
child = sys.modules[{module!r}]
child.OUTPUT_KEPT = sys.maxsize
sys.stdout.reconfigure(errors="replace")  # what the module prints as it loads, before Printed takes over
copy = os.dup(1)

class Printed(io.StringIO):
    def write(self, s):
        n = super().write(s)
        try:
            os.write(copy, s.encode("utf-8", "replace"))
        except OSError:
            pass
        return n

def send(self, msg):
    errors = "strict" if msg.get("op") == "call" else "replace"
    self._w.write(child.json.dumps(msg, ensure_ascii=False).encode("utf-8", errors) + b"\\n")
    self._w.flush()

child.io = types.SimpleNamespace(StringIO=Printed)
child.Channel.send = send
"""


def printed_by(child):
    """What the team's process printed since run() started, from the copy in child-output.txt (KEEP_PRINTED)."""
    at = getattr(child, "printed_at", None)
    if at is None:
        return ""
    try:
        with open(child.output.name, "rb") as f:
            f.seek(at)
            return f.read().decode("utf-8", "replace")
    except OSError:
        return ""


def keep_whole_output(package, server):
    """The starter code keeps only 20,000 characters of a request's printed output and traceback: the team's process
    sends the last 20,000 of what it printed (child.py), the runner keeps the last 20,000 of both (isolation.py), and
    chat_ui keeps the first 20,000 for the page (server.py). A log line over 256 KB loses its text (runner.py). Here, with
    the same starter code, the page and log.jsonl get all of it, as with OUTPUT_MAX in Connector.hello, and log.jsonl keeps
    every other event whole too. The other callers
    of the starter code (chat.py, run_practice.py, our grader) stay as they are, because this runs only in connect.py.
    A request that ends before its process does (Stop, a hard time limit, a process that dies) gets what the process
    printed up to then (printed_by)."""
    isolation = importlib.import_module(f"{package}.isolation")
    runner = importlib.import_module(f"{package}.runner")
    # The team's process starts with BOOT, also in the sandbox.
    isolation.BOOT = isolation.BOOT.replace("main(int(", KEEP_PRINTED.format(module=f"{package}.child") + "main(int(")
    grading_limit = isolation.MAX_LINE
    isolation.MAX_LINE = sys.maxsize  # else a request that printed 16 MB would end with an error
    child = isolation.ChildProcess
    recv, run, start = child._recv, child.run, child.start

    def whole_recv(self, deadline):
        m = recv(self, deadline)
        if m.get("op") in ("done", "loaded"):
            self.whole = m
        elif len(json.dumps(m, ensure_ascii=False).encode("utf-8", "replace")) >= grading_limit:
            # Only printed output and tracebacks go past the limit: a tool call this long ends as it does in grading.
            raise isolation.ProtocolError("message too long")
        return m

    def whole(method):
        def wrapped(self, *args, **kwargs):
            self.whole = {}
            out = method(self, *args, **kwargs)
            for k in ("trace", "stdout"):
                if k in out and isinstance(self.whole.get(k), str):
                    out[k] = self.whole[k]
            return out
        return wrapped

    whole_run = whole(run)

    def run_to_end(self, *args, **kwargs):
        self.printed_at = os.fstat(self.output.fileno()).st_size
        out = whole_run(self, *args, **kwargs)
        self.returned = True
        out.setdefault("stdout", printed_by(self))  # no "done" from the process: a timeout, or it died
        return out

    child._recv, child.run, child.start = whole_recv, run_to_end, whole(start)

    def whole_log(logf):
        def write(ev):
            # Every event whole, however long: the page says that all of a value it cut is in this file.
            logf.write(json.dumps(ev, ensure_ascii=False, default=str) + "\n")
        return write

    runner.log_writer = whole_log
    # Every text the page shows in full. Only a request's text and a traveler's answer keep their limits: over them, we say so.
    clean_text = server.clean_text
    kept = (getattr(server, "TEXT_MAX", 200_000) + 1, getattr(server, "ANSWER_MAX", 4_000))
    server.clean_text = lambda s, limit: clean_text(s, limit if limit in kept else sys.maxsize)
    finish, work = server.Run._finish, server.Run._work

    def finish_with_printed(self, summary, crash):
        # Stop ends the request here at once, while its process still runs, and the end box can't change after this.
        running = getattr(self, "child", None)
        if not self.final and "stdout" not in self.ends and running is not None:
            self.ends["stdout"] = printed_by(running)
        finish(self, summary, crash)

    def work_with_log(self):
        work(self)
        # Stop during a model call ends run_set() at once, so the log has no "stdout" line yet.
        running = getattr(self, "child", None)
        if running is not None and hasattr(running, "printed_at") and not hasattr(running, "returned"):
            try:
                with open(self.out / "log.jsonl", "a", errors="replace") as f:
                    f.write(json.dumps({"req": self.rid, "kind": "stdout", "text": printed_by(running)},
                                       ensure_ascii=False) + "\n")
            except OSError:
                pass

    server.Run._finish, server.Run._work = finish_with_printed, work_with_log


def connect_sha256():
    """The SHA-256 of this connect.py, so that the course app knows whether a newer one is ready; None if we can't read it."""
    try:
        return hashlib.sha256(Path(__file__).read_bytes()).hexdigest()
    except OSError:
        return None


def split_state(full):
    """(info, state) from Hub.state(): the static fields for hello, and the small fields that change."""
    return {k: v for k, v in full.items() if k not in NOT_INFO}, {k: full.get(k) for k in STATE_KEYS}


def short(value, limit=1_000, items=None):
    """value with each text cut to limit characters and, with items, each list and dict to that many items."""
    if isinstance(value, str):
        return value[:limit]
    if isinstance(value, dict):
        return {k: short(v, limit, items) for k, v in list(value.items())[:items]}
    if isinstance(value, list):
        return [short(v, limit, items) for v in value[:items]]
    return value


def state_of(hub):
    """The fields of Hub.state() that change (split_state's state), without building the rest, at most STATE_MAX
    bytes of JSON (with the lock held)."""
    run = hub.run
    state = {"version": hub.version,
             "run": None if run is None else {"state": run.state, "messageId": run.message_id,
                                              "busy": run.thread.is_alive(), "segments": run.segments},
             "cap": hub.gateway.max_cost, "spent": round(hub.gateway.spent, 6), "budgetLeft": hub.budget_left,
             "setup": hub.setup_view(), "modelProblem": hub.gateway.settings_problem()}
    return state if size(state) <= STATE_MAX else marked(state, 500, None)


def fit_info(info, max_bytes=INFO_MAX):
    """hello's info at most max_bytes of JSON: if it is larger, we cut the practice requests' texts (the page starts
    a practice request by its id)."""
    for limit in (None, 2_000, 500, 100, 0):
        practice = info.get("practice")
        if limit is not None and isinstance(practice, list):
            info = {**info, "practice": [{**p, "text": p.get("text", "")[:limit]} if isinstance(p, dict) else p
                                         for p in practice]}
        if size(info) <= max_bytes:
            break
    return info


# ---- the connection ----------------------------------------------------------------------------------------------

class Link:
    """One hello's session. Its two loops try again on the same session after a network error or a 5xx answer, until
    the app would have dropped us (gone_s). The session is dead after 404 unknown_session, a gone answer or a stop,
    with why: (message key, wait in seconds or None for the next backoff, reason)."""

    def __init__(self, session, poll_s=25, gone_s=GONE_S):
        self.session, self.poll_s, self.gone_s = session, poll_s, gone_s
        self.dead = threading.Event()
        self.why = None
        self.lock = threading.Lock()
        self.heard = time.time()   # the app's last answer on this session
        self.answers = 0           # answers on this session so far, so that a wait in one loop ends at an answer to the other
        self.trouble = None        # the message we printed for the current failures, until an answer comes

    def kill(self, why=None):
        if not self.dead.is_set():
            self.why = why
            self.dead.set()


class Connector:
    """Runs the hub's requests for the Chat tab: commands from the long poll, chunks and state back up."""

    def __init__(self, hub, app, info, server, host="", say=print, backoff=None, page=None):
        self.hub, self.app, self.info, self.server, self.host, self.say = hub, app, info, server, host, say
        self.page = page         # the Chat tab's address, or None if we can't tell it from P2_BASE_URL
        self.skip = set()        # requests whose chunks we no longer send (413 too_large)
        self.backoff = backoff or Backoff()
        self.commands = queue.Queue()
        self.acks = {}           # command id -> its ack, for the next uploads, in order (with the hub's lock held)
        self.done = {}           # command id -> its ack, or None while it waits or runs (with the hub's lock held)
        self.sent = (None, 0)    # (messageId, chunks) that the app has, for the flush after Ctrl+C
        self.fatal = None        # a message: we stop, without connecting again (set with the hub's lock held)
        self.stopping = False    # Ctrl+C (set with the hub's lock held)
        self.worker = None       # the thread of command_loop
        self.link = None
        self.runs = collections.deque()  # every request started, oldest first, until the app has all its chunks
        self.hard = set()        # (messageId, chunk number) of the chunks we send hard_cut()
        self.acked = set()       # requests that ended and of which the app has every chunk
        self.full = False        # the app takes each model call's new messages in full, in pieces (hello's fullTrace)
        self.whole_output = False  # keep_whole_output() ran
        self.systems = {}        # SHA-256 -> text of the system messages we have seen (slim)
        self.known = set()       # the system messages the app has or refused: hello's systems, and those we sent since
        self.system_at = {}      # SHA-256 -> characters of that system message that the app has so far
        self.piece = None        # (messageId, chunk number, characters the app has) of the chunk we send in pieces

    def closed(self):
        """We start no new work: after Ctrl+C, or after a stop for good, e.g. another computer took over."""
        return self.stopping or self.fatal is not None

    def refusal(self, cmd):
        """The ack of a command that we don't run because we stop: after Ctrl+C an error for the page, after a stop for
        good none (nobody would get it)."""
        return None if self.fatal is not None else {"id": cmd.get("id"), "ok": False, "error": M["stopping_ack"]}

    # ---- commands: as Handler.do_POST in chat_ui/server.py ---------------------------------------------------
    def handle(self, cmd):
        cid, kind = cmd.get("id"), cmd.get("kind")
        try:
            ack = self._handle(kind, cmd)
        except Exception as e:  # a bug of ours: the page gets an answer, and the terminal has the traceback
            traceback.print_exc()
            ack = {"ok": False, "error": M["command_failed"].format(error=f"{type(e).__name__}: {e}")}
        return None if ack is None else {"id": cid, **ack}

    def _handle(self, kind, cmd):
        """The command's ack without its id, or None. Each kind checks closed() under the hub's lock before it acts, so
        that nothing happens after Ctrl+C or a stop for good, also when one comes after command_loop's check."""
        hub = self.hub

        def refused():
            refusal = self.refusal(cmd)
            return None if refusal is None else {k: v for k, v in refusal.items() if k != "id"}

        if kind == "start":
            body = cmd.get("body") if isinstance(cmd.get("body"), dict) else {}
            last = hub.run
            if last is not None and last.stopped:
                last.thread.join(timeout=self.server.STOP_WAIT_S)  # a stopped request ends within a second or so
            with hub.cond:
                if self.closed():  # Ctrl+C or another computer during the wait: no new request
                    return refused()
                run, err = hub.start(body)
                if not err:
                    self.runs.append(run)
            if err:
                return {"ok": False, "error": err}
            if run.mode == "replay":
                self.say(M["request_replay"].format(n=run.number, rid=run.rid, human=M["you_answer"] if run.human else ""))
            else:
                self.say(M["request_free"].format(n=run.number, chars=len(run.text)))
            return {"ok": True, "messageId": run.message_id, "start": 0}
        if kind == "answer":
            with hub.cond:
                if self.closed():
                    return refused()
                run = hub.run
                waiting = (run.waiting or {}) if run is not None else {}
                err = "We aren't waiting for an answer now." if run is None else \
                    run.answer(str(cmd.get("toolCallId")), str(cmd.get("answer") or ""))
                if err:
                    return {"ok": False, "error": err}
                start = max(i for i, c in enumerate(run.chunks) if c["type"] == "start")
            self.say(M["answer"].format(number=waiting.get("number"), topic=waiting.get("topic")))
            return {"ok": True, "messageId": run.message_id, "start": start}
        if kind == "stop":
            with hub.cond:
                if self.closed():
                    return refused()
                if hub.run is not None and not hub.run.final:
                    hub.run.stop()
            self.say(M["stop"])
            return {"ok": True}
        if kind == "rebuild":
            with hub.cond:
                if self.closed():
                    return refused()
                hub.rebuild()
            self.say(M["rebuild"])
            return {"ok": True}
        return {"ok": False, "error": M["unknown_command"]}

    def take(self, cmd):
        """A command from the long poll. The app hands a command out again, with the same id, until it has our ack: we
        run each id once, one command after the other, and answer a repeat with the ack we keep, or with nothing while
        the command waits or runs."""
        cid = cmd.get("id")
        with self.hub.cond:
            if self.closed():
                refusal = self.refusal(cmd) if cid not in self.done else self.done[cid]
                if refusal is not None:
                    self.queue_ack(refusal)
                return
            if cid in self.done:
                if self.done[cid] is not None:
                    self.queue_ack(self.done[cid])
                return
            self.done[cid] = None
            for old in [k for k, v in self.done.items() if v is not None][:max(0, len(self.done) - ACKS_KEPT)]:
                del self.done[old]
        self.commands.put(cmd)

    def command_loop(self):
        while True:
            cmd = self.commands.get()
            if cmd is None:
                return
            if self.closed():  # a command that waited in the queue: we don't run it
                self.refuse(cmd)
                continue
            ack = self.handle(cmd)
            if ack is None:
                continue
            with self.hub.cond:
                self.done[cmd.get("id")] = ack
                self.queue_ack(ack)

    def queue_ack(self, ack):
        """An ack for the next upload, once per id (with the hub's lock held)."""
        self.acks.setdefault(ack.get("id"), ack)
        self.hub.cond.notify_all()

    def next_acks(self):
        """At most ACKS_PER_UPLOAD acks for one upload, the oldest first; the rest wait (with the hub's lock held)."""
        ids = list(self.acks)[:ACKS_PER_UPLOAD]
        return [self.acks.pop(i) for i in ids]

    def shut(self, timeout=None):
        """Ctrl+C or a stop for good: take no more commands, drop the waiting ones, and wait for the running one, so
        that nothing starts after we stop the hub's request."""
        with self.hub.cond:
            self.stopping = True
        while True:
            try:
                cmd = self.commands.get_nowait()
            except queue.Empty:
                break
            if cmd is not None:
                self.refuse(cmd)
        self.commands.put(None)
        if self.worker is not None:
            self.worker.join(self.server.STOP_WAIT_S + 5 if timeout is None else timeout)

    def refuse(self, cmd):
        refusal = self.refusal(cmd)
        with self.hub.cond:
            if refusal is not None:
                self.done[cmd.get("id")] = refusal
                self.queue_ack(refusal)

    def keep(self, acks):
        """Acks that didn't arrive: we send them again first with the next upload, also after a new hello."""
        if acks:
            with self.hub.cond:
                self.acks = {**{a.get("id"): a for a in acks}, **self.acks}

    def watch_loop(self):
        """One line in the terminal when a request has ended, and that we wait for the next one."""
        hub, told = self.hub, set()
        while True:
            with hub.cond:
                run = hub.run
                ended = run is not None and run.final and not run.thread.is_alive() and run.number not in told
                if not ended:
                    hub.cond.wait(0.5)
                    continue
                told.add(run.number)
                claims = sum(1 for c in run.claims if isinstance(c, dict) and not c.get("no_claim"))
                usd = run.usd if isinstance(run.usd, (int, float)) else 0.0
            if self.stopping:
                return
            self.say(M["ended"].format(n=run.number, claims=claims_text(claims), usd=usd))
            self.say(M["waiting"])

    # ---- failures --------------------------------------------------------------------------------------------
    def stop_for(self, message, link=None):
        """Stop for good, e.g. for a refused token or another computer. message None: quietly, e.g. after our bye."""
        with self.hub.cond:
            if self.fatal is None:
                self.fatal = message or ""
        if link is not None:
            link.kill()

    def heard(self, link, backoff):
        """An answer on the session: the failures, if any, are over."""
        backoff.reset()
        with link.lock:
            link.heard = time.time()
            link.answers += 1
            trouble, link.trouble = link.trouble, None
        if trouble and not link.dead.is_set():
            self.say(M["connected_again"])

    def trouble(self, link, backoff, why):
        """A network error, a 5xx or a 429 on the session: wait and try the same session again. Once the app would
        have dropped us, say hello again. Returns False when the session is dead."""
        key, wait, reason = why
        if time.time() - link.heard > link.gone_s:
            with link.lock:
                said = link.trouble is not None
            link.kill(("asleep", 0 if said else None, None))
            return False
        wait = backoff.next() if wait is None else max(0.5, min(60, wait))
        with link.lock:
            new, link.trouble = link.trouble != key, key
            answers = link.answers
        if new:
            self.tell(key, wait, reason)
        end = time.time() + wait
        while time.time() < end:  # until the wait is over, the session ends, or the other loop gets an answer
            if link.dead.wait(min(0.1, max(0.0, end - time.time()))):
                return False
            if link.answers != answers:
                backoff.reset()
                break
        return True

    def failed(self, link, backoff, e):
        """An AppError on next or events: stop, try again, or end the session. Returns True to try again."""
        what, arg = verdict(e)
        if what == "stop":
            self.stop_for(arg, link)
            return False
        if what == "retry":
            return self.trouble(link, backoff, arg)
        link.kill(arg)
        return False

    def tell(self, key, wait, reason=None):
        self.say(M[key].format(host=self.host, why=reason, message=reason, wait=seconds(wait)))
        if self.busy():
            self.say(M["keeps_running"])

    # ---- hello and the two loops of a session ------------------------------------------------------------------
    def hello(self):
        with self.hub.cond:
            state = state_of(self.hub)
        answer = self.app.post("hello", {"protocol": PROTOCOL, "info": self.info, "state": state}, SEND_TIMEOUT_S)
        session = answer.get("session")
        if answer.get("protocol") != PROTOCOL or not isinstance(session, str) or not session:
            raise AppError(400, "invalid_request", "")
        number = lambda k, default: answer[k] / 1000 if isinstance(answer.get(k), (int, float)) and answer[k] > 0 \
            else default  # noqa: E731
        self.full = answer.get("fullTrace") == 1
        if self.full:
            # The app takes every value in full: chat_ui then keeps each message text, tool result and model answer
            # for the Chat tab in full, instead of 64 KB each and 200,000 characters of messages per model call.
            self.server.OUTPUT_MAX = sys.maxsize
            self.server.MAX_CHARS = sys.maxsize
            if not self.whole_output:
                keep_whole_output(self.info["package"], self.server)
                self.whole_output = True
            systems = answer.get("systems")
            # The app's list in place of ours, so that we send a refused system message again. A new session has no pieces.
            self.known = {h for h in systems if isinstance(h, str)} if isinstance(systems, list) else set()
            self.system_at = {}
        return Link(session, number("pollMs", 25), number("goneAfterMs", GONE_S))

    def guarded(self, loop, link=None):
        """loop(link), or loop() without a link: a bug of ours prints the traceback, instead of ending the thread
        without a word, and ends the session (we say hello again)."""
        try:
            loop(link) if link is not None else loop()
        except Exception as e:
            traceback.print_exc()
            if link is not None:
                link.kill(("lost", None, type(e).__name__))

    def poll_loop(self, link):
        timeout = max(40, link.poll_s + POLL_MARGIN_S)
        backoff = Backoff()
        while not link.dead.is_set():
            try:
                answer = self.app.post("next", {"session": link.session}, timeout)
            except AppError as e:
                if self.failed(link, backoff, e):
                    continue
                return
            except Unreachable as e:
                if self.trouble(link, backoff, ("lost", None, e.why)):
                    continue
                return
            if link.dead.is_set():  # an old session: its commands are not ours to run
                return
            self.heard(link, backoff)
            gone = answer.get("gone")
            if gone == "replaced":
                return self.stop_for(M["replaced"], link)
            if gone == "bye":
                return self.stop_for(None, link)
            if gone == "shutdown":
                return link.kill(("restarting", None, None))
            if gone == "gone":
                return link.kill(("asleep", None, None))
            if gone:
                return link.kill(("lost", None, str(gone)[:100]))
            commands = answer.get("commands")
            for cmd in commands if isinstance(commands, list) else []:
                if isinstance(cmd, dict):
                    self.take(cmd)

    def target(self, skip=()):
        """The request whose chunks we send now (with the hub's lock held): the oldest request started that the app
        doesn't have all of yet, in the order they started, also when hub.start() has started several meanwhile; else
        hub.run, which we send again after a hello. skip: the session's requests that we don't send, besides self.skip."""
        now = self.hub.run
        if now is not None and now not in self.runs:  # started without a command, e.g. in a test
            self.runs.append(now)
        over = lambda r: r.message_id in self.skip or r.message_id in self.acked  # noqa: E731  (for good)
        while self.runs and self.runs[0] is not now and over(self.runs[0]):
            self.runs.popleft()
        for r in self.runs:
            if r is now or not (over(r) or r.message_id in skip):
                return r
        return now

    def send_loop(self, link):
        """Acks, the state when it changes, and the chunks of the request of target() from the number the app has.
        After a hello we start again with nothing sent, so the request goes again from 0, with its user message."""
        hub = self.hub
        backoff = Backoff()
        have_mid, have_n = None, 0
        last_state = None
        too_large = self.skip  # 413 too_large: we never send that request again
        skip = set()           # this session only: 400, or a count that doesn't move; a new hello tries them again
        skipped = lambda mid: mid in too_large or mid in skip  # noqa: E731
        stalls, max_chunks = 0, BATCH_CHUNKS
        system_left = False    # the app took a piece of a system message, and the next piece goes without waiting for chunks
        while True:
            with hub.cond:
                while True:
                    if link.dead.is_set():
                        return
                    run = self.target(skip)
                    state = state_of(hub)
                    pending = run is not None and not skipped(run.message_id) and \
                        (run.message_id != have_mid or len(run.chunks) > have_n)
                    if self.acks or state != last_state or pending or system_left:
                        break
                    hub.cond.wait(0.5)
            if link.dead.wait(GATHER_S):
                return
            with hub.cond:
                acks = self.next_acks()
                run = self.target(skip)
                state = state_of(hub)
                body, part = {"session": link.session}, None
                if acks:
                    body["acks"] = acks
                if state != last_state:
                    body["state"] = state
                if run is not None and not skipped(run.message_id) and \
                        (run.message_id != have_mid or len(run.chunks) > have_n):
                    start = have_n if run.message_id == have_mid else 0
                    part = {"messageId": run.message_id, "from": start}
                    if start == 0:
                        # The one thing we send about this computer: the folder of this request's log.jsonl, for the page's notes.
                        user = run.user if isinstance(run.user, dict) else {}
                        meta = user.get("metadata") if isinstance(user.get("metadata"), dict) else {}
                        part["user"] = {**user, "metadata": {**meta, "logs": str(Path(run.out).resolve())}}
                    chunks = run.chunks[start:start + max_chunks]  # Run.emit only appends, so a copy of the list is enough
                    earlier = earlier_inputs(run.chunks, start) if self.full else []
                    number, log, sending = run.number, run.out / "log.jsonl", run
            if part is not None:
                hard = {i - part["from"] for m, i in self.hard if m == part["messageId"]}
                part["chunks"] = fit(chunks, max_chunks=max_chunks, hard=hard, earlier=earlier, systems=self.systems,
                                     full=self.full)
                if self.full and len(part["chunks"]) == 1 and size(part["chunks"][0]) > PIECE_BYTES:
                    # One chunk too long for one upload: its JSON in pieces, which the app puts together again.
                    text = json.dumps(part["chunks"][0], default=str, separators=(",", ":"))
                    key = (part["messageId"], part["from"])
                    at = self.piece[2] if self.piece and self.piece[:2] == key and self.piece[2] < len(text) else 0
                    part["chunks"] = []
                    part["piece"] = {"at": at, "chars": len(text), "text": piece_of(text, at)}
                body["run"] = part
            system = next((h for h in self.systems if h not in self.known), None) if self.full else None
            if system is not None:
                text = self.systems[system]
                at = self.system_at.get(system, 0)
                body["system"] = {"hash": system, "at": at, "chars": len(text), "text": piece_of(text, at)}
                if part is not None and size(body["system"]) + size(part) > BATCH_BYTES:
                    del body["run"]  # the system message first, the chunks with the next upload
                    part = None
            try:
                answer = self.app.post("events", body, SEND_TIMEOUT_S)
            except AppError as e:
                if e.status in (400, 413):  # the same again wouldn't pass; a 5xx or a 429 keeps system_left, and waits below
                    system_left = False
                if e.code == "storage_full" and part is not None:  # the team's saved chats are full: the app took the
                    skip.add(part["messageId"])                     # acks and the state, but not this new request
                    last_state = state if "state" in body else last_state
                    self.say(M["storage_full"].format(n=number, message=e.message))
                    continue
                self.keep(acks)
                if e.status == 413 and e.code != "too_large" and part is not None and len(part["chunks"]) > 1:
                    max_chunks = max(1, len(part["chunks"]) // 2)  # too long at once: the same again, in smaller pieces
                    continue
                if e.status == 413 and e.code != "too_large" and part is not None and \
                        (part["messageId"], part["from"]) not in self.hard:
                    self.hard.add((part["messageId"], part["from"]))  # one chunk too long by itself: that one cut harder
                    continue
                if e.status == 413 and e.code == "too_large" and part is not None:  # stop sending this request's chunks
                    too_large.add(part["messageId"])
                    self.say(M["too_large"].format(message=e.message, n=number, log=log))
                    continue
                if part is not None and e.status in (400, 413):
                    skip.add(part["messageId"])
                    self.say(M["refused_chunks"].format(n=number, message=e.message or f"HTTP {e.status}", log=log))
                    continue
                if e.status in (400, 413):  # no chunks: a bug of ours in the acks or the state; we don't send them again
                    last_state = state if "state" in body else last_state
                    with hub.cond:
                        for a in acks:
                            self.acks.pop(a.get("id"), None)
                    self.say(M["refused_upload"].format(message=e.message or f"HTTP {e.status}"))
                    continue
                if self.failed(link, backoff, e):
                    continue
                return
            except Unreachable as e:
                self.keep(acks)
                if self.trouble(link, backoff, ("lost", None, e.why)):
                    continue
                return
            self.heard(link, backoff)
            if "state" in body:
                last_state = state
            system_left = False
            got = answer.get("system")
            if "system" in body and isinstance(got, dict) and got.get("hash") == body["system"]["hash"]:
                n = got.get("have")
                n = n if isinstance(n, int) and not isinstance(n, bool) and n >= 0 else 0
                if n >= body["system"]["chars"]:
                    self.known.add(got["hash"])
                    system_left = any(h not in self.known for h in self.systems)  # each goes once, so this ends
                else:
                    system_left = n > body["system"]["at"]  # only if it moved, so that we never send it in a tight loop
                self.system_at[got["hash"]] = n
            if part is None:
                continue
            max_chunks = BATCH_CHUNKS
            mid, have = answer.get("messageId"), answer.get("have")
            have = have if isinstance(have, int) and not isinstance(have, bool) and have >= 0 else 0
            moved = mid == part["messageId"] and have > part["from"]
            if "piece" in part:
                n = answer.get("piece")
                n = n if isinstance(n, int) and not isinstance(n, bool) and n >= 0 else 0
                moved = moved or (mid == part["messageId"] and n > part["piece"]["at"])
                self.piece = (part["messageId"], part["from"], n)
            have_mid, have_n = mid, have
            with hub.cond:
                self.sent = (have_mid, have_n)
                if mid == sending.message_id and have >= len(sending.chunks) and \
                        (sending.final or not sending.thread.is_alive()):
                    self.acked.add(mid)  # the app has all of it: target() may move on to the next request
                hub.cond.notify_all()
            stalls = 0 if moved else stalls + 1
            if stalls >= STALLS_MAX:  # the app keeps answering with a number that doesn't move: stop sending this one
                skip.add(part["messageId"])
                self.say(M["refused_chunks"].format(n=number, message="the count of steps doesn't move", log=log))
            elif stalls and link.dead.wait(0.5 * stalls):
                return

    def busy(self):
        with self.hub.cond:
            return self.hub.busy()

    def run(self, sleep=time.sleep):
        """Say hello, run the two loops until the session ends, and say hello again, until stop_for()."""
        self.worker = threading.Thread(target=self.command_loop, daemon=True, name="commands")
        self.worker.start()
        threading.Thread(target=self.guarded, args=(self.watch_loop,), daemon=True, name="watch").start()
        self.say(M["connecting"].format(host=self.host))
        first = True
        while self.fatal is None:
            try:
                link = self.hello()
            except Unreachable as e:
                if e.tls and first:  # later, e.g. on a captive portal network, it can pass: the request goes on
                    self.stop_for(M["tls"].format(why=e.why))
                    break
                self._pause("unreachable", self.backoff.next(), e.why, sleep)
                continue
            except AppError as e:
                what, arg = verdict(e, hello=True)
                if what == "stop":
                    self.stop_for(arg)
                    break
                key, wait, reason = arg
                self._pause(key, self.backoff.next() if wait is None else wait, reason, sleep)
                continue
            self.backoff.reset()
            self.say((M["connected_at"].format(page=self.page) if self.page else M["connected"]) if first
                     else M["connected_again"])
            if first and not self.busy():
                self.say(M["waiting"])
            first = False
            self.link = link
            for loop, name in ((self.send_loop, "send"), (self.poll_loop, "poll")):
                threading.Thread(target=self.guarded, args=(loop, link), daemon=True, name=name).start()
            while not link.dead.is_set():
                sleep(0.2)  # a short sleep, so that Ctrl+C works on every system
            self.link = None
            if self.fatal is not None:
                break
            key, wait, reason = link.why or ("lost", None, "unknown")
            self._pause(key, self.backoff.next() if wait is None else wait, reason, sleep, quiet=wait == 0)
        if self.fatal:
            self.say(self.fatal)

    def _pause(self, key, wait, reason, sleep, quiet=False):
        if not quiet:
            self.tell(key, wait, reason)
        end = time.time() + wait
        while self.fatal is None and time.time() < end:
            sleep(min(0.2, max(0.0, end - time.time())))

    # ---- Ctrl+C --------------------------------------------------------------------------------------------------
    def flush(self, timeout=FLUSH_S):
        """Wait a moment until the app has the current request's last chunks, e.g. its "Stopped". True if it has."""
        end = time.time() + timeout
        with self.hub.cond:
            while self.link is not None and not self.link.dead.is_set() and time.time() < end:
                run = self.hub.run
                if run is None or self.sent == (run.message_id, len(run.chunks)):
                    return True
                if run.message_id in self.skip:
                    return False
                self.hub.cond.wait(0.1)
        return False

    def bye(self):
        link = self.link
        if link is None or link.dead.is_set():
            return
        try:
            self.app.post("bye", {"session": link.session}, 5)
        except (AppError, Unreachable):
            pass
        link.kill()


# ---- the starter code ----------------------------------------------------------------------------------------------

def load_chat(folder=HERE):
    """chat.py of the starter code folder as a module, with its Hub, gateway and loaders. Works with either name of the
    starter code's package, because we only use the names that chat.py imports."""
    if not (folder / "chat.py").is_file() or not (folder / "chat_ui" / "server.py").is_file():
        raise SystemExit(M["not_starter"])
    sys.path.insert(0, str(folder))  # python3 -I leaves the script's folder out of sys.path
    sys.dont_write_bytecode = True   # nothing new in the starter code folder outside runs/
    return importlib.import_module("chat")


LOOPBACK = {"127.0.0.1", "::1", "localhost"}


def base_ok(url):
    """Whether we may send the token to P2_BASE_URL (urlsplit): https, or http to this computer only (local tests)."""
    try:
        host = url.hostname
        url.port  # noqa: B018, a port that isn't a number raises ValueError
    except ValueError:
        return False
    if not host:
        return False
    return url.scheme == "https" or (url.scheme == "http" and host in LOOPBACK)


def page_of(url):
    """The Chat tab's address for P2_BASE_URL (urlsplit), if its path is the usual /api/p2, else None."""
    if url.path.rstrip("/") != "/api/p2" or url.query or url.fragment or "@" in url.netloc:
        return None
    return f"{url.scheme}://{url.netloc}{PAGE_PATH}"


def starter_info(chat):
    """(package name, its version or None)."""
    package = chat.ModelGateway.__module__.split(".")[0]
    try:
        version = importlib.import_module(f"{package}.version").VERSION
    except (ImportError, AttributeError):
        version = None
    return package, version if isinstance(version, str) else None


def main(argv=None):
    started = int(time.time() * 1000)
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(errors="replace")
        except (AttributeError, ValueError):
            pass
    ap = argparse.ArgumentParser(description="Use the Chat tab of the course app with your assistant on this computer.",
                                 epilog=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--system", default=str(HERE / "team/system.py"),
                    help="your assistant: a .py file with solve(request_text, tools) (default: team/system.py)")
    ap.add_argument("--max-cost-usd", type=float, default=0.25, help="cost cap while connect.py runs (default 0.25)")
    ap.add_argument("--trains", default=os.environ.get("P2_TRAINS") or str(HERE / "data/trains.sqlite"),
                    help="the train store (default: P2_TRAINS, or data/trains.sqlite)")
    ap.add_argument("--timeout-s", type=float, default=600, help="time per request in seconds (default 600)")
    ap.add_argument("--questions", type=int, default=6, help="question limit for your own requests (default 6)")
    ap.add_argument("--sandbox", action="store_true", help="run your assistant in bubblewrap, as in our grading runs, "
                    "with the packages of packages.txt from this Python")
    ap.add_argument("--out", default="", help="folder for the logs (default runs/<time>-<process id>-connect-<system>)")
    ap.add_argument("--rules-extra", action="append", default=[], metavar="DIR",
                    help="another folder of rule documents, in the same layout as rules/ (you can give it more than once)")
    ap.add_argument("--forms-extra", action="append", default=[], metavar="DIR",
                    help="another folder of claim forms, in the same layout as forms/ (you can give it more than once)")
    a = ap.parse_args(argv)
    # The settings first: ModelGateway.from_env removes P2_TOKEN from the environment.
    base = (os.environ.get("P2_BASE_URL") or "").strip().rstrip("/")
    token = (os.environ.get("P2_TOKEN") or "").strip()
    if not base:
        raise SystemExit(M["no_base"])
    url = urlsplit(base)
    if not base_ok(url):
        raise SystemExit(M["bad_base"])
    if not token:
        raise SystemExit(M["no_token"])
    if "\r" in token or "\n" in token:  # it can't go in a header, and urllib's error would print it
        raise SystemExit(M["bad_token"])
    chat = load_chat()
    rule_dirs, form_dirs = chat.extra_dirs(a.rules_extra, a.forms_extra)
    if not Path(a.system).is_file():
        raise SystemExit(M["no_system"].format(system=a.system))
    if not Path(a.trains).is_file():
        if Path(a.trains).resolve() == (HERE / "data/trains.sqlite").resolve():
            raise SystemExit("There is no train store yet, so first run python3 -I make_store.py in the starter code folder "
                             "(once, about 25 seconds).")
        raise SystemExit(f"There is no train store at {a.trains}, so check the path you gave with --trains or P2_TRAINS.")
    practice = json.loads((HERE / "practice/practice_requests.json").read_text(encoding="utf-8"))
    out = Path(a.out) if a.out else HERE / "runs" / f"{time.strftime('%Y%m%d-%H%M%S')}-{os.getpid()}-connect-{Path(a.system).stem}"
    llm, server = sys.modules[chat.ModelGateway.__module__], sys.modules[chat.Hub.__module__]
    opener = opener_for(llm._tls_context() if url.scheme == "https" else None)
    gateway = chat.ModelGateway.from_env(a.max_cost_usd, default_backend="course",
                                         post=chat.cancellable_post(model_post(llm, opener)), sleep=chat.cancellable_sleep)
    hub = chat.Hub(system=str(Path(a.system).resolve()), gateway=gateway, data=chat.TrainData(a.trains),
                   rule_dirs=rule_dirs, form_dirs=form_dirs, out=out, practice=practice,
                   timeout_s=a.timeout_s, sandbox=a.sandbox, questions=max(1, a.questions),
                   packages=chat.team_packages() if a.sandbox else (), trains=a.trains)
    package, version = starter_info(chat)
    with hub.cond:
        info, _ = split_state(hub.state())
    info = fit_info({**info, "client": CLIENT, "connect": connect_sha256(), "starter": version, "package": package,
                     "startedAt": started})
    print(f"Logs: {out}", flush=True)
    problem = gateway.settings_problem()
    if problem:
        print(f"No model calls: {problem}", flush=True)
    print("Stop with Ctrl+C.", flush=True)
    connector = Connector(hub, App(base, token, opener.open), info, server, host=url.netloc,
                          say=lambda line: print(line, flush=True), page=page_of(url))
    try:
        try:
            connector.run()
        except KeyboardInterrupt:
            print(M["stopping"], flush=True)
    except KeyboardInterrupt:  # a second Ctrl+C right after the first
        pass
    finally:
        run = hub.run
        try:  # a second Ctrl+C ends the waits below, and we still close what we can
            connector.shut()  # no command starts anything from here on
            with hub.cond:
                run = hub.run
                running = run is not None and not run.final
                if running:
                    run.stop()
            if run is not None:
                run.thread.join(timeout=10)
            saved = connector.flush()
            connector.bye()
            if running:
                print(M["stopped_saved"] if saved else M["stopped"], flush=True)
        except KeyboardInterrupt:
            pass
        if run is None or not run.thread.is_alive():
            hub.close()
    return 1 if connector.fatal else 0  # an empty fatal: the app's answer to our own bye


if __name__ == "__main__":
    sys.exit(main())
