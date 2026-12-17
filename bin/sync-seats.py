#!/usr/bin/env python3
"""Ingest remote seat outboxes, then copy aggregate logs to seat stores.

Run with ``python3 bin/sync-seats.py``. Configuration comes from
``sync.config.json`` in the checkout or the path in ``IM_SYNC_CONFIG``;
``sync.config.example.json`` describes command templates and seat locations.
The imported core resolves ``IM_ROOT`` and partition configuration at import
time. Importing this script also prepends the checkout to ``sys.path``.

Notes:
    Each accepted outbox line becomes a proposed, non-global Fact, regardless
    of the line's claimed standing. The local Owner serializes appends with a
    per-partition file lock and fsyncs new records before returning. Actor and
    machine labels are caller-supplied local data, not authenticated identities;
    Owner is a local appender, not a server authorization check.

    Aggregation appends history, but remote tar extraction overwrites matching
    files. It is not a remote-log merge or a transaction across machines.
    Refused-line storage and outbox deletion depend on remote cleanup commands;
    refusal counts do not guarantee either operation succeeded.
    Appends survive later cleanup or distribution failures. This script neither
    rebuilds nor distributes graph, similarity, or rendered projections.

    Command templates, paths, and remote shells must be trusted. Paths are
    interpolated without shell quoting. Remote outbox writers and overlapping
    sync runs must be coordinated externally: only local appends are locked,
    not outbox reads/deletions or the archive snapshot.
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
    """Decode the configured JSON file without validating its schema.

    Returns:
        The decoded JSON value, normally a dict with a ``machines`` list.
        Consumers require machine ``name``, ``remote_home``, ``ssh_command``,
        and, for redistribution, ``put_command`` keys. Optional ``seats``
        maps seat labels to home-relative directories; omitted values use
        DEFAULT_SEATS. Top-level ``docs`` and ``docs_dir`` control the archive.

    Raises:
        SystemExit: The selected path does not exist.
        OSError: The file cannot be read.
        json.JSONDecodeError: The file is not valid JSON.

    Notes:
        ``IM_SYNC_CONFIG`` overrides the checkout's ``sync.config.json``.
        Relative paths resolve against the process working directory.
        Invalid keys or types fail later, rather than being checked here.
    """
    path = Path(os.environ.get("IM_SYNC_CONFIG", REPO / "sync.config.json"))
    if not path.exists():
        raise SystemExit(f"sync config not found: {path} (see sync.config.example.json)")
    return json.loads(path.read_text())


def run(cmd, timeout=300):
    """Run a local argument vector and capture decoded output.

    Args:
        cmd: Executable and arguments accepted by subprocess.run; no local
            shell is requested.
        timeout: Maximum subprocess wait in seconds; None disables the limit.

    Returns:
        subprocess.CompletedProcess with returncode, stdout, and stderr.
        Nonzero exit codes are returned, not raised.

    Raises:
        OSError: The subprocess cannot be started.
        subprocess.TimeoutExpired: The subprocess exceeds timeout.
    """
    return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)


def ssh(machine, command, timeout=120):
    """Append one remote command to a machine's configured SSH arguments.

    Args:
        machine: Config dict containing ``ssh_command`` as an argument list.
        command: Remote shell command, passed as one additional argument.
        timeout: Wait limit in seconds, forwarded to run.

    Returns:
        subprocess.CompletedProcess containing the remote command's output
        and exit code, as reported by the configured executable.

    Raises:
        KeyError: ``ssh_command`` is missing.
        OSError: The configured executable cannot be started.
        subprocess.TimeoutExpired: The subprocess exceeds timeout.

    Notes:
        The template decides transport and authentication. This helper neither
        quotes the remote command nor verifies the identity of its peer.
    """
    return run(machine["ssh_command"] + [command], timeout=timeout)


def pull_outboxes(config, owner, errors):
    """Append seat facts locally and clear each remotely read outbox.

    Args:
        config: Config dict with ``machines`` entries containing ``name``,
            ``remote_home``, ``ssh_command``, and optional ``seats`` mapping.
        owner: Appender exposing Owner.append's contract: a one-event call
            returns a list whose first dict may have ``duplicate`` set.
        errors: Mutable list receiving transport/marker failures as dicts
            with ``machine``, ``seat``, ``stage``, and ``error`` keys. Stages
            are ``pull`` or ``clear-outbox``; error text is capped at 300 chars.

    Returns:
        Tuple ``(ingested, refused, duplicates, per_machine)``. The first three
        values are total line counts. ``per_machine`` maps machine names to
        dicts with integer ``ingested``, ``refused``, and ``duplicates`` counts.
        Names should be unique: repeated names overwrite per-machine counts.

    Raises:
        OSError: A subprocess cannot start or local persistence fails.
        subprocess.TimeoutExpired: A remote subprocess exceeds its timeout.
        RuntimeError: Owner refuses to append to a damaged local log.
        ValueError: Owner's append-time gate refuses a fact that passed the
            preliminary gate. Other invalid configuration or item types can
            also propagate exceptions; this is not full schema validation.

    Notes:
        Each nonblank line must decode to an object with ``partition`` and
        ``text``. JSON/key-access errors, unknown partitions, and preliminary
        gate refusals are counted and queued as raw lines for the remote
        refused file. Optional actor/source/subject/predicate/object/stated_at
        fields supply metadata or defaults; incoming standing, request IDs,
        and global flags are ignored. Generated provenance names the machine
        and seat even when the line omits its own source.
        Blank lines are ignored, and the pull marker text is removed globally
        from stdout, including any occurrence inside an outbox record.

        Appends commit individually, not as a sync-wide batch. Request IDs
        derive from machine, seat, partition, and text, so metadata-only
        changes do not create distinct requests. Counts precede cleanup and
        do not prove that remote deletion or refused-line storage succeeded.
        Recorded transport failures continue to other seats; raised exceptions
        abort the call with any earlier appends still committed.

        The read and whole-file deletion are not locked or atomic. A concurrent
        writer can lose lines added after the read. Failed cleanup can cause
        retries; Owner deduplicates accepted requests, but refused-file appends
        can repeat. No projections are rebuilt here.
    """
    ingested = refused = duplicates = 0
    per_machine = {}
    for machine in config["machines"]:
        name = machine["name"]
        home = machine["remote_home"]
        per_machine[name] = {"ingested": 0, "refused": 0, "duplicates": 0}
        for seat, dot in machine.get("seats", DEFAULT_SEATS).items():
            store = f"{home}/{dot}/institutional-memory"
            # The marker checks command completion, not cat success: missing or
            # unreadable outboxes can look empty because cat errors are hidden.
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
                # Stable IDs make cleanup retries idempotent for accepted facts;
                # source and other metadata deliberately do not enter the hash.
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
                # Owner rechecks the gate under its partition lock. A refusal
                # there raises; it is not converted to a remote refused line.
                out = owner.append(part, [ev], writer=f"seat-{name}-{seat}")
                if out[0].get("duplicate"):
                    duplicates += 1
                    per_machine[name]["duplicates"] += 1
                else:
                    ingested += 1
                    per_machine[name]["ingested"] += 1
            if kept:
                # Encode raw refusals so their contents are not shell syntax.
                # Delete only after the refused-file append reports success.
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
    """Archive local docs and logs, then extract them into remote targets.

    Args:
        config: Dict with ``machines`` entries defining ``name``, ``remote_home``,
            ``put_command``, ``ssh_command``, optional ``seats``, and optional
            ``backup_dir``. Each put-command argument substitutes ``{src}``
            with the temporary archive and ``{dst}`` with its remote path.
            ``docs_dir`` defaults to REPO; ``docs`` defaults to DEFAULT_DOCS.
        errors: Mutable list receiving failure dicts with ``machine``, ``stage``,
            and ``error`` keys. Stages are ``put-tar``, ``extract``, or
            ``verify-stores``; error text is capped at 300 characters.

    Returns:
        List of machine names, in configuration order, whose copy/extract
        commands passed the checks and whose target checks passed when docs
        were included. This is not proof of matching log contents.

    Raises:
        OSError: Archive creation/cleanup or subprocess startup fails.
        subprocess.TimeoutExpired: A copy or remote command exceeds its limit.
        tarfile.TarError: Archive creation fails. Configuration/type errors
            also propagate rather than being collected in errors.

    Notes:
        Missing docs and partition log directories are skipped. Only existing
        docs and ROOT partition ``log`` directories are archived, not derived
        projections or configuration. No partition locks protect this snapshot;
        coordinate appends externally for a consistent archive.

        Extraction overwrites matching files in every seat store and the
        optional backup directory; unrelated remote files remain. Targets are
        chained with shell ``&&``, so failure can leave earlier targets updated.
        Failures recorded in errors skip that machine and continue, without
        rolling back local ingestion or remote changes.

        If any docs were included, verification only counts ``OK:`` markers
        from checks for TAXONOMY.md, regardless of the configured doc names.
        With no docs it imposes no verification check. It checks neither log
        checksums nor freshness. The remote archive remains; the local temporary
        archive is deleted only on normal completion, not on raised exceptions.
    """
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
        # This is a presence probe, not archive validation. A stale taxonomy
        # can satisfy it, and a custom docs list still probes this fixed name.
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
    """Run ingestion followed by redistribution and print one JSON report.

    Returns:
        1 if the accumulated errors list is nonempty, otherwise 0. Refused
        facts alone do not produce a nonzero status.

    Raises:
        SystemExit: The sync configuration file is missing.
        Exception: Unhandled configuration, subprocess, archive, or Owner
            failures propagate from the helpers; no final report is printed.

    Notes:
        Stdout receives ``ingested_from_seats``, ``refused``, ``duplicates``,
        ``per_machine``, ``redistributed_to``, and ``errors`` keys. Counts and
        machine names have the structures described by the two stage helpers.
        Collected ingestion transport errors do not prevent redistribution.
        Raised failures stop subsequent work but leave earlier appends and
        remote changes in place. No graph/similarity/rendered projection step
        runs here; those stores require a separate rebuild or export.
    """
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
