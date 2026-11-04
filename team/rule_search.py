"""Offline BM25 retrieval. Setup writes the index; requests only read it.

This is lexical search, so queries should use words from the document's language.
Returned offsets refer to the original document text (Python character offsets).
"""

import bisect
from collections import Counter, defaultdict
import json
import math
from pathlib import Path
import re
import unicodedata


INDEX_FILE = "rule_index.json"
INDEX_VERSION = 1


def normalize(text):
    text = unicodedata.normalize("NFKD", str(text)).casefold()
    return "".join(c for c in text if not unicodedata.combining(c))


def tokenize(text):
    return re.findall(r"[^\W_]+", normalize(text))


def document_chunks(document, size=2400, overlap=400):
    """Overlap windows, preferring line boundaries; preserve exact source text."""
    text = document["text"]
    line_starts = [0] + [m.end() for m in re.finditer(r"\n", text)]
    headings = [(m.start(), m.group(1).strip())
                for m in re.finditer(r"^#{1,6}\s+(.+)$", text, re.MULTILINE)]
    heading_starts = [offset for offset, _ in headings]
    start = 0
    while start < len(text):
        end = min(start + size, len(text))
        if end < len(text):
            boundary = text.rfind("\n", start + size // 2, end)
            if boundary >= 0:
                end = boundary + 1
        section = bisect.bisect_right(heading_starts, start) - 1
        if text[start:end].strip():
            yield {
                **{key: document[key] for key in ("doc_id", "company", "title", "language")},
                "section": headings[section][1] if section >= 0 else "",
                "start_char": start, "end_char": end,
                "start_line": bisect.bisect_right(line_starts, start),
                "text": text[start:end],
            }
        if end == len(text):
            break
        next_start = max(start + 1, end - overlap)
        boundary = text.find("\n", next_start, end)
        start = boundary + 1 if boundary >= 0 else next_start


def build_rule_index(tools):
    listing = tools.list_rule_documents()
    if "error" in listing:
        raise ValueError(listing["error"])
    chunks = []
    for metadata in listing["documents"]:
        document = tools.read_rule_document(metadata["doc_id"])
        if "error" in document:
            # Do not silently leave a company out of an apparently valid index.
            raise ValueError(document["error"])
        chunks.extend(document_chunks(document))
    postings = defaultdict(list)
    lengths = []
    for index, chunk in enumerate(chunks):
        words = tokenize(chunk["title"] + " " + chunk["section"] + " " + chunk["text"])
        lengths.append(len(words))
        for word, count in Counter(words).items():
            postings[word].append([index, count])
    payload = {"version": INDEX_VERSION, "document_count": len(listing["documents"]),
               "chunks": chunks, "lengths": lengths, "postings": dict(postings)}
    path = Path(tools.cache_dir) / INDEX_FILE
    # Setup is the only place this file is written.
    path.write_text(json.dumps(payload, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    return {"documents": payload["document_count"], "chunks": len(chunks),
            "index_bytes": path.stat().st_size}


class RuleSearch:
    def __init__(self, cache_dir):
        payload = json.loads((Path(cache_dir) / INDEX_FILE).read_text(encoding="utf-8"))
        if payload["version"] != INDEX_VERSION:
            raise ValueError("Rule index version changed: rerun setup")
        self.chunks = payload["chunks"]
        self.lengths = payload["lengths"]
        self.postings = payload["postings"]
        self.average_length = sum(self.lengths) / max(1, len(self.lengths)) or 1

    def search(self, query, company=None, top_k=5):
        """Return up to 10 passages. Company is an exact, accent-insensitive filter.

        Omit company to also search laws and cross-border documents. Scores are
        ranking values, not confidence estimates. No lexical match returns [].
        """
        top_k = max(1, min(10, int(top_k)))
        scores = defaultdict(float)
        n = len(self.chunks)
        for word in set(tokenize(query)):
            matches = self.postings.get(word, [])
            idf = math.log(1 + (n - len(matches) + 0.5) / (len(matches) + 0.5))
            for index, frequency in matches:
                if company and normalize(self.chunks[index]["company"]) != normalize(company):
                    continue
                denominator = frequency + 1.5 * (0.25 + 0.75 * self.lengths[index] / self.average_length)
                scores[index] += idf * frequency * 2.5 / denominator
        selected = []
        for index in sorted(scores, key=lambda i: (-scores[i], i)):
            chunk = self.chunks[index]
            # Avoid filling the context with nearly identical overlapping windows.
            duplicate = False
            for previous in selected:
                if previous["doc_id"] != chunk["doc_id"]:
                    continue
                overlap = min(previous["end_char"], chunk["end_char"]) - max(previous["start_char"], chunk["start_char"])
                shorter = min(previous["end_char"] - previous["start_char"], chunk["end_char"] - chunk["start_char"])
                if overlap > 0.6 * shorter:
                    duplicate = True
                    break
            if not duplicate:
                selected.append(dict(chunk, score=round(scores[index], 4)))
            if len(selected) == top_k:
                break
        return selected
