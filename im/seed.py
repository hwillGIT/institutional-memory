"""Import local JSON Lines seed facts through the core gate and appender.

Each accepted line becomes one ``Fact`` event in its configured partition.
The importer uses the owner and aggregator names loaded by ``im.core``;
these are local identity labels, not authenticated principals. Importing
is incremental, not a transaction over the file, and does not rebuild
graph or similarity projections. See ``load_seed`` for the input contract
and the distinction between collected refusals and aborting exceptions.
"""
import hashlib
import json
from pathlib import Path

from .core import AGGREGATOR, OWNER_ACTOR, PARTITIONS, Owner, gate


def load_seed(path):
    """Append seed facts in file order and summarize new records and refusals.

    Args:
        path: String or path-like name of a readable JSON Lines file. Each
            nonblank line must be a JSON object with ``partition``, ``subject``,
            ``predicate``, ``object``, ``text``, and ``source`` keys. Unknown
            partitions are refused before the other required keys are read.
            Optional keys are ``actor``, ``standing``, ``stated_at``, ``global``,
            ``tags``, ``terms``, and ``request_id``; other keys are ignored.
            The file is read in full using ``Path.read_text``'s default encoding.

    Returns:
        dict: ``{"ingested": counts, "refused": refusals}``, where ``counts``
        maps partition names to the number of newly appended facts, omitting
        partitions with no new facts. ``refusals`` is an ordered list of
        ``{"line": int, "reason": str}`` entries for unknown partitions or
        pre-append gate failures. Line numbers are one-based and include blank
        lines. Duplicates are neither counted nor reported as refusals. An
        empty or blank-only file returns two empty containers.

    Raises:
        OSError: The input cannot be read, or layout, lock, or log I/O fails.
        UnicodeError: The input cannot be decoded with the default encoding.
        json.JSONDecodeError: A nonblank line is not valid JSON.
        KeyError: A required key is missing from a known-partition item.
        TypeError: A decoded item or field has an incompatible type; input
            fields are not comprehensively schema-validated.
        ValueError: The appender's gate refuses the enriched event or a
            partition is rejected by the core. This aborts, rather than adding
            an entry to the returned refusal list.
        RuntimeError: The appender finds damaged existing log records.

    Notes:
        Absent ``actor`` and ``standing`` default to the configured owner and
        ``"proposed"``. Only literal ``"binding"`` standing from a non-owner
        actor is downgraded; other supplied standing values are passed through
        without validation. Matching the owner label is not authentication or
        proof of approval, so the caller must control the seed file.

        Events use the configured aggregator as writer and ``"EXTRACTED"``
        extraction. ``stated_at`` is copied into provenance and payload without
        date parsing. Absent ``tags`` becomes an empty list; absent or falsey
        ``terms`` becomes a list containing the subject. ``global`` is coerced
        with ``bool`` and does not move a fact to the global partition.

        An absent ``request_id`` becomes ``seed-`` plus the first 24 hex digits
        of SHA-256 over the decoded line encoded as UTF-8, without its line
        ending. Whitespace and key order therefore affect identity. A supplied
        ID is passed through; the appender replaces falsey IDs with random
        ones. Deduplication is by request ID within a partition, not by fact
        content, so reusing an ID can suppress different content.

        Blank lines and pre-append refusals do not append events. Accepted
        facts are appended separately under the core's per-partition OS lock,
        with log flush and fsync before acknowledgment. There is no lock over
        the whole import or its initial gate checks; the appender gates new
        records again under its lock. It may also add metadata to the newly
        constructed event payload and create the configured storage layout.
        Initial refusals are only returned, not written to the rejects log;
        appender gate failures can write that log before raising.

        Any uncaught failure stops processing without returning a partial
        summary or rolling back earlier appends. A write or fsync error may
        leave log data despite the exception. The seed file is not modified.
        No projections are rebuilt here; a later projection failure cannot
        undo successful seed appends.
    """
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
        # The label check limits standing; it cannot authenticate the source.
        if standing == "binding" and actor != OWNER_ACTOR:
            standing = "proposed"
        # Hash the supplied line so exact repeats share a request identity.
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
        # Each line commits independently; a later failure cannot roll it back.
        out = owner.append(part, [ev], writer=AGGREGATOR)
        if not out[0].get("duplicate"):
            counts[part] = counts.get(part, 0) + 1
    return {"ingested": counts, "refused": refused}
