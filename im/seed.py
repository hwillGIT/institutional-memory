"""Load seed facts from a JSON Lines file.

One fact per line. Required keys: partition, subject, predicate, object,
text, source. Optional keys: actor, standing, stated_at, global, tags,
terms, request_id. Facts enter as proposed unless standing says binding
and the actor is the owner. The gate runs on every fact.
"""
import hashlib
import json
from pathlib import Path

from .core import AGGREGATOR, OWNER_ACTOR, PARTITIONS, Owner, gate


def load_seed(path):
    owner = Owner()
    counts = {}
    refused = []
    for lineno, line in enumerate(Path(path).read_text().splitlines(), 1):
        if not line.strip():
            continue
        item = json.loads(line)
        part = item["partition"]
        if part not in PARTITIONS:
            refused.append({"line": lineno, "reason": f"unknown partition {part}"})
            continue
        actor = item.get("actor", OWNER_ACTOR)
        standing = item.get("standing", "proposed")
        if standing == "binding" and actor != OWNER_ACTOR:
            standing = "proposed"
        h = hashlib.sha256(line.encode()).hexdigest()
        ev = {"type": "Fact", "actor": actor,
              "request_id": item.get("request_id", f"seed-{h[:24]}"),
              "provenance": {"source": item["source"], "stated_at": item.get("stated_at")},
              "tags": item.get("tags", []),
              "payload": {"subject": item["subject"], "predicate": item["predicate"],
                          "object": item["object"], "text": item["text"],
                          "standing": standing, "extraction": "EXTRACTED",
                          "stated_at": item.get("stated_at"),
                          "global": bool(item.get("global", False)),
                          "terms": item.get("terms") or [item["subject"]]}}
        reason = gate(part, ev)
        if reason:
            refused.append({"line": lineno, "reason": reason})
            continue
        out = owner.append(part, [ev], writer=AGGREGATOR)
        if not out[0].get("duplicate"):
            counts[part] = counts.get(part, 0) + 1
    return {"ingested": counts, "refused": refused}
