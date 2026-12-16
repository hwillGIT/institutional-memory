#!/usr/bin/env python3
"""Sync seat stores with the aggregation.

Each agent seat owns its own store. This script pulls every seat outbox
into the aggregation, then redistributes the aggregated logs to every
seat store. Aggregation is union with provenance. Nothing is overwritten.
Standing never rises in sync: seat facts enter as proposed. The gates
run on every ingest. A refused or malformed outbox line moves to
outbox-refused.jsonl in that seat store. It is counted, never forced in,
and never silently dropped.

Config: sync.config.json next to this checkout, or $IM_SYNC_CONFIG.
See sync.config.example.json. Host names and paths live in that file,
never in this script. The data root is $IM_ROOT, as for the CLI.
"""
import base64
import hashlib
import json
import os
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))
from im.core import PARTITIONS, ROOT, Owner, gate  # noqa: E402

DEFAULT_SEATS = {"claude": ".claude", "codex": ".codex", "agy": ".gemini"}
DEFAULT_DOCS = ["TAXONOMY.md", "README.md", "SYNC.md"]


def load_config():
    path = Path(os.environ.get("IM_SYNC_CONFIG", REPO / "sync.config.json"))
    if not path.exists():
        raise SystemExit(f"sync config not found: {path} (see sync.config.example.json)")
    return json.loads(path.read_text())


def run(cmd, timeout=300):
    return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)


def ssh(machine, command, timeout=120):
    return run(machine["ssh_command"] + [command], timeout=timeout)


def pull_outboxes(config, owner, errors):
    ingested = refused = duplicates = 0
    per_machine = {}
    for machine in config["machines"]:
        name = machine["name"]
        home = machine["remote_home"]
        per_machine[name] = {"ingested": 0, "refused": 0, "duplicates": 0}
        for seat, dot in machine.get("seats", DEFAULT_SEATS).items():
            store = f"{home}/{dot}/institutional-memory"
            r = ssh(machine, f"cat {store}/outbox.jsonl 2>/dev/null; echo IM_PULL_OK", timeout=60)
            if r.returncode != 0 or "IM_PULL_OK" not in r.stdout:
                errors.append({"machine": name, "seat": seat, "stage": "pull",
                               "error": (r.stderr or r.stdout)[-300:]})
                continue
            kept = []
            for line in r.stdout.replace("IM_PULL_OK", "").splitlines():
                if not line.strip():
                    continue
                try:
                    item = json.loads(line)
                    part, text = item["partition"], item["text"]
                except Exception:
                    refused += 1
                    per_machine[name]["refused"] += 1
                    kept.append(line)
                    continue
                h = hashlib.sha256(f"{name}|{seat}|{part}|{text}".encode()).hexdigest()
                ev = {"type": "Fact", "actor": item.get("actor", "aggregator"),
                      "request_id": f"seat-{name}-{seat}-{h[:20]}",
                      "provenance": {"source": f"seat:{seat} on {name} store outbox; "
                                               f"{item.get('source', 'seat record')}",
                                     "stated_at": item.get("stated_at")},
                      "tags": [item.get("subject", "seat-record")],
                      "payload": {"subject": item.get("subject", "seat-record"),
                                  "predicate": item.get("predicate", "RELATED_TO"),
                                  "object": item.get("object", "recorded-history"),
                                  "text": text,
                                  # Standing never rises in sync.
                                  "standing": "proposed",
                                  "extraction": "EXTRACTED",
                                  "stated_at": item.get("stated_at"), "global": False,
                                  "terms": [item.get("subject", "seat-record")]}}
                if part not in PARTITIONS or gate(part, ev):
                    refused += 1
                    per_machine[name]["refused"] += 1
                    kept.append(line)
                    continue
                out = owner.append(part, [ev], writer=f"seat-{name}-{seat}")
                if out[0].get("duplicate"):
                    duplicates += 1
                    per_machine[name]["duplicates"] += 1
                else:
                    ingested += 1
                    per_machine[name]["ingested"] += 1
            if kept:
                b64 = base64.b64encode(("\n".join(kept) + "\n").encode()).decode()
                cmd = (f"mkdir -p {store} && printf %s {b64} | base64 -d "
                       f">> {store}/outbox-refused.jsonl && rm -f {store}/outbox.jsonl")
            else:
                cmd = f"rm -f {store}/outbox.jsonl"
            r = ssh(machine, cmd + " && echo IM_CLEAR_OK", timeout=60)
            if r.returncode != 0 or "IM_CLEAR_OK" not in r.stdout:
                errors.append({"machine": name, "seat": seat, "stage": "clear-outbox",
                               "error": (r.stderr or r.stdout)[-300:]})
    return ingested, refused, duplicates, per_machine


def redistribute(config, errors):
    docs_dir = Path(config.get("docs_dir", REPO))
    docs = [d for d in config.get("docs", DEFAULT_DOCS) if (docs_dir / d).exists()]
    with tempfile.NamedTemporaryFile(suffix=".tar.gz", delete=False) as fh:
        tar_path = Path(fh.name)
    with tarfile.open(tar_path, "w:gz") as t:
        for name in docs:
            t.add(docs_dir / name, arcname=name)
        for p in PARTITIONS:
            log = ROOT / p / "log"
            if log.exists():
                t.add(log, arcname=f"{p}/log")
    done = []
    for machine in config["machines"]:
        name, home = machine["name"], machine["remote_home"]
        remote_tar = f"{home}/im-seat-store.tar.gz"
        put = [part.replace("{src}", str(tar_path)).replace("{dst}", remote_tar)
               for part in machine["put_command"]]
        r = run(put)
        if r.returncode != 0:
            errors.append({"machine": name, "stage": "put-tar",
                           "error": (r.stderr or r.stdout)[-300:]})
            continue
        targets = [f"{home}/{d}/institutional-memory"
                   for d in machine.get("seats", DEFAULT_SEATS).values()]
        if machine.get("backup_dir"):
            targets.append(machine["backup_dir"])
        cmd = " && ".join(f"mkdir -p {tgt} && tar xzf {remote_tar} -C {tgt}"
                          for tgt in targets)
        r = ssh(machine, cmd + " && echo IM_EXTRACT_OK")
        if r.returncode != 0 or "IM_EXTRACT_OK" not in r.stdout:
            errors.append({"machine": name, "stage": "extract",
                           "error": (r.stderr or r.stdout)[-300:]})
            continue
        check = "; ".join(f"ls {tgt}/TAXONOMY.md >/dev/null && echo OK:{tgt}"
                          for tgt in targets)
        r = ssh(machine, check, timeout=60)
        if docs and r.stdout.count("OK:") != len(targets):
            errors.append({"machine": name, "stage": "verify-stores",
                           "error": (r.stdout + r.stderr)[-300:]})
            continue
        done.append(name)
    tar_path.unlink(missing_ok=True)
    return done


def main():
    config = load_config()
    errors = []
    ingested, refused, duplicates, per_machine = pull_outboxes(config, Owner(), errors)
    redistributed = redistribute(config, errors)
    print(json.dumps({"ingested_from_seats": ingested, "refused": refused,
                      "duplicates": duplicates, "per_machine": per_machine,
                      "redistributed_to": redistributed, "errors": errors}))
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
