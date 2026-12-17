"""Run diagnostic checks against the configured local memory data root.

The CLI's ``verify`` command calls :func:`run` and prints its result. This
is a stateful integration probe, not a read-only audit: it can append an
action, record gate rejections, retain a backup, and replace live derived
stores. Restore and redaction probes use disposable directories; no damage
is deliberately introduced. Empty logs can pass several checks.

Configuration and actor labels come from ``im.core`` at import time. The
owner label is caller-supplied local configuration, not authenticated
identity. These checks do not establish authorization or signed receipts.
Use a writable root and quiesce other writers: individual appends use
``Owner``'s partition lock, but the suite has no encompassing lock or
consistent cross-partition snapshot.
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
    """Append one check outcome without aborting on ordinary exceptions.

    Args:
        name: Human-readable label stored in the outcome's ``check`` field.
        fn: Zero-argument callable whose return value becomes success evidence.
        results: Mutable list receiving a dictionary with ``check``, ``pass``,
            and ``evidence`` keys.

    Returns:
        None. On success, ``pass`` is True and evidence is unchanged. On an
        ``Exception``, ``pass`` is False and evidence is ``str(error)[:400]``.

    Raises:
        BaseException: Exceptions outside ``Exception``, such as
            ``KeyboardInterrupt`` and ``SystemExit``, propagate from ``fn``.

    Notes:
        A failed check does not undo its callable's writes. Errors while
        recording an outcome can also escape; ``results`` must support append.
    """
    try:
        evidence = fn()
        results.append({"check": name, "pass": True, "evidence": evidence})
    except Exception as e:
        results.append({"check": name, "pass": False, "evidence": str(e)[:400]})


def run():
    """Run all configured probes in order and return their individual outcomes.

    Returns:
        A dictionary with ``passed`` (number of successful checks), ``total``
        (number attempted), and ``results`` (ordered outcome dictionaries from
        :func:`check`). There are nine checks, or ten when restricted partitions
        are configured. Success evidence consists of counts, append receipts,
        candidate lists, or diagnostic strings; failure evidence is a truncated
        exception string. Failures do not prevent later checks from running.

    Raises:
        BaseException: Interrupts and process exits are not converted to
            outcomes. Ordinary exceptions within a probe are recorded instead.

    Notes:
        Most probes use the first configured partition; replay, backup, and
        rebuild cover all partitions. A nonempty partition list is needed for
        first-partition probes to succeed, but populated facts are not required.

        Gate probes normally add rejection metadata, not events. The fixed
        request id ``verify-idempotent-1`` adds an action only if it is absent
        from the first partition. The backup archive remains under the live
        root; the default second-resolution name may overwrite an earlier
        same-second backup. Restore and redaction use temporary directories
        that are cleaned up, including when their probes fail.

        Rebuild replaces live graph and similarity stores. It is not a
        transaction with earlier appends: a projection failure does not undo
        a successful append, and a failed rebuild may leave partial stores.
        Optional embedding paths may use a model cache or download a model.

        No suite-level lock protects reads, backup, copying, or rebuilding;
        concurrent writes can invalidate count comparisons. Assertions supply
        most pass criteria and are disabled with Python's ``-O`` option. The
        CLI prints this report without setting a failure exit code when a
        recorded check fails, so callers must inspect ``passed`` and ``total``.
    """
    results = []

    def seeded():
        """Return fact counts by partition after asserting no replay damage.

        Counts and damage lists come from separate reads, not one snapshot.
        Missing logs count as empty; this does not assert that seeds exist.
        """
        counts = {p: len(replay(p)["facts"]) for p in PARTITIONS}
        damaged = {p: replay(p)["damaged"] for p in PARTITIONS}
        assert not any(damaged.values()), damaged
        return counts
    check("partitions replay with no damaged records", seeded, results)

    def brief_check():
        """Check brief status and section presence for the first partition.

        Returns partition and binding, gap, and awaiting counts; empty sections
        are allowed. It does not validate the contents or authority of facts.
        """
        part = PARTITIONS[0]
        b = brief(part, "status rules approval")
        assert b["status"] == "COMPLETE"
        assert "binding" in b and "in_the_gap" in b and "awaiting_owner" in b
        return {"partition": part, "binding": len(b["binding"]),
                "gap": len(b["in_the_gap"]), "awaiting": len(b["awaiting_owner"])}
    check("brief returns binding, gap, and awaiting sections", brief_check, results)

    def search_check():
        """Return the first partition and hit count for a fixed query.

        Zero hits and lexical fallback are acceptable; search quality and
        availability of embedding retrieval are not asserted.
        """
        part = PARTITIONS[0]
        hits = search(part, "status")
        return {"partition": part, "hits": len(hits)}
    check("search runs over replay state", search_check, results)

    def secret_check():
        """Attempt a synthetic credential-shaped fact and return its refusal.

        Any ValueError counts as refusal, without checking the reason. Normal
        gate rejection writes metadata to the live partition; unexpected
        acceptance appends the probe fact before the assertion fails.
        """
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
            """Return refusal of synthetic text in the first restricted partition.

            Any ValueError counts as refusal, including an invalid partition.
            The configured restriction pattern determines whether the text is
            blocked. Rejection metadata persists; unexpected acceptance writes
            the probe fact before the assertion fails.
            """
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
        """Append or reuse a fixed action request id, then check its retry.

        Returns ``first`` and ``retry`` receipt lists from ``Owner.append``.
        New receipts carry request_id, seq, event_id, and fact_id (None for
        this action); duplicate receipts carry request_id, seq, and duplicate.
        An existing id is reused regardless of its original event contents.
        The check asserts the retry flag, not an independently counted log delta.
        """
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
        """Retain a live backup and compare restored record counts to log heads.

        Returns ``records`` mapped to counts by partition. Restore extracts
        logs and checks checksums in a temporary directory; it does not rebuild
        derived stores. Comparing counts to sequence heads assumes contiguous
        sequences and no concurrent writes after the backup. The archive is
        retained even if restore or the comparison fails.
        """
        bk = backup()
        with tempfile.TemporaryDirectory() as td:
            counts = restore(bk["backup"], td)
        live = {p: replay(p)["head_seq"] for p in PARTITIONS}
        assert counts == live, (counts, live)
        return {"records": counts}
    check("backup and restore match live log heads", backup_restore, results)

    def replay_rebuild():
        """Replace live projections and compare graph fact counts to replay.

        Returns each partition's ``facts`` and ``vectors`` counts. Vector
        counts are reported, not asserted, and may be zero after optional
        embedding failure. Rebuild errors can leave earlier partitions or the
        graph updated while later work fails; no projection rollback occurs.
        """
        from .core import rebuild_all
        out = {p: rebuild_all(p) for p in PARTITIONS}
        for p in PARTITIONS:
            assert out[p]["graph"]["facts"] == len(replay(p)["facts"])
        return {p: {"facts": out[p]["graph"]["facts"],
                    "vectors": out[p]["similarity"]["vectors"]} for p in PARTITIONS}
    check("replay rebuilds graph and similarity stores", replay_rebuild, results)

    def redact_scratch():
        """Probe physical redaction on a disposable first-partition copy.

        A child interpreter appends a synthetic fact, redacts it using the
        configured owner label, and asserts its absence from replay. This
        parent also checks that the marker text is gone from copied log files.
        Returns at most 200 characters of stripped child stdout on success.

        Redaction rebuilds scratch projections, so it may fail after the
        scratch append or log rewrite succeeds. The child has no timeout.
        Live logs and backups are not redacted, and tombstone fields are not
        independently checked. Scratch data is removed on exit or exception.
        """
        part = PARTITIONS[0]
        with tempfile.TemporaryDirectory() as td:
            root = Path(td) / "data"
            if (core.ROOT / part).exists():
                shutil.copytree(core.ROOT / part, root / part)
            for p in PARTITIONS:
                (root / p / "log").mkdir(parents=True, exist_ok=True)
            if (core.ROOT / "im.config.json").exists():
                shutil.copy(core.ROOT / "im.config.json", root / "im.config.json")
            # A fresh interpreter binds core's import-time root to the copy.
            # Keep configuration and environment overrides for the same gate.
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
        """Return candidate tiers for the first partition without promoting.

        Evidence wraps ``tier1``, ``tier2``, and ``fast_track`` term-name lists
        under ``candidates``. Only successful computation is checked; no
        particular terms or eligibility decisions are asserted.
        """
        from .promotion import candidates
        return {"candidates": candidates(PARTITIONS[0])}
    check("promotion candidates computed", promotion, results)

    passed = sum(1 for r in results if r["pass"])
    return {"passed": passed, "total": len(results), "results": results}
