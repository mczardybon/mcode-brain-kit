"""Local semantic index for one vault. Install qdrant-client as described in START.md."""
import argparse
import hashlib
import json
import uuid
from pathlib import Path
from urllib.request import Request, urlopen

import yaml
from qdrant_client import QdrantClient, models

ROOT = Path(__file__).resolve().parents[1]
MODEL = "qwen3-embedding:0.6b"
OLLAMA = "http://127.0.0.1:11434"
NAMESPACE = uuid.uuid5(uuid.NAMESPACE_URL, ROOT.as_uri())


def ollama(path, body=None):
    data = None if body is None else json.dumps(body).encode()
    req = Request(OLLAMA + path, data=data, headers={"Content-Type": "application/json"})
    with urlopen(req, timeout=180) as response:
        return json.load(response)


def embed(text):
    return ollama("/api/embed", {"model": MODEL, "input": text, "truncate": False})["embeddings"][0]


def records():
    index = yaml.safe_load((ROOT / "index.yaml").read_text())
    for category in ("knowledge", "sources"):
        for item in index[category]:
            path = (ROOT / item["path"]).resolve()
            allowed = ROOT / ("knowledge" if category == "knowledge" else "sources/records")
            if allowed.resolve() not in path.parents or path.suffix != ".yaml":
                raise ValueError("Invalid indexed path")
            record = yaml.safe_load(path.read_text())
            if item["id"] != record["id"]:
                raise ValueError("Index and record disagree")
            if record.get("privacy") not in ("public", "private"):
                continue
            title = record["title"]
            claims = record.get("claims") or [{"text": record.get("summary") or title}]
            for claim in claims:
                content = title + "\n" + claim["text"]
                point_id = str(uuid.uuid5(NAMESPACE, record["id"] + "\n" + content))
                yield point_id, dict(record_id=record["id"], path=item["path"],
                                     text=content, privacy=record["privacy"])


def sync(client, collection):
    existing = {}
    offset = None
    while True:
        page, offset = client.scroll(collection, limit=128, offset=offset, with_payload=True)
        existing.update({str(p.id): p.payload for p in page})
        if offset is None:
            break
    desired = dict(records())
    for key, payload in desired.items():
        if key not in existing:
            point = models.PointStruct(id=key, vector=embed(payload["text"]), payload=payload)
            client.upsert(collection, [point], wait=True)
        elif existing[key] != payload:
            client.overwrite_payload(collection, payload=payload, points=[key], wait=True)
    removed = existing.keys() - desired.keys()
    if removed:
        client.delete(collection, models.PointIdsList(points=list(removed)), wait=True)
    print(f"{len(desired)} searchable chunks; {len(removed)} obsolete chunks removed")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("command", choices=["sync", "search"])
    parser.add_argument("query", nargs="?")
    args = parser.parse_args()
    if args.command == "search" and not args.query:
        parser.error("search requires a question")
    if (ROOT / ".write-lock").exists():
        raise SystemExit("Vault is being written; retry after commit.")
    digest = next((m["digest"] for m in ollama("/api/tags")["models"] if m["name"] == MODEL), None)
    if not digest:
        raise SystemExit("First run: ollama pull " + MODEL)
    revision = hashlib.sha256(digest.encode()).hexdigest()[:12]
    collection = f"brain_{NAMESPACE.hex}_{revision}"
    client = QdrantClient(url="http://127.0.0.1:6333")
    if not client.collection_exists(collection):
        if args.command == "search":
            raise SystemExit("Run sync for this vault and model revision first.")
        params = models.VectorParams(size=len(embed("Dimension")), distance=models.Distance.COSINE)
        client.create_collection(collection, vectors_config=params)
    if args.command == "sync":
        sync(client, collection)
    else:
        vector = embed("Instruct: Retrieve passages that answer the question.\nQuery: " + args.query)
        for hit in client.query_points(collection, query=vector, limit=5, with_payload=True).points:
            print(f"{hit.score:.3f} {hit.payload['record_id']} {hit.payload['path']}")


if __name__ == "__main__":
    main()
