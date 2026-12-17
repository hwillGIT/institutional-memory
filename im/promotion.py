"""Select vocabulary promotions from replay and render local review digests.

Tier 1 requires three distinct fact-recording dates and an earliest session
at least 14 days old. Tier 2 requires active status and a first registry date
at least 182 days old; this is not a measure of time spent active. A caller's
adversarial-pass flag permits Tier 2 moves. Gap terms are suggestions only.

Notes:
    Review appends use the local ``Owner`` appender, not authenticated owner
    approval. Each move is locked and fsynced separately; candidate reads and
    digest writes are not protected by a review-wide lock. The log remains
    authoritative if later moves or review-file writes fail. This module does
    not rebuild graph or similarity projections or enforce rollback windows.
"""
import uuid
from datetime import date
from .core import Owner, replay, gap_list, pdir, now_iso

def _days(a,b):
    """Return the signed calendar-day difference from ISO date ``a`` to ``b``.

    Raises:
        ValueError: Either date is rejected by ``date.fromisoformat``.
        TypeError: Either argument is not a string.
    """
    return (date.fromisoformat(b)-date.fromisoformat(a)).days

def candidates(partition, today=None):
    """Return promotion-eligible term names without appending or changing state.

    Args:
        partition: Configured partition name whose log is replayed in isolation.
        today: ISO date string used for age comparisons. A falsey value uses
            the current local date. It does not set the gap's effective date.

    Returns:
        A dict of lists of term-name strings. ``tier1`` contains provisional
        terms with at least three distinct fact-recording dates whose earliest
        session is at least 14 days before ``today``. ``tier2`` contains active
        terms whose first registry date is at least 182 days before ``today``.
        Both lists retain registry insertion order. ``fast_track`` is sorted
        and contains registered noncanonical terms used by currently in-force,
        binding prohibitions or approval rules. It can overlap either tier and
        does not relax either tier's requirements. Empty logs yield empty lists.

    Raises:
        ValueError: The partition is unknown, or an evaluated age comparison
            contains an invalid ISO date.
        OSError: Reading the partition log fails.

    Notes:
        Replay counts distinct calendar dates, not application sessions. The
        14-day test measures age, not the span between first and last use;
        sessions after ``today`` are not filtered out. ``first_date`` is the
        date of the first event that registered the term, not its activation.
        Gap membership uses the current local date even with a supplied
        ``today``. Reads take no lock and damaged records are omitted by replay,
        so this result is neither a transaction snapshot nor a health check.
    """
    today=today or date.today().isoformat()
    st=replay(partition); tier1=[]; tier2=[]; fast=[]
    gap_terms={t for f in gap_list(st) for t in f["provisional_terms"]}
    for term in st["terms"].values():
        sessions=term["sessions"]
        if term["term"] in gap_terms: fast.append(term["term"])
        if term["status"]=="provisional" and len(sessions)>=3 and sessions and _days(sessions[0],today)>=14:
            tier1.append(term["term"])
        if term["status"]=="active" and _days(term["first_date"],today)>=182:
            tier2.append(term["term"])
    return {"tier1":tier1,"tier2":tier2,"fast_track":sorted(fast)}

def weekly_review(partition, adversarial_pass=False, today=None):
    """Append eligible vocabulary moves and overwrite the two review files.

    Args:
        partition: Configured partition name to review and write.
        adversarial_pass: Caller assertion that adversarial review passed. A
            truthy value permits all preselected Tier 2 moves; no evidence or
            reviewer identity is verified. Otherwise those terms are deferred.
        today: ISO date for candidate ages, provenance text, and digest filename.
            A falsey value uses the current local date. Appended timestamps,
            log segment dates, gap membership, and the digest heading still
            use the actual clock rather than this supplied date.

    Returns:
        A dict with ``moves``, ``deferred``, ``fast_track``, and ``digest``.
        Each move is a dict with ``term``, ``to`` (``active`` or ``canonical``),
        ``kind`` (the registry value, possibly None), and ``rollback_id``.
        Each deferred entry has ``term`` and a human-readable ``reason``.
        ``fast_track`` is the sorted list from the initial candidate read;
        listing a term there does not itself promote it. ``digest`` is the
        string path to ``rendered/digest-{today}.md`` within the partition.
        Tier 1 moves precede Tier 2 moves, each in candidate order.

    Raises:
        ValueError: The partition or an evaluated date is invalid, or the
            appender's content gate refuses a move.
        RuntimeError: An append encounters damaged log records.
        OSError: A log operation or review-file write fails, including when
            the rendered directory is absent and no move created the layout.

    Notes:
        Candidates are selected once, so a Tier 1 move cannot also become a
        Tier 2 move in the same call. Kinds come from a separate replay and are
        carried forward: only canonical terms marked ``predicate`` expand the
        predicate gate. Neither read is locked or rechecked before each move.

        Events use the literal actor ``lifecycle-engine`` and writer ``owner``.
        These are local labels, not an authentication or approval check. Each
        singleton append takes the partition lock and fsyncs before returning.
        Append creates the configured layout and gate refusals record a reason
        and event hash in ``rejects.jsonl``. Earlier appends survive a later
        failure; the review is not atomic and
        has no stable request IDs for retry deduplication. Rollback IDs and the
        7/14-day windows are recorded metadata, not enforced rollback policy.

        After moves, a fresh replay produces the digest. The dated file is
        written before ``review-queue.md``; both are direct, unlocked writes
        without atomic replacement or explicit fsync. A failure can leave
        committed moves and absent, stale, or partial review files. No graph
        or similarity projection is rebuilt, and no weekly schedule is set.
    """
    today=today or date.today().isoformat()
    c=candidates(partition,today); owner=Owner(); moves=[]
    kinds={t["term"]:t.get("kind") for t in replay(partition)["terms"].values()}
    def move(term, to, tier, window, source):
        """Append one move, then add its summary to the enclosing ``moves`` list.

        Args:
            term: Selected registry term name.
            to: Destination status for the vocabulary event.
            tier: Numeric review tier recorded in the payload.
            window: Rollback-window days recorded without enforcement.
            source: Provenance text required by the append gate.

        Returns:
            None. A successful append adds ``term``, ``to``, ``kind``, and the
            newly generated ``rollback_id`` to the captured summary list.

        Notes:
            Append errors propagate without adding a summary; a low-level
            write failure may still have written log bytes. There is no
            compensation for earlier moves in the enclosing review.
        """
        # Carry the registry kind forward: a term marked
        # kind="predicate" stays a predicate through the review, so
        # reaching canonical expands the gate set. An unmarked or
        # entity term never does.
        rid="rb-"+uuid.uuid4().hex[:10]
        payload={"term":term,"to":to,"tier":tier,"rollback_id":rid,"window_days":window}
        if kinds.get(term): payload["kind"]=kinds[term]
        owner.append(partition,[{"type":"VocabularyChange","actor":"lifecycle-engine",
            "provenance":{"source":source},"payload":payload}],writer="owner")
        moves.append({"term":term,"to":to,"kind":kinds.get(term),"rollback_id":rid})
    for term in c["tier1"]:
        move(term,"active",1,7,"weekly review "+today)
    deferred=[]
    for term in c["tier2"]:
        if not adversarial_pass:
            deferred.append({"term":term,"reason":"adversarial review pass not recorded; deferred"})
            continue
        move(term,"canonical",2,14,"weekly review "+today+" adversarial pass recorded")
    # Keep the log authoritative: review-file failures cannot undo these moves.
    text=digest(partition,moves=moves,deferred=deferred,fast_track=c["fast_track"])
    out=pdir(partition)/"rendered"/f"digest-{today}.md"; out.write_text(text)
    queue=pdir(partition)/"review-queue.md"; queue.write_text(text)
    return {"moves":moves,"deferred":deferred,"fast_track":c["fast_track"],"digest":str(out)}

def digest(partition, moves=None, deferred=None, fast_track=None):
    """Render a Markdown review summary from replay without writing it to disk.

    Args:
        partition: Configured partition name whose current log is replayed.
        moves: Optional list of dicts with ``term``, ``to``, ``rollback_id``,
            and optional ``kind``. These caller-supplied summaries are displayed
            as given, not checked against the log. None means no moves listed.
        deferred: Optional list of dicts with ``term`` and ``reason`` for the
            deferred section. None means no deferred terms listed.
        fast_track: Optional list of term-name strings to suggest for promotion.
            None means no suggestions; this function does not compute them.
            Any displayed kind is read from the current replayed registry.

    Returns:
        A Markdown string ending with a newline. It includes the current local
        date, log head sequence, total fact and activity counts, at most ten
        decision items, all supplied moves and deferrals, every current gap
        fact, and a damaged-record count. Decision slots are filled by unended
        proposed facts first, then contradictions, then fast-track suggestions.
        Each group keeps its replay or supplied order; there is no global
        oldest-first sort despite the section heading. Empty sections use
        placeholder lines, so an empty partition still produces a full digest.

    Raises:
        ValueError: The partition is unknown.
        OSError: Reading the partition log fails.
        KeyError: A supplied move or deferral omits a required key.

    Notes:
        The supplied lists are not mutated, no events are appended, and the
        text does not grant approval or change fact standing. Proposed facts
        are not filtered for effective or expiry dates, and contradictions
        are not filtered for resolution. Gap facts use today's in-force test;
        total fact counts include ended facts. Damaged records omitted during
        replay contribute to the health count. Reads are unlocked, so a digest
        is not guaranteed to share the candidate or move snapshot of a review.
    """
    st=replay(partition)
    proposed=[f for f in st["facts"].values() if f["standing"]=="proposed" and not f.get("ended_by")]
    contra=st["contradictions"]; gap=gap_list(st)
    lines=[f"# Weekly digest — {partition} — {date.today().isoformat()}","",
      f"Log head sequence: {st['head_seq']}. Facts: {len(st['facts'])}. Activities: {len(st['activities'])}.","",
      "## Decisions needed (at most ten, oldest first)"]
    items=[]
    for f in proposed[:10]: items.append(f"- Proposed fact {f['fact_id']}: {f['text']}")
    for c in contra[:10]: items.append(f"- Contradiction: {c.get('a')} vs {c.get('b')}")
    for t in (fast_track or [])[:10]:
        kind=st["terms"].get(t,{}).get("kind")
        items.append(f"- Fast-track term for promotion: {t}" + (f" ({kind})" if kind else ""))
    # One shared cap keeps the queue short; earlier groups can consume all slots.
    lines += items[:10] or ["- None."]
    lines += ["","## What moved"]
    lines += [f"- {m['term']} to {m['to']}" + (f" ({m['kind']})" if m.get("kind") else "")
              + f" (rollback {m['rollback_id']})" for m in (moves or [])] or ["- Nothing moved."]
    lines += ["","## Deferred"]
    lines += [f"- {d['term']}: {d['reason']}" for d in (deferred or [])] or ["- None."]
    lines += ["","## The gap",f"Binding rules on provisional terms: {len(gap)}."]
    lines += [f"- {f['fact_id']}: {f['text']}" for f in gap]
    lines += ["","## Health",f"Damaged records: {len(st['damaged'])}."]
    return "\n".join(lines)+"\n"
