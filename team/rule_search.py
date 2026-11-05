"""Offline BM25 retrieval. Setup writes the index; requests only read it.

This is lexical search, so queries should use words from the document's language.
Returned offsets refer to the original document text (Python character offsets).
"""

import bisect
import json
from pathlib import Path
import re
import unicodedata

import numpy as np
from rank_bm25 import BM25Okapi


INDEX_FILE = "rule_index.json"
INDEX_VERSION = 2


def normalize(text):
    """
    lowercase and strip accents (NFKD, then drop combining marks). 
    """
    text = unicodedata.normalize("NFKD", str(text)).casefold()
    return "".join(c for c in text if not unicodedata.combining(c))


def tokenize(text):
    """
    tokenize splits on non-word characters. 
    For example: "Zürich" and "zurich" match, 
    and make company filtering accent-insensitive.
    """
    return re.findall(r"[^\W_]+", normalize(text))


def document_chunks(document, size=2400, overlap=400):
    """
    Cut one long document into overlapping pieces. Each
    piece can be indexed and searched on its own.
    size: window size (default 2400 characters)
    """
    text = document["text"]
    # char offset where each line begin
    line_starts = [0] + [m.end() for m in re.finditer(r"\n", text)]
    # markdown heading (`# Title`)
    headings = [(m.start(), m.group(1).strip())
                for m in re.finditer(r"^#{1,6}\s+(.+)$", text, re.MULTILINE)]
    heading_starts = [offset for offset, _ in headings]
    start = 0
    while start < len(text):
        # pick window end
        end = min(start + size, len(text))
        if end < len(text):
            boundary = text.rfind("\n", start + size // 2, end)
            if boundary >= 0:
                end = boundary + 1

        # find last heading that starts at or before the chunk's start
        section = bisect.bisect_right(heading_starts, start) - 1

        # emit chunks
        if text[start:end].strip():
            yield {
                **{key: document[key] for key in ("doc_id", "company", "title", "language")},
                "section": headings[section][1] if section >= 0 else "",
                "start_char": start, "end_char": end,
                "start_line": bisect.bisect_right(line_starts, start),
                "text": text[start:end],
            }

        # slide forward with overlap
        if end == len(text):
            break
        next_start = max(start + 1, end - overlap)
        boundary = text.find("\n", next_start, end)
        start = boundary + 1 if boundary >= 0 else next_start


def build_rule_index(tools):
    """
    Read all documents, cut them into chunks, build a lookup table,
    save into JSON file. The generated file will be used for search.
    """
    # ask the tool layer all documents
    listing = tools.list_rule_documents()
    if "error" in listing:
        raise ValueError(listing["error"])
    chunks = [] # all chunks from all docs go into this list
    # for each document
    for metadata in listing["documents"]:
        # get the full text
        document = tools.read_rule_document(metadata["doc_id"])
        if "error" in document:
            # Do not silently leave a company out of an apparently valid index.
            raise ValueError(document["error"])
        # split the document
        chunks.extend(document_chunks(document))

    # tokenized corpus (one word list per chunk); rank_bm25 builds idf and lengths from it at load time
    tokens = [tokenize(c["title"] + " " + c["section"] + " " + c["text"]) for c in chunks]

    payload = {"version": INDEX_VERSION,
               "document_count": len(listing["documents"]),
               "chunks": chunks,
               "tokens": tokens,
               }
    path = Path(tools.cache_dir) / INDEX_FILE
    # Setup is the only place this file is written.
    path.write_text(json.dumps(payload, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")   # separators drops spaces to keep file small

    # return a summary for analysis
    return {"documents": payload["document_count"], 
            "chunks": len(chunks),
            "index_bytes": path.stat().st_size
            }


class RuleSearch:
    def __init__(self, cache_dir):
        """
        load the index from the cache directory and build the BM25 model from it
        """
        payload = json.loads((Path(cache_dir) / INDEX_FILE).read_text(encoding="utf-8"))
        if payload["version"] != INDEX_VERSION:
            raise ValueError("Rule index version changed: rerun setup")
        self.chunks = payload["chunks"]
        self.companies = [normalize(c["company"]) for c in self.chunks]
        # BM25Okapi computes idf, chunk lengths and average length itself
        self.bm25 = BM25Okapi(payload["tokens"], k1=1.5, b=0.75) if self.chunks else None

    def search(self, query, company=None, top_k=5):
        """
        Rank rule passages against a keyword query using BM25
        Return a list of at most top_k dicts, best first (ties go to the earlier chunk).
        Each dict holds doc_id, company, title, language, section, start_char,
        end_char, start_line, text and score. 
        Passages with a score of 0 or below are omitted, and so are
        passages from the same document that overlap an already selected, better
        passage by more than 60% of the shorter one.
        """
        top_k = max(1, min(10, int(top_k)))
        words = list(dict.fromkeys(tokenize(query)))  # repeated query words count once
        if self.bm25 is None or not words:
            return []
        scores = np.asarray(self.bm25.get_scores(words), dtype=float)
        if company:
            wanted = normalize(company)
            scores = np.where([c == wanted for c in self.companies], scores, 0.0)
        # best first, ties to the lower index; chunks with no match (score <= 0) are dropped
        order = sorted(np.flatnonzero(scores > 0), key=lambda i: (-scores[i], i))
        selected = []
        for index in order:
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
                selected.append(dict(chunk, score=round(float(scores[index]), 4)))
            if len(selected) == top_k:
                break
        return selected
