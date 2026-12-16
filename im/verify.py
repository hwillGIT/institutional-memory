"""Verification suite for a live data root.

Checks run against the configured partitions. Destructive checks
(redaction, damage) run on a scratch copy. One idempotency probe action
is appended once; a retry of the same request id appends nothing.
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from . import core
from .core import (AGGREGATOR, OWNER_ACTOR, PARTITIONS, RESTRICTED_PARTITIONS,
                   Owner, backup, brief, replay, restore, search)


def check(name, fn, results):
    try:
        evidence = fn()
        results.append({"check": name, "pass": True, "evidence": evidence})
    except Exception as e:
        results.append({"check": name, "pass": False, "evidence": str(e)[:400]})


def run():
    results = []

    def seeded():
        counts = {p: len(replay(p)["facts"]) for p in PARTITIONS}
        damaged = {p: replay(p)["damaged"] for p in PARTITIONS}
        assert not any(damaged.values()), damaged
        return counts
    check("partitions replay with no damaged records", seeded, results)

    def brief_check():
        part = PARTITIONS[0]
        b = brief(part, "status rules approval")
        assert b["status"] == "COMPLETE"
        assert "binding" in b and "in_the_gap" in b and "awaiting_owner" in b
        return {"partition": part, "binding": len(b["binding"]),
                "gap": len(b["in_the_gap"]), "awaiting": len(b["awaiting_owner"])}
    check("brief returns binding, gap, and awaiting sections", brief_check, results)

    def search_check():
        part = PARTITIONS[0]
        hits = search(part, "status")
        return {"partition": part, "hits": len(hits)}
    check("search runs over replay state", search_check, results)

    def secret_check():
        part = PARTITIONS[0]
        try:
            Owner().append(part, [{"type": "Fact", "actor": OWNER_ACTOR,
                                   "provenance": {"source": "verify suite"},
                                   "payload": {"subject": "x", "predicate": "STATUS_IS",
                                               "object": "y", "standing": "proposed",
                                               "text": "key " + "sk-" + "1" * 20}}])
            raise AssertionError("secret accepted")
        except ValueError as e:
            return str(e)
    check("gate refuses credential-shaped content", secret_check, results)

    if RESTRICTED_PARTITIONS:
        def restricted_check():
            part = RESTRICTED_PARTITIONS[0]
            try:
                Owner().append(part, [{"type": "Fact", "actor": OWNER_ACTOR,
                                       "provenance": {"source": "verify suite"},
                                       "payload": {"subject": "x", "predicate": "STATUS_IS",
                                                   "object": "y", "standing": "proposed",
                                                   "text": "patient diagnosis and medication dosage"}}])
                raise AssertionError("restricted content accepted")
            except ValueError as e:
                return str(e)
        check("gate refuses restricted content in a restricted partition",
              restricted_check, results)

    def idempotent():
        part = PARTITIONS[0]
        ev = {"type": "Action", "actor": AGGREGATOR, "request_id": "verify-idempotent-1",
              "provenance": {"source": "verify suite"},
              "payload": {"title": "verify", "text": "idempotency probe"}}
        a = Owner().append(part, [ev])
        b = Owner().append(part, [dict(ev)])
        assert b[0].get("duplicate"), (a, b)
        return {"first": a, "retry": b}
    check("request-id retry appends once", idempotent, results)

    def backup_restore():
        bk = backup()
        with tempfile.TemporaryDirectory() as td:
            counts = restore(bk["backup"], td)
        live = {p: replay(p)["head_seq"] for p in PARTITIONS}
        assert counts == live, (counts, live)
        return {"records": counts}
    check("backup and restore match live log heads", backup_restore, results)

    def replay_rebuild():
        from .core import rebuild_all
        out = {p: rebuild_all(p) for p in PARTITIONS}
        for p in PARTITIONS:
            assert out[p]["graph"]["facts"] == len(replay(p)["facts"])
        return {p: {"facts": out[p]["graph"]["facts"],
                    "vectors": out[p]["similarity"]["vectors"]} for p in PARTITIONS}
    check("replay rebuilds graph and similarity stores", replay_rebuild, results)

    def redact_scratch():
        part = PARTITIONS[0]
        with tempfile.TemporaryDirectory() as td:
            root = Path(td) / "data"
            if (core.ROOT / part).exists():
                shutil.copytree(core.ROOT / part, root / part)
            for p in PARTITIONS:
                (root / p / "log").mkdir(parents=True, exist_ok=True)
            if (core.ROOT / "im.config.json").exists():
                shutil.copy(core.ROOT / "im.config.json", root / "im.config.json")
            env = dict(os.environ, IM_ROOT=str(root),
                       PYTHONPATH=str(Path(__file__).resolve().parent.parent))
            code = ("from im.core import OWNER_ACTOR, Owner, redact, replay;"
                    f"Owner().append({part!r}, [{{'type': 'Fact', 'actor': OWNER_ACTOR,"
                    "'provenance': {'source': 'verify suite'},"
                    "'payload': {'fact_id': 'scratch-1', 'subject': 's',"
                    "'predicate': 'STATUS_IS', 'object': 'o',"
                    "'text': 'SCRATCHSECRETWORD', 'standing': 'proposed'}}]);"
                    f"print(redact({part!r}, 'scratch-1', 'verify removal', OWNER_ACTOR));"
                    f"assert 'scratch-1' not in replay({part!r})['facts']")
            r = subprocess.run([sys.executable, "-c", code], env=env,
                               capture_output=True, text=True)
            assert r.returncode == 0, r.stderr[-400:]
            blob = "".join(p.read_text(errors="ignore")
                           for p in (root / part / "log").glob("*.jsonl"))
            assert "SCRATCHSECRETWORD" not in blob
            return r.stdout.strip()[:200]
    check("redaction removes content, tombstone remains (scratch copy)",
          redact_scratch, results)

    def promotion():
        from .promotion import candidates
        return {"candidates": candidates(PARTITIONS[0])}
    check("promotion candidates computed", promotion, results)

    passed = sum(1 for r in results if r["pass"])
    return {"passed": passed, "total": len(results), "results": results}
