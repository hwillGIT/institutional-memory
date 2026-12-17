"""Expose local institutional-memory operations through the ``im`` command.

The console entry point and ``python -m im.cli`` both call :func:`main`.
Configuration, including the data root, partition choices, owner actor, and
aggregator name, comes from :mod:`im.core` when it is imported. Changing the
environment after import does not refresh those values.

Actor and writer names are caller-supplied labels, not authenticated identities.
This CLI supplies no server authentication, signed receipts, or authorization
boundary. In particular, an explicit fact standing is not checked against the
actor, and a redaction order checks only the configured owner label.

The log is authoritative; graph and similarity stores are derived. ``Owner``
serializes appends with a POSIX partition file lock and fsyncs before returning.
That lock does not cover CLI replay reads, projection rebuilds, exports, backups,
or redaction. These operations are not a transaction or a consistent snapshot
across concurrent invocations. Several commands print an append acknowledgement
before rebuilding stores: a subsequent error does not undo the appended events.
Gate validation precedes batch writes, but an I/O failure during writing can
leave a partial log batch. Exceptions generally propagate to the caller.
"""

import argparse, hashlib, json, sys
from pathlib import Path
from . import core
from .core import (Owner, replay, brief, search, rebuild_all, backup, restore, redact,
                   PARTITIONS, GLOBAL_PARTITION, OWNER_ACTOR, AGGREGATOR, now_iso)

def fact_event(args, standing=None):
    """Build a fact event from parsed fields without validating or persisting it.

    Args:
        args: An argparse-style namespace with ``actor`` and ``writer`` labels;
            ``request_id``; provenance ``source``; fact ``subject``, ``predicate``,
            ``object``, and ``text``; ``extraction``; date strings ``stated_at``,
            ``effective_at``, ``expires_at``, and ``observed_at``; ``freshness``;
            ``global_rule``; and comma-separated ``tags`` and ``terms`` strings
            or None. All attributes must exist. Dates are copied without parsing.
        standing: How to treat the fact: binding means a rule to follow; proposed
            means a suggestion. If you supply a value other than None, it is used.
            With None, use binding only if actor matches OWNER_ACTOR and writer
            matches AGGREGATOR; otherwise proposed. args.standing is not read.

    Returns:
        dict: An unsequenced event with ``type='Fact'``, ``actor``, ``request_id``,
        ``provenance`` containing source and stated_at, a ``tags`` list, and a
        ``payload``. The payload contains subject, predicate, object, text,
        standing, extraction, stated_at, effective_at, expires_at, observed_at,
        freshness_class, global, and terms. Tags and terms are stripped of
        surrounding whitespace and empty comma-separated entries; duplicates
        remain. Empty terms become None, empty tags become [], and global is
        coerced to bool. No fact ID, sequence, or writer field is assigned here.

    Raises:
        AttributeError: A required namespace attribute is absent, or a nonempty
            tags/terms value does not support string splitting.

    Notes:
        The supplied fields are unchanged, and no files are read or written.
        Anyone can request binding; matching names do not prove owner approval.
        Owner.append examines the record and adds its sequence number later.
    """
    actor = args.actor
    if standing is None:
        standing = "binding" if actor==OWNER_ACTOR and args.writer==AGGREGATOR else "proposed"
    return {"type":"Fact","actor":actor,"request_id":args.request_id,
      "provenance":{"source":args.source,"stated_at":args.stated_at},
      "tags":[t.strip() for t in (args.tags or "").split(",") if t.strip()],
      "payload":{"subject":args.subject,"predicate":args.predicate,"object":args.object,"text":args.text,
        "standing":standing,"extraction":args.extraction,"stated_at":args.stated_at,
        "effective_at":args.effective_at,"expires_at":args.expires_at,"observed_at":args.observed_at,
        "freshness_class":args.freshness,"global":bool(args.global_rule),
        "terms":[t.strip() for t in (args.terms or "").split(",") if t.strip()] or None}}

def main(argv=None):
    """Parse one CLI operation, perform it locally, and print its result.

    Args:
        argv: Command and option strings excluding the executable name. None
            lets argparse read ``sys.argv[1:]``. A subcommand is required;
            partition-scoped commands require a configured ``--partition``.

    Returns:
        None: Results are written to stdout, not returned. All commands emit
        JSON except ``digest``, which emits Markdown text. Returning normally
        does not mean that a JSON diagnostic reports all checks passing.

    Raises:
        SystemExit: Argparse handles help (code 0) or invalid/missing options
            (code 2); supersede exits with a message if its fact is not found.
        ValueError: A core gate refuses an event, a redaction label or target is
            invalid, or delegated data/date parsing fails.
        RuntimeError: An append encounters damaged log records.
        OSError: File access, append/fsync, export, or projection operations fail.
        ImportError: A delegated operation needs an unavailable dependency,
            notably Kuzu for graph rebuilds.
        AssertionError: Restore detects a payload checksum mismatch, unless
            Python assertions have been disabled.
        KeyError: Seed input or existing records omit required fields.

    Notes:
        Exceptions are not translated into a uniform error JSON or exit code.
        Delegated archive and database errors can also propagate. ``--source``
        provides provenance text, not proof that a statement is true. Explicit
        ``--standing binding`` is accepted regardless of actor/writer labels.

        Append commands print a list of acknowledgement dictionaries. New
        entries contain request_id, seq, event_id, and fact_id (None when
        absent from the payload); retries have request_id, seq, duplicate=True. Core
        deduplication uses an existing request ID, not payload equality.
        Record-activity, record-fact, supersede, retire, and promote then rebuild
        graph and similarity stores. A printed acknowledgement can therefore
        precede a failing rebuild, with the log already persisted. Checkpoint
        and ingest-file append without rebuilding. Checkpoint stores a
        ContextChange timestamp; ingest-file stores only name, SHA-256, byte
        count, and provenance, not file contents. The file path becomes the
        provenance source unless ``--source`` overrides it.

        Supersede submits a replacement Fact and Supersede event in one append
        call. It copies subject, predicate, terms, and the global flag, defaults
        object to the old value for an absent or empty override, and resets
        dates, freshness, and tags. Standing is recomputed from labels, not
        inherited. Its parsed ``--request-id`` is unused. It preassigns the new
        fact ID from an unlocked replay head, so concurrent appends can make
        that ID stale or collide; no CLI conflict check protects it. Neither
        supersede nor retire requires the target to be currently in force, and
        retire does not check that the target exists.

        Init creates layout directories and prints partitions/root. Health
        prints a partition-keyed mapping of head_seq, facts, activities,
        damaged records, gap count, and canonical_predicates. Health does not
        repair damage or test projection freshness. Brief prints partition,
        trigger, context, date, status, a partition-to-head_seq mapping, and
        lists binding, in_the_gap, takes_effect_later, awaiting_owner, derived,
        verify_live, and nearby. Its trigger is a returned label, not an action
        or scheduling hook; core currently reports status COMPLETE even when
        replay has damaged records. Search prints scored fact dictionaries
        with fact_id, subject, predicate, object, text, standing, ended_by,
        successor, and score; ended or non-binding facts can appear. Limit is
        an integer slice bound, with no positive-value validation by this CLI.

        Promote appends an owner-labelled VocabularyChange directly, bypassing
        weekly-review eligibility thresholds. It carries forward an existing
        term kind unless overridden and, on demotion from canonical, defaults
        rollback_of to the previous rollback_id. These IDs record linkage, not
        an automatic rollback. Weekly-review prints moves, deferred,
        fast_track, and a digest file path; moves append separately, then digest
        and review-queue files are written. A later failure can leave earlier
        moves committed. Its adversarial-pass flag is the caller's assertion,
        not an independently verified review. Digest prints a fresh text view
        without appending events or saving that text. Rebuild replaces derived
        stores and prints graph/similarity count dictionaries; the two rebuilds
        are sequential, not atomic, and similarity embeddings may be absent.

        Export-projection overwrites rendered/neo4j-projection.jsonl and prints
        file, rows, and note. Rows have fact_id, subject, predicate, object,
        text, standing, ended_by, successor, and global. All replayed facts are
        included regardless of standing or dates, except unflagged facts in
        the global partition. Empty output is a single newline. It neither
        initializes missing directories nor changes any external store.

        Backup prints backup and manifest (creation time and per-partition
        head_seq, records, damaged); it archives logs, not configuration or
        projections, without locking out writers. Restore extracts into the
        supplied target and prints a partition-to-nonblank-record-count mapping.
        It checks payload checksums with assertions, not record lengths, does
        not rebuild stores or switch the configured root, and can overwrite
        target files or leave extracted files after a validation failure.
        Redact checks ordered_by against the local owner label, rewrites log
        content into a tombstone without the append lock, then rebuilds stores
        and prints fact_id, content_hash, and reason. It does not redact backups;
        failures may leave rewritten logs or stale projections.

        Ingest-seed prints ingested counts and refused line/reason entries. It
        appends accepted lines individually without rebuilding; malformed input
        can raise after earlier lines persist. Verify prints passed, total,
        and results (check/pass/evidence). It is not read-only: it can append an
        idempotency probe, log rejections, create a backup, and rebuild stores;
        destructive checks use scratch copies. Failed checks in its JSON do
        not by themselves cause this dispatcher to exit unsuccessfully.
    """
    ap=argparse.ArgumentParser(prog="im",description="Institutional memory. Log is truth; stores rebuild by replay.")
    sub=ap.add_subparsers(dest="cmd",required=True)
    def P(name,**kw):
        """Return a subparser with required, configured partition choices.

        Args:
            name: Subcommand name to register.
            **kw: Keyword options forwarded to argparse's add_parser.

        Returns:
            argparse.ArgumentParser: The registered parser for further options.
        """
        p=sub.add_parser(name,**kw); p.add_argument("--partition",required=True,choices=PARTITIONS); return p
    sub.add_parser("init")
    p=P("record-activity"); p.add_argument("--type",default="Action"); p.add_argument("--title",required=True)
    p.add_argument("--text",required=True); p.add_argument("--actor",default=AGGREGATOR); p.add_argument("--source",required=True)
    p.add_argument("--writer",default=AGGREGATOR); p.add_argument("--request-id")
    p=P("record-fact")
    for a in ("--subject","--predicate","--object","--text","--source"): p.add_argument(a,required=True)
    p.add_argument("--actor",default=OWNER_ACTOR); p.add_argument("--writer",default=AGGREGATOR)
    p.add_argument("--standing",choices=["binding","proposed"]); p.add_argument("--extraction",default="EXTRACTED")
    p.add_argument("--stated-at"); p.add_argument("--effective-at"); p.add_argument("--expires-at")
    p.add_argument("--observed-at"); p.add_argument("--freshness",choices=["device","project","other"])
    p.add_argument("--tags"); p.add_argument("--terms"); p.add_argument("--global-rule",action="store_true")
    p.add_argument("--request-id")
    p=P("supersede"); p.add_argument("--fact-id",required=True); p.add_argument("--text",required=True)
    p.add_argument("--object"); p.add_argument("--source",required=True); p.add_argument("--actor",default=OWNER_ACTOR)
    p.add_argument("--writer",default=AGGREGATOR); p.add_argument("--request-id")
    p=P("retire"); p.add_argument("--fact-id",required=True); p.add_argument("--source",required=True)
    p.add_argument("--actor",default=OWNER_ACTOR); p.add_argument("--writer",default=AGGREGATOR)
    p=P("brief"); p.add_argument("--context",required=True); p.add_argument("--trigger",default="task_start")
    p.add_argument("--date")
    p=P("search"); p.add_argument("--query",required=True); p.add_argument("--limit",type=int,default=10)
    p=P("checkpoint"); p.add_argument("--text",required=True); p.add_argument("--source",default="aggregator checkpoint")
    p=P("promote"); p.add_argument("--term",required=True); p.add_argument("--to",default="canonical",
        choices=["active","canonical","provisional"]); p.add_argument("--source",default="owner promotion")
    p.add_argument("--kind",choices=["predicate","entity"],
        help="mark the term a predicate (relationship) or an entity term; "
             "only a canonical predicate term expands the gate set")
    p.add_argument("--rollback-of",
        help="rollback id of the VocabularyChange this move undoes; "
             "demoting a canonical term records it automatically")
    p=P("weekly-review"); p.add_argument("--adversarial-pass",action="store_true",
        help="record that adversarial review passed Tier 2 candidates")
    p=P("digest")
    p=P("rebuild")
    p=P("export-projection")
    p=P("redact"); p.add_argument("--fact-id",required=True); p.add_argument("--reason",required=True)
    p.add_argument("--ordered-by",required=True)
    p=P("ingest-file"); p.add_argument("--file",required=True); p.add_argument("--source")
    p=sub.add_parser("ingest-seed"); p.add_argument("--file",required=True)
    sub.add_parser("backup")
    p=sub.add_parser("restore"); p.add_argument("--archive",required=True); p.add_argument("--target",required=True)
    sub.add_parser("health")
    sub.add_parser("verify")
    args=ap.parse_args(argv)
    owner=Owner()
    if args.cmd=="init":
        core.ensure_layout(); print(json.dumps({"partitions":PARTITIONS,"root":str(core.ROOT)})); return
    if args.cmd=="health":
        out={}
        for part in PARTITIONS:
            st=replay(part); out[part]={"head_seq":st["head_seq"],"facts":len(st["facts"]),
                "activities":len(st["activities"]),"damaged":st["damaged"],"gap":len(core.gap_list(st)),
                "canonical_predicates":st["canonical_predicates"]}
        print(json.dumps(out,indent=1)); return
    if args.cmd=="backup": print(json.dumps(backup(),indent=1)); return
    if args.cmd=="restore": print(json.dumps(restore(args.archive,args.target),indent=1)); return
    if args.cmd=="verify":
        from .verify import run; print(json.dumps(run(),indent=1)); return
    if args.cmd=="ingest-seed":
        from .seed import load_seed; print(json.dumps(load_seed(args.file),indent=1)); return
    part=args.partition
    if args.cmd=="record-activity":
        ev={"type":args.type,"actor":args.actor,"request_id":args.request_id,"title":args.title,
            "provenance":{"source":args.source},"payload":{"title":args.title,"text":args.text}}
        print(json.dumps(owner.append(part,[ev],writer=args.writer))); rebuild_all(part); return
    if args.cmd=="checkpoint":
        ev={"type":"ContextChange","actor":AGGREGATOR,"provenance":{"source":args.source},
            "payload":{"text":args.text,"checkpoint_at":now_iso()}}
        print(json.dumps(owner.append(part,[ev]))); return
    if args.cmd=="record-fact":
        print(json.dumps(owner.append(part,[fact_event(args,args.standing)],writer=args.writer)))
        rebuild_all(part); return
    if args.cmd=="supersede":
        st=replay(part); old=st["facts"].get(args.fact_id)
        if not old: raise SystemExit(f"fact not found: {args.fact_id}")
        import argparse as _a
        ns=_a.Namespace(subject=old["subject"],predicate=old["predicate"],object=args.object or old["object"],
            text=args.text,source=args.source,actor=args.actor,writer=args.writer,extraction="EXTRACTED",
            stated_at=None,effective_at=None,expires_at=None,observed_at=None,freshness=None,tags="",
            terms=",".join(old.get("terms") or []),global_rule=old.get("global"),request_id=None)
        new=fact_event(ns)
        # Preassign the successor link so both events can pass validation in one
        # batch. Replay is outside the append lock: this ID is not a reservation
        # and a concurrent writer can make the replay-derived sequence stale.
        new["payload"]["fact_id"]=f"{part}-f{st['head_seq']+1}"
        sup={"type":"Supersede","actor":args.actor,"provenance":{"source":args.source},
             "payload":{"target":args.fact_id,"successor":new["payload"]["fact_id"]}}
        print(json.dumps(owner.append(part,[new,sup],writer=args.writer))); rebuild_all(part); return
    if args.cmd=="retire":
        ev={"type":"Retire","actor":args.actor,"provenance":{"source":args.source},"payload":{"target":args.fact_id}}
        print(json.dumps(owner.append(part,[ev],writer=args.writer))); rebuild_all(part); return
    if args.cmd=="brief":
        print(json.dumps(brief(part,args.context,args.trigger,args.date),indent=1,default=str)); return
    if args.cmd=="search":
        print(json.dumps(search(part,args.query,args.limit),indent=1,default=str)); return
    if args.cmd=="promote":
        import uuid
        current=replay(part)["terms"].get(args.term,{})
        kind=args.kind or current.get("kind")
        rollback_of=args.rollback_of
        # Preserve which promotion a demotion undoes; this is a logged link,
        # not a rollback executor or proof of owner authentication.
        if rollback_of is None and current.get("status")=="canonical" and args.to!="canonical":
            rollback_of=current.get("rollback_id")
        payload={"term":args.term,"to":args.to,"route":"owner-promotion",
                 "rollback_id":"rb-"+uuid.uuid4().hex[:10]}
        if kind: payload["kind"]=kind
        if rollback_of: payload["rollback_of"]=rollback_of
        ev={"type":"VocabularyChange","actor":OWNER_ACTOR,"provenance":{"source":args.source},
            "payload":payload}
        print(json.dumps(owner.append(part,[ev]))); rebuild_all(part); return
    if args.cmd=="weekly-review":
        from .promotion import weekly_review
        print(json.dumps(weekly_review(part,adversarial_pass=args.adversarial_pass),indent=1,default=str)); return
    if args.cmd=="digest":
        from .promotion import digest
        print(digest(part)); return
    if args.cmd=="rebuild": print(json.dumps(rebuild_all(part),indent=1)); return
    if args.cmd=="export-projection":
        st=replay(part); rows=[]
        # This is a replay export, not an in-force or binding-only brief. Only
        # the global visibility flag filters rows; ended facts remain history.
        for f in st["facts"].values():
            if part==GLOBAL_PARTITION and not f.get("global"): continue
            rows.append({k:f.get(k) for k in ("fact_id","subject","predicate","object","text","standing","ended_by","successor","global")})
        out=core.pdir(part)/"rendered"/"neo4j-projection.jsonl"
        out.write_text("\n".join(json.dumps(r) for r in rows)+"\n")
        print(json.dumps({"file":str(out),"rows":len(rows),"note":"export only; external stores untouched"})); return
    if args.cmd=="redact":
        print(json.dumps(redact(part,args.fact_id,args.reason,args.ordered_by))); return
    if args.cmd=="ingest-file":
        # Retain an artifact fingerprint, not the bytes. Provenance still
        # contains the caller's path unless a separate source is supplied.
        data=Path(args.file).read_bytes()
        ev={"type":"Artifact","actor":AGGREGATOR,"provenance":{"source":args.source or args.file},
            "payload":{"title":Path(args.file).name,"sha256":hashlib.sha256(data).hexdigest(),"bytes":len(data)}}
        print(json.dumps(owner.append(part,[ev]))); return

if __name__=="__main__":
    main()
