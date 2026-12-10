"""Shared documentation corpus (specs/05): render versioned Markdown from docs/corpus templates, compute the
digest list used by BOTH discovery paths, build the deterministic baseline BM25 index, and scan for gold leakage.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from onecity_core.hashing import sha256_json, sha256_text
from onecity_core.settings import REPO_ROOT
from onecity_worker.discovery.corpus import index_digest
from onecity_worker.discovery.text import INDEX_VERSION, chunk_document

TEMPLATE_DIR = REPO_ROOT / "docs" / "corpus"
# Corpus whitelist: only these templates may enter either retrieval index.
CORPUS_WHITELIST = (
    "01-dataset-registry.md",
    "02-column-dictionary.md",
    "03-join-map.md",
    "04-definitions.md",
    "05-coverage-and-limitations.md",
    "06-demo-conventions.md",
    "07-generic-examples.md",
    "08-source-urls.md",
)


@dataclass(frozen=True)
class CorpusDoc:
    doc_id: str
    filename: str
    title: str
    uri: str
    text: str
    sha256: str


def _title(text: str, fallback: str) -> str:
    for line in text.splitlines():
        if line.startswith("# "):
            return line[2:].strip()
    return fallback


def render_corpus(
    facts: dict[str, str], uri_prefix: str, template_dir: Path = TEMPLATE_DIR
) -> list[CorpusDoc]:
    docs = []
    for name in CORPUS_WHITELIST:
        text = (template_dir / name).read_text()
        for key, value in facts.items():
            text = text.replace("{{" + key + "}}", value)
        leftover = re.findall(r"\{\{(\w+)\}\}", text)
        if leftover:
            raise ValueError(f"unrendered placeholders in {name}: {leftover}")
        doc_id = "doc-" + name.removesuffix(".md")
        docs.append(
            CorpusDoc(
                doc_id, name, _title(text, name), f"{uri_prefix.rstrip('/')}/{name}", text, sha256_text(text)
            )
        )
    return docs


def corpus_digest(docs: list[CorpusDoc]) -> str:
    return sha256_json([{"doc_id": d.doc_id, "sha256": d.sha256} for d in docs])


def build_baseline_index(docs: list[CorpusDoc]) -> dict[str, Any]:
    chunks = []
    for d in docs:
        chunks += [c.__dict__ for c in chunk_document(d.doc_id, d.title, d.uri, d.text)]
    index = {
        "index_version": INDEX_VERSION,
        "corpus_digest": corpus_digest(docs),
        "documents": [{"doc_id": d.doc_id, "title": d.title, "uri": d.uri, "sha256": d.sha256} for d in docs],
        "chunks": chunks,
    }
    index["digest"] = index_digest(index)
    return index


def _norm(text: str) -> str:
    return re.sub(r"\s+", " ", text.lower()).strip()


def leakage_scan(docs: list[CorpusDoc], golden_path: Path) -> list[str]:
    """Return findings if any gold question text, reference SQL or assertion appears in the corpus."""
    cases = json.loads(golden_path.read_text())["cases"]
    corpus = _norm(" ".join(d.text for d in docs))
    findings = []
    for c in cases:
        q = _norm(re.sub(r"\{M[01]\}", "", c["question"]))
        q_core = q[: max(30, len(q) // 2)]
        if q_core and q_core in corpus:
            findings.append(f"{c['id']}: question text in corpus")
        if c.get("reference_sql") and _norm(c["reference_sql"])[:60] in corpus:
            findings.append(f"{c['id']}: reference_sql in corpus")
        for a in c.get("required_assertions", []):
            if _norm(a) in corpus:
                findings.append(f"{c['id']}: required assertion in corpus")
    return findings
