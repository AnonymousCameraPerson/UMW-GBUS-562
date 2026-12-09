"""RAG over the scenario's source documents (order of battle, unit definitions, DIS notes).

Usage (from the top of the repository):
    .venv/bin/python capstone/rag.py "edge of the region"     # show the closest chunks
    .venv/bin/python capstone/rag.py --rebuild                # re-index capstone/sim-docs/

Documents are read from capstone/sim-docs/ (or --docs FOLDER) and split into chunks
that each make sense on their own:
  order-of-battle.json   one chunk per top-level section (region; entities with aliases
                         and entity_rules; groups; target; entity_id_assignment)
  unit-definitions.json  one chunk per reserved entity ID
  *.md                   one chunk per "## " section
Any other .json file gets one chunk per top-level key. Every chunk starts with its
file name and section so the agent can cite it.

The chunks are stored in a local Chroma database (capstone/chroma_db/, gitignored) with
Chroma's built-in embedding model. The database rebuilds itself when the documents
change. Progress messages go to stderr so stdout stays clean for the MCP server.
"""

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path

import chromadb
from chromadb.config import Settings

HERE = Path(__file__).resolve().parent
DOCS_DIR = HERE / "sim-docs"
DB_DIR = HERE / "chroma_db"
COLLECTION = "sim_docs"
TOP_K = 4

# order-of-battle.json: keys that belong in the same chunk as the first key listed.
OOB_GROUPS = [
    ("region",),
    ("entities", "aliases", "entity_rules"),
    ("groups",),
    ("target",),
    ("entity_id_assignment",),
]


def log(msg):
    print(msg, file=sys.stderr)


# ---------------------------------------------------------------------------
# Chunking
# ---------------------------------------------------------------------------

def _chunk(path, section, body):
    return {"source": path.name, "section": section,
            "text": f"[{path.name} :: {section}]\n{body}"}


def chunk_order_of_battle(path, data):
    header = {k: data[k] for k in ("scenario", "document_id", "version", "note",
                                   "controlling_force") if k in data}
    chunks, used = [], set(header)
    for keys in OOB_GROUPS:
        part = {k: data[k] for k in keys if k in data}
        if part:
            body = json.dumps({**{"scenario": data.get("scenario")}, **part}, indent=2)
            chunks.append(_chunk(path, " + ".join(part), body))
            used.update(part)
    # Header (scenario, note, controlling force) as its own small chunk.
    chunks.append(_chunk(path, "overview", json.dumps(header, indent=2)))
    for key in data:                       # any new top-level key still gets indexed
        if key not in used:
            chunks.append(_chunk(path, key, json.dumps({key: data[key]}, indent=2)))
    return chunks


def chunk_unit_definitions(path, data):
    note = data.get("note", "")
    chunks = []
    for entity_id, unit in data.get("units", {}).items():
        body = json.dumps({"entity_id": entity_id, **unit}, indent=2)
        chunks.append(_chunk(path, f"entity {entity_id} ({unit.get('entity', '?')})",
                             body + (f"\nNote: {note}" if note else "")))
    return chunks


def chunk_json(path):
    data = json.loads(path.read_text(encoding="utf-8"))
    if "units" in data:
        return chunk_unit_definitions(path, data)
    if "entities" in data and "region" in data:
        return chunk_order_of_battle(path, data)
    return [_chunk(path, k, json.dumps({k: v}, indent=2)) for k, v in data.items()]


def chunk_markdown(path):
    text = path.read_text(encoding="utf-8")
    title_match = re.search(r"^# (.+)$", text, re.M)
    title = title_match.group(1).strip() if title_match else path.stem
    parts = re.split(r"^## ", text, flags=re.M)
    chunks = []
    intro = parts[0].strip()
    if intro:
        chunks.append(_chunk(path, title, intro))
    for part in parts[1:]:
        heading, _, body = part.partition("\n")
        chunks.append(_chunk(path, heading.strip(), f"{title}\n## {heading.strip()}\n{body.strip()}"))
    return chunks


def document_files(docs_dir):
    return sorted(p for p in docs_dir.iterdir()
                  if p.is_file() and p.suffix.lower() in (".json", ".md"))


def make_chunks(path):
    return chunk_json(path) if path.suffix.lower() == ".json" else chunk_markdown(path)


# ---------------------------------------------------------------------------
# Index
# ---------------------------------------------------------------------------

def fingerprint(files):
    h = hashlib.sha256()
    for f in files:
        h.update(f.name.encode() + b"\0" + f.read_bytes() + b"\0")
    return h.hexdigest()


class DocIndex:
    def __init__(self, docs_dir=DOCS_DIR, rebuild=False):
        self.docs_dir = Path(docs_dir).resolve()
        digest = hashlib.sha256(str(self.docs_dir).encode()).hexdigest()[:8]
        client = chromadb.PersistentClient(path=str(DB_DIR / f"{self.docs_dir.name}-{digest}"),
                                           settings=Settings(anonymized_telemetry=False))
        files = document_files(self.docs_dir)
        if not files:
            sys.exit(f"No .json or .md documents found in {self.docs_dir}")
        fp = fingerprint(files)
        if not rebuild:
            try:
                col = client.get_collection(COLLECTION)
                if (col.metadata or {}).get("fingerprint") == fp:
                    self.collection = col
                    return
                log(f"Documents in {self.docs_dir.name}/ changed. Rebuilding the index...")
            except Exception:
                log(f"No index for {self.docs_dir.name}/ yet. Building it...")
        self.collection = self._build(client, files, fp)

    @staticmethod
    def _build(client, files, fp):
        try:
            client.delete_collection(COLLECTION)
        except Exception:
            pass
        col = client.create_collection(COLLECTION,
                                       metadata={"hnsw:space": "cosine", "fingerprint": fp})
        for path in files:
            chunks = make_chunks(path)
            col.add(ids=[f"{c['source']}#{i}" for i, c in enumerate(chunks)],
                    documents=[c["text"] for c in chunks],
                    metadatas=[{"source": c["source"], "section": c["section"]} for c in chunks])
            log(f"  {path.name}: {len(chunks)} chunks")
        return col

    def search(self, query, k=TOP_K):
        """Return the k closest chunks: source file, section, similarity and full text."""
        k = max(1, min(int(k), self.collection.count()))
        res = self.collection.query(query_texts=[query], n_results=k)
        return [{"source": m["source"], "section": m["section"],
                 "similarity": round(1 - d, 3), "text": t}
                for t, m, d in zip(res["documents"][0], res["metadatas"][0], res["distances"][0])]


def main():
    parser = argparse.ArgumentParser(description="Search the scenario documents.")
    parser.add_argument("query", nargs="?", help="what to look for")
    parser.add_argument("--docs", type=Path, default=DOCS_DIR, help="documents folder")
    parser.add_argument("--rebuild", action="store_true", help="rebuild the index")
    parser.add_argument("-k", type=int, default=TOP_K, help="number of chunks to show")
    args = parser.parse_args()
    index = DocIndex(args.docs, rebuild=args.rebuild)
    if args.query:
        for hit in index.search(args.query, args.k):
            print(f"--- {hit['source']} :: {hit['section']} (similarity {hit['similarity']})")
            print(hit["text"], "\n")


if __name__ == "__main__":
    main()
