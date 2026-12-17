"""Persist partition events and derive memory state by replaying their logs.

The JSON Lines log is authoritative; Kuzu and SQLite stores are replaceable
projections. Records carry a byte length and SHA-256 checksum for detecting
corruption, not a signature or proof of who wrote them. Redaction is the
exception to append-only history: it rewrites matching records as tombstones.

Configuration and ``ROOT`` are captured at import time from ``IM_ROOT``, its
``im.config.json``, and environment overrides. Partition names, actor labels,
and event contents come from trusted local callers. Owner identity is a
configured string, not server authentication; this module does not enforce
who may assign binding standing or record vocabulary and review decisions.

Only ``Owner.append`` takes a POSIX advisory partition lock. Readers, backups,
redaction, and projection rebuilds do not share that lock, so callers must
coordinate them when a stable snapshot is required. Appending and rebuilding
are separate operations: a rebuild failure does not undo a successful append.
"""
import hashlib, json, os, re, sqlite3, fcntl, shutil, tarfile, uuid
from datetime import datetime, timezone, date, timedelta
from pathlib import Path

ROOT = Path(os.environ.get("IM_ROOT", Path.cwd() / "institutional-memory-data"))


def _config():
    """Read local configuration and apply environment overrides.

    Returns:
        Dict with ``partitions`` (default main and global),
        ``global_partition`` (default global when in the partition list,
        otherwise None, unless explicitly overridden),
        ``restricted_partitions`` (default empty), ``owner_actor`` (owner),
        and ``aggregator`` (aggregator).

    Raises:
        OSError: The existing configuration file cannot be read.
        json.JSONDecodeError: The file is not valid JSON.
        AttributeError: The decoded configuration is not a mapping.

    Notes:
        ``IM_PARTITIONS`` and ``IM_RESTRICTED_PARTITIONS`` are comma-separated
        lists; blank entries are discarded and an empty environment value
        falls back to the file or default. ``IM_GLOBAL_PARTITION``,
        ``IM_OWNER_ACTOR``, and ``IM_AGGREGATOR`` override scalar values,
        including with an empty string. Values and path safety are not
        validated. Module constants call this once at import time.
    """
    cfg = {}
    path = ROOT / "im.config.json"
    if path.exists():
        cfg = json.loads(path.read_text())
    def env_list(name, key, default):
        """Prefer a nonempty comma-list environment value over configuration."""
        if os.environ.get(name):
            return [x.strip() for x in os.environ[name].split(",") if x.strip()]
        return cfg.get(key, default)
    partitions = env_list("IM_PARTITIONS", "partitions", ["main", "global"])
    return {
        "partitions": partitions,
        "global_partition": os.environ.get("IM_GLOBAL_PARTITION",
                                           cfg.get("global_partition", "global" if "global" in partitions else None)),
        "restricted_partitions": env_list("IM_RESTRICTED_PARTITIONS", "restricted_partitions", []),
        "owner_actor": os.environ.get("IM_OWNER_ACTOR", cfg.get("owner_actor", "owner")),
        "aggregator": os.environ.get("IM_AGGREGATOR", cfg.get("aggregator", "aggregator")),
    }


CONFIG = _config()
PARTITIONS = CONFIG["partitions"]
GLOBAL_PARTITION = CONFIG["global_partition"]
RESTRICTED_PARTITIONS = CONFIG["restricted_partitions"]
OWNER_ACTOR = CONFIG["owner_actor"]
AGGREGATOR = CONFIG["aggregator"]
# Seed set. The canonical set of a partition is this seed set plus
# every term the registry replay shows as canonical with
# kind="predicate". See canonical_predicates().
PREDICATES = {"GOVERNED_BY","PROHIBITED","REQUIRES_APPROVAL","DECIDED_BY","OWNED_BY","PART_OF",
 "DEPENDS_ON","USES","LOCATED_AT","STATUS_IS","DUE_ON","SENDS_TO","SUPERSEDES","CONTRADICTS","RELATED_TO"}
TERM_STATUSES = {"provisional","active","canonical"}
TERM_KINDS = {"predicate","entity"}
PREDICATE_NAME = re.compile(r"^[A-Z][A-Z0-9_]*$")
EVENT_TYPES = {"Decision","DesignDecision","Debate","Prediction","Outcome","Action","Insight","Artifact",
 "Meeting","Requirement","Question","Answer","Clarification","ContextChange","Fact","Supersede","Retire",
 "Contradict","Confirm","Review","VocabularyChange","ConfigChange","SegmentSeal","Recovery","Redaction"}
SINGLE_VALUE = {"STATUS_IS","OWNED_BY","DUE_ON","LOCATED_AT"}
FRESH_DAYS = {"device":1,"project":30,"other":30}
RESTRICTED = re.compile(os.environ.get("IM_RESTRICTED_PATTERN", r"\b(patient|diagnos\w*|prescription|medication|dosage|symptom|treatment plan|phi|medical record|lab result|blood pressure|diabetes|cancer|therapy session|clinical note)\b"), re.I)
SECRET = re.compile(r"(sk-[A-Za-z0-9]{16,}|ghp_[A-Za-z0-9]{16,}|AKIA[0-9A-Z]{16}|-----BEGIN [A-Z ]*PRIVATE KEY|\b\d{3}-\d{2}-\d{4}\b|password\s*[:=]\s*\S+|bearer\s+[A-Za-z0-9._-]{16,})", re.I)

def now_iso():
    """Return the current local, timezone-aware ISO timestamp to the second."""
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")

def pdir(partition):
    """Return a configured partition's path without creating it.

    Args:
        partition: Name in the import-time ``PARTITIONS`` list.

    Returns:
        Path under ``ROOT`` for the supplied name.

    Raises:
        ValueError: The name is not configured.

    Notes:
        Membership is the only check; configuration must supply safe relative
        names. This is a local namespace boundary, not access control.
    """
    if partition not in PARTITIONS: raise ValueError(f"unknown partition {partition}")
    return ROOT / partition

def ensure_layout():
    """Create missing data directories for every configured partition.

    Creates log, graph, similarity, and rendered directories plus root-level
    ops and backup directories. Existing contents are preserved. Returns None;
    filesystem errors propagate and may leave a partially created layout.
    """
    for p in PARTITIONS:
        for sub in ("log","graph","similarity","rendered"):
            (pdir(p)/sub).mkdir(parents=True, exist_ok=True)
    (ROOT/"ops").mkdir(parents=True, exist_ok=True)
    (ROOT/"backup").mkdir(parents=True, exist_ok=True)

def _checksum(payload_bytes):
    """Return the SHA-256 hex digest of bytes; this does not authenticate them."""
    return hashlib.sha256(payload_bytes).hexdigest()

def segment_path(partition, when=None):
    """Return the daily ``.001.jsonl`` log path without creating the file.

    Args:
        partition: Configured partition name.
        when: Date-like value with ``isoformat()``. None, False, zero, or an empty
            value selects today's local date, regardless of the event timestamp.

    Returns:
        Path to the single segment used for that day; no size rotation occurs.

    Raises:
        ValueError: The partition is not configured.
    """
    d = (when or date.today()).isoformat()
    return pdir(partition)/"log"/f"{d}.001.jsonl"

def read_records(partition):
    """Read checksum-valid payloads and report individual damaged log lines.

    Args:
        partition: Configured partition name.

    Returns:
        Tuple ``(records, damaged)``. ``records`` is a list of event payloads
        sorted by payload ``seq``. ``damaged`` contains dicts with ``segment``
        (basename), ``line`` (one-based), and ``error`` for nonblank lines that
        cannot be decoded or fail length/checksum verification. A missing log
        directory yields two empty lists; blank lines are ignored.

    Raises:
        ValueError: The partition is not configured.
        OSError: A segment cannot be read.
        UnicodeError: A segment cannot be decoded as text.
        KeyError: A checksum-valid payload lacks ``seq`` during sorting.
        TypeError: Valid payloads cannot be indexed or ordered by ``seq``.

    Notes:
        The checksum covers compact, sorted-key JSON of the payload, not the
        entire envelope. Sequence continuity, uniqueness, envelope ``seq``,
        event schema, signatures, and batch completeness are not checked.
        No lock is taken, so concurrent writes can expose an incomplete line.
    """
    records, damaged = [], []
    logdir = pdir(partition)/"log"
    if not logdir.exists(): return records, damaged
    for seg in sorted(logdir.glob("*.jsonl")):
        for lineno, line in enumerate(seg.read_text().splitlines(), 1):
            if not line.strip(): continue
            try:
                rec = json.loads(line)
                payload = rec["payload"]
                raw = json.dumps(payload, sort_keys=True, separators=(",",":")).encode()
                if rec["len"] != len(raw) or rec["checksum"] != _checksum(raw):
                    raise ValueError("checksum/length mismatch")
                records.append(payload)
            except Exception as e:
                damaged.append({"segment":seg.name,"line":lineno,"error":str(e)})
    records.sort(key=lambda r: r["seq"])
    return records, damaged

def _fold_term_event(terms, event):
    """Apply one fact or vocabulary event to a mutable term registry.

    Args:
        terms: Dict keyed by term name; entries are updated in place.
        event: Event mapping with ``type`` and optional ``payload``.

    Returns:
        The same ``terms`` dict. New entries contain ``term``, provisional
        ``status``, and None ``kind``. Vocabulary changes apply truthy status
        and kind values and set ``rollback_id`` and ``rollback_of``.

    Notes:
        Facts register explicit nonempty ``terms`` or fall back to subject and
        object, without demoting existing entries. Other event types have no
        effect. This helper does not validate changes or caller authority.
    """
    t, p = event.get("type"), event.get("payload",{}) or {}
    if t == "Fact":
        for term in p.get("terms") or [p.get("subject"), p.get("object")]:
            if term:
                terms.setdefault(term, {"term":term,"status":"provisional","kind":None})
    elif t == "VocabularyChange" and p.get("term"):
        term = terms.setdefault(p["term"], {"term":p["term"],"status":"provisional","kind":None})
        if p.get("to"): term["status"] = p["to"]
        if p.get("kind"): term["kind"] = p["kind"]
        term["rollback_id"] = p.get("rollback_id")
        term["rollback_of"] = p.get("rollback_of")
    return terms

def term_registry(records):
    """Build a fresh minimal term registry in the supplied event order.

    Args:
        records: Iterable of event payload mappings, normally in sequence
            order from ``read_records``; this function does not sort them.

    Returns:
        Dict keyed by term name with ``term``, ``status``, ``kind``, and any
        vocabulary rollback metadata. No files or supplied records are edited.
    """
    terms = {}
    for ev in records: _fold_term_event(terms, ev)
    return terms

def canonical_predicates(records=None, terms=None):
    """Return seed predicates plus canonical registry terms of predicate kind.

    Args:
        records: Events to fold when ``terms`` is None; defaults to no events.
        terms: Precomputed registry; even an empty dict takes precedence over
            ``records`` and is not modified.

    Returns:
        New set of predicate names. Canonical entity or untyped terms do not
        expand it, and demoting a seed name cannot remove that seed predicate.
    """
    if terms is None: terms = term_registry(records or [])
    return set(PREDICATES) | {name for name, term in terms.items()
        if term.get("status") == "canonical" and term.get("kind") == "predicate"}

def gate(partition, event, terms=None):
    """Check content and controlled vocabulary before an event is appended.

    Args:
        partition: Partition whose restrictions and predicate registry apply.
        event: Event mapping with a truthy ``provenance.source``. Facts need a
            canonical predicate and truthy subject, object, and plain text.
        terms: Registry including prior batch events. If None, a non-seed fact
            predicate causes a log read; seed predicates need no registry read.

    Returns:
        First refusal reason as a string, or None. Checks cover secret-shaped
        content, provenance, controlled vocabulary status/kind and predicate
        naming, fact fields, restricted-pattern content in restricted
        partitions, and a JSON representation larger than 65,536 bytes.

    Raises:
        ValueError: A needed registry read names an unknown partition, or the
            event cannot be represented as JSON (for example, a circular value).
        OSError: A needed registry read fails.
        AttributeError: Expected event, provenance, or payload mappings are
            replaced by incompatible values.

    Notes:
        This check neither writes a rejection record nor validates event type,
        standing, dates, or identity. ``Owner.append`` checks event type and
        logs gate refusals. Regex matching is heuristic, not comprehensive
        secret or sensitive-data detection. Size uses ``json.dumps`` with
        ``default=str`` before append assigns sequence and fact identifiers;
        it is not an exact stored-envelope size limit. Damaged lines from a
        standalone registry read are ignored, unlike in ``Owner.append``.
    """
    blob = json.dumps(event, default=str)
    if SECRET.search(blob): return "credential-shaped content refused"
    if not event.get("provenance",{}).get("source"): return "provenance source required"
    if event.get("type") == "VocabularyChange":
        p = event.get("payload",{}) or {}
        if p.get("to") and p["to"] not in TERM_STATUSES:
            return f"term status not in controlled list: {p['to']}"
        if p.get("kind") and p["kind"] not in TERM_KINDS:
            return f"term kind not in controlled list: {p['kind']}"
        if p.get("kind") == "predicate" and not PREDICATE_NAME.match(str(p.get("term",""))):
            return f"predicate term must be UPPER_SNAKE_CASE: {p.get('term')}"
    if event.get("type") == "Fact":
        f = event.get("payload",{})
        pred = f.get("predicate")
        if pred not in PREDICATES:
            if terms is None:
                terms = term_registry(read_records(partition)[0])
            term = terms.get(pred)
            if not term or term.get("status") != "canonical" or term.get("kind") != "predicate":
                if term is None: standing = "unknown term"
                else: standing = f"{term.get('status')} {term.get('kind') or 'term'}"
                return (f"predicate not canonical in {partition}: {pred} ({standing}). "
                    f"Record the fact under RELATED_TO, register {pred} as a provisional "
                    f"predicate, then promote it: bin/im promote --partition {partition} "
                    f"--term {pred} --kind predicate --to canonical, or the weekly review.")
        if not f.get("subject") or not f.get("object"): return "fact needs subject and object"
        if not f.get("text"): return "fact needs plain text"
    if partition in RESTRICTED_PARTITIONS and RESTRICTED.search(blob):
        return f"restricted content refused in {partition} partition (fail closed)"
    if len(blob.encode()) > 65536: return "record over 64KB refused"
    return None

class Owner:
    """Serialize cooperating local appends with a POSIX partition file lock.

    Instances hold no lock between calls. The context manager is convenience
    syntax only: each ``append`` opens and closes its own lock file. Actor and
    writer labels are supplied by callers, not authenticated by this class.
    Readers, redaction, and rebuilds do not participate in its advisory lock.
    """
    def __enter__(self):
        """Return this appender; entering the context acquires no resources."""
        return self
    def __exit__(self,*a):
        """Leave the context without cleanup or suppression of exceptions.

        Args:
            *a: Standard context-manager exception type, value, and traceback;
                unused because each append owns its resources independently.
        """
        pass
    def append(self, partition, events, writer=None):
        """Validate a batch, append new events, and fsync before returning.

        Args:
            partition: Configured partition to read and append.
            events: Sized iterable of event dicts in intended order. Each needs
                a controlled ``type``, provenance source, and type-specific
                payload. Optional truthy ``request_id`` enables retries against
                records already on disk. Fact payloads must be mutable dicts.
            writer: Stored writer label; falsey values use ``AGGREGATOR``. It
                does not restrict who may call this method or set standing.

        Returns:
            List with one dict per input event, in input order. New events
            yield ``request_id``, ``seq``, ``event_id``, and ``fact_id`` (None
            when absent). Previously logged request IDs yield only
            ``request_id``, ``seq``, and ``duplicate=True``. An empty batch
            returns an empty list, but still creates layout and checks the log.

        Raises:
            RuntimeError: Any damaged lines are reported before preparation.
            ValueError: Partition or event type is unknown, the gate refuses an
                event, or JSON serialization fails with a value error.
            TypeError: Events are not sized or contain nonserializable values.
            OSError: Layout, locking, rejection logging, append, or fsync fails.

        Notes:
            A blocking exclusive ``fcntl.flock`` covers log read, sequence
            allocation, preparation, and append. Closing the lock file releases
            it on exceptions too. This orders cooperating appends on a shared
            filesystem; it is not a distributed lock or a reader snapshot.

            Duplicate IDs are checked only against existing log records, not
            new events in this batch; their replacement content is not compared
            or gated. New events receive partition, writer, batch metadata,
            sequence, and event ID; recorded time and schema version default
            only when absent. Top-level dicts are copied, but a generated
            ``fact_id`` mutates the caller's shared nested fact payload, even
            if a later event refuses the batch.

            All new events pass the gate before any log line is written, and
            earlier vocabulary changes affect later facts in the batch. A gate
            refusal appends time, reason, and an event hash to ``rejects.jsonl``
            before raising; that file is not fsynced here. A refusal writes no
            prepared log events. This is not a crash-atomic transaction:
            serialization, I/O, or fsync failure during writing can leave a
            partial batch, and replay does not check batch completeness. The
            segment is fsynced, not its parent directory. No projections are
            rebuilt, so a later caller rebuild failure cannot undo this append.
        """
        writer = writer or AGGREGATOR
        ensure_layout()
        lockpath = pdir(partition)/"owner.lock"
        with open(lockpath,"a+") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            records, damaged = read_records(partition)
            if damaged: raise RuntimeError(f"damaged log in {partition}: {damaged[:3]}; restore or recover first")
            seen_requests = {r["request_id"]: r for r in records}
            # Registry from the log, folded forward as the batch is
            # prepared: a VocabularyChange earlier in the batch counts
            # for facts later in the batch. Prepare before writing so a gate
            # refusal writes none of it; later I/O is not crash-atomic.
            terms = term_registry(records)
            out = []
            batch_id = uuid.uuid4().hex[:12]
            seq = (records[-1]["seq"] if records else 0)
            prepared = []
            for ev in events:
                rid = ev.get("request_id") or uuid.uuid4().hex
                if rid in seen_requests:
                    out.append({"request_id":rid,"seq":seen_requests[rid]["seq"],"duplicate":True})
                    continue
                ev = dict(ev); ev["request_id"]=rid; ev["writer"]=writer
                ev["partition"]=partition; ev.setdefault("recorded_at", now_iso())
                ev.setdefault("schema_version",1); ev["batch_id"]=batch_id; ev["batch_size"]=len(events)
                if ev.get("type") not in EVENT_TYPES: raise ValueError(f"bad event type {ev.get('type')}")
                reason = gate(partition, ev, terms)
                if reason:
                    rej = {"at":now_iso(),"reason":reason,"hash":_checksum(json.dumps(ev,sort_keys=True,default=str).encode())}
                    with open(pdir(partition)/"rejects.jsonl","a") as fh: fh.write(json.dumps(rej)+"\n")
                    raise ValueError(reason)
                seq += 1; ev["seq"]=seq; ev["event_id"]=f"{partition}:{seq}"
                if ev["type"]=="Fact":
                    ev["payload"].setdefault("fact_id", f"{partition}-f{seq}")
                prepared.append(ev)
                _fold_term_event(terms, ev)
                out.append({"request_id":rid,"seq":seq,"event_id":ev["event_id"],
                            "fact_id":ev.get("payload",{}).get("fact_id")})
            if prepared:
                seg = segment_path(partition)
                with open(seg,"a") as fh:
                    for ev in prepared:
                        raw = json.dumps(ev, sort_keys=True, separators=(",",":")).encode()
                        fh.write(json.dumps({"seq":ev["seq"],"len":len(raw),"checksum":_checksum(raw),"payload":ev})+"\n")
                    fh.flush(); os.fsync(fh.fileno())
            fcntl.flock(lock, fcntl.LOCK_UN)
            return out

def replay(partition):
    """Fold checksum-valid log events into current in-memory state.

    Args:
        partition: Configured partition name.

    Returns:
        Dict containing ``partition``; sequence-ordered ``records`` and
        ``damaged`` diagnostics from ``read_records``; ``facts`` keyed by
        fact ID; ``terms`` keyed by name; sorted ``canonical_predicates``;
        ``scopes`` keyed by scope name; event lists ``activities`` and
        ``checkpoints``; contradiction payload list ``contradictions``; and
        ``head_seq`` (last valid record's sequence, or zero).

        Fact entries copy payload fields and add event/actor/writer/provenance,
        sequence/version, partition, tags, and standing (default proposed).
        They retain ended and rejected history, with ``ended_by`` and
        ``successor`` initially None. Term entries include status, kind,
        first sequence/date, sorted distinct observation-date ``sessions``,
        scope, and any vocabulary version/rollback fields. Scope entries
        contain status, members, version, and rollback metadata.

    Raises:
        ValueError: The partition is not configured.
        OSError: Log files cannot be read.
        KeyError: A checksum-valid event lacks fields required by its type.
        TypeError: Event fields have incompatible structures or term keys.

    Notes:
        This reads no derived store and takes no lock. Damaged lines are
        reported but valid events are still folded; schema and batch validity
        are not checked. No files are changed. Some nested returned values
        share objects with ``records``; this is not an independent deep copy.

        Supersede/Retire, Confirm, and Review affect only facts already seen;
        missing targets are ignored. Reused fact IDs overwrite earlier entries.
        Supersede/Retire records an end date and successor, not a removal.
        Review applies the supplied standing without authenticating its actor.
        Vocabulary changes apply logged status/kind/scope values, without
        recomputing promotion eligibility. ContextChange events become
        checkpoints; selected activity types are retained; other types,
        including redaction tombstones, have no state-folding action.
        Dates are not an as-of replay cutoff: later decisions are folded too.
    """
    records, damaged = read_records(partition)
    facts, terms, scopes, activities, checkpoints = {}, {}, {}, [], []
    contradictions = []
    for ev in records:
        t, p = ev["type"], ev.get("payload",{})
        if t == "Fact":
            f = dict(p); f.update({"seq":ev["seq"],"event_id":ev["event_id"],"actor":ev.get("actor"),
                "writer":ev.get("writer"),"provenance":ev.get("provenance",{}),
                "standing":p.get("standing","proposed"),"ended_by":None,"successor":None,
                "version":ev["seq"],"partition":partition,"tags":ev.get("tags",[])})
            facts[f["fact_id"]] = f
            for term in f.get("terms",[]) or [f["subject"], f["object"]]:
                terms.setdefault(term, {"term":term,"status":"provisional","kind":None,"first_seq":ev["seq"],
                    "first_date":ev["recorded_at"][:10],"sessions":set(),"scope":None})
                terms[term]["sessions"].add(ev["recorded_at"][:10])
        elif t in ("Supersede","Retire"):
            tgt = facts.get(p.get("target"))
            if tgt:
                tgt["ended_by"]=ev["event_id"]; tgt["ended_at"]=p.get("effective_at") or ev["recorded_at"][:10]
                tgt["successor"]=p.get("successor"); tgt["version"]=ev["seq"]
        elif t == "Contradict":
            contradictions.append(p)
            for fid in (p.get("a"),p.get("b")):
                if fid in facts: facts[fid].setdefault("contradicts",[]).append(p.get("b") if fid==p.get("a") else p.get("a"))
        elif t == "Confirm":
            if p.get("target") in facts: facts[p["target"]]["confirmed_at"]=ev["recorded_at"][:10]
        elif t == "Review":
            if p.get("target") in facts:
                facts[p["target"]]["standing"]=p.get("standing","binding")
                facts[p["target"]]["version"]=ev["seq"]
        elif t == "VocabularyChange":
            if p.get("term"):
                term = terms.setdefault(p["term"], {"term":p["term"],"status":"provisional","kind":None,
                    "first_seq":ev["seq"],"first_date":ev["recorded_at"][:10],"sessions":set(),"scope":None})
                if p.get("to"): term["status"]=p["to"]
                if p.get("kind"): term["kind"]=p["kind"]
                if p.get("scope"): term["scope"]=p["scope"]
                term["version"]=ev["seq"]; term["rollback_id"]=p.get("rollback_id")
                term["rollback_of"]=p.get("rollback_of")
            if p.get("scope") and p.get("scope_to"):
                sc = scopes.setdefault(p["scope"], {"scope":p["scope"],"status":"provisional","members":[]})
                sc["status"]=p["scope_to"]; sc["version"]=ev["seq"]; sc["rollback_id"]=p.get("rollback_id")
                if p.get("members"): sc["members"]=p["members"]
        elif t == "ContextChange":
            checkpoints.append(ev)
        elif t in ("Action","Decision","Outcome","Meeting","Artifact","Insight","Requirement","Question","Answer","Clarification","DesignDecision","Debate","Prediction"):
            activities.append(ev)
    for term in terms.values(): term["sessions"]=sorted(term["sessions"])
    return {"partition":partition,"records":records,"damaged":damaged,"facts":facts,"terms":terms,
            "canonical_predicates":sorted(canonical_predicates(terms=terms)),
            "scopes":scopes,"activities":activities,"checkpoints":checkpoints,"contradictions":contradictions,
            "head_seq": records[-1]["seq"] if records else 0}

def in_force(fact, on=None):
    """Test a replayed fact's date bounds without checking its standing.

    Args:
        fact: Mapping with optional effective, expiry, and end dates.
        on: ISO date string; a falsey value uses today's local date.

    Returns:
        False before a truthy ``effective_at``, after a truthy ``expires_at``,
        or on/after a truthy ``ended_at``; otherwise True. The effective and
        expiry dates themselves are inclusive, while the end date is not.

    Notes:
        Comparisons are lexical; callers must supply comparable ISO date
        strings. This neither parses dates nor checks ``ended_by``, standing,
        or whether the fact existed on that date. The fact is not modified.
    """
    on = on or date.today().isoformat()
    if fact.get("effective_at") and fact["effective_at"] > on: return False
    if fact.get("expires_at") and fact["expires_at"] < on: return False
    if fact.get("ended_at") and fact["ended_at"] <= on: return False
    return True

def gap_list(state, on=None):
    """List in-force binding restrictions that mention noncanonical terms.

    Args:
        state: Replay result with ``facts`` and ``terms`` mappings.
        on: ISO date string passed to ``in_force``; defaults to today.

    Returns:
        List of shallow fact copies with an added ``provisional_terms`` list.
        Only binding PROHIBITED and REQUIRES_APPROVAL facts qualify. Explicit
        nonempty fact terms are used, otherwise subject and object; missing,
        active, and provisional registry entries all count as noncanonical.

    Notes:
        Seed predicate membership alone does not make an entity term canonical.
        No context, global flag, or similarity filter is applied here. State
        is not modified; malformed state fields raise their normal errors.
    """
    out=[]
    for f in state["facts"].values():
        if f["predicate"] in ("PROHIBITED","REQUIRES_APPROVAL") and f["standing"]=="binding" and in_force(f,on):
            prov=[t for t in (f.get("terms") or [f["subject"],f["object"]])
                  if state["terms"].get(t,{}).get("status")!="canonical"]
            if prov: out.append({**f,"provisional_terms":prov})
    return out

# ---------- derived stores ----------
def rebuild_similarity(partition, embed=True):
    """Replace a partition's SQLite text/vector projection from replay state.

    Args:
        partition: Configured partition name.
        embed: Whether to attempt MiniLM embeddings when facts exist. False
            still creates the empty vectors table and full-text projection.

    Returns:
        Dict with ``facts`` (inserted fact count), ``vectors`` (inserted vector
        count), and ``head_seq`` from the replay used for this rebuild.

    Raises:
        ValueError: The partition is not configured.
        OSError: Projection directories or the previous database cannot be
            created or removed, or replay cannot read the log.
        sqlite3.Error: SQLite, FTS5, insertion, or commit fails outside the
            embedding fallback handler.

    Notes:
        Every replayed fact is indexed, including ended and rejected facts;
        eligibility remains the caller's job. The existing ``gen-0001.sqlite``
        is unlinked before creating its replacement. There is no lock, atomic
        generation swap, or rollback to the old database on failure.

        Embedding imports/model initialization may require installed optional
        libraries and model files or a download. Vectors are normalized float32
        blobs. Exceptions during embedding are recorded as ``embedding_error``
        metadata (first 300 characters), and text indexing continues; vectors
        already inserted can remain after a later embedding error. Successful
        embedding records the model description. Head sequence metadata is
        written before commit. The authoritative log is never changed.
    """
    state = replay(partition)
    dbpath = pdir(partition)/"similarity"/"gen-0001.sqlite"
    dbpath.parent.mkdir(parents=True, exist_ok=True)
    if dbpath.exists(): dbpath.unlink()
    db = sqlite3.connect(dbpath)
    db.execute("CREATE TABLE facts(fact_id TEXT PRIMARY KEY, subject TEXT, predicate TEXT, object TEXT, text TEXT, standing TEXT, seq INTEGER)")
    db.execute("CREATE VIRTUAL TABLE facts_fts USING fts5(fact_id, text, subject, object)")
    db.execute("CREATE TABLE vectors(fact_id TEXT PRIMARY KEY, dim INTEGER, vec BLOB)")
    db.execute("CREATE TABLE meta(k TEXT PRIMARY KEY, v TEXT)")
    facts = list(state["facts"].values())
    for f in facts:
        db.execute("INSERT INTO facts VALUES(?,?,?,?,?,?,?)",(f["fact_id"],f["subject"],f["predicate"],str(f["object"]),f["text"],f["standing"],f["seq"]))
        db.execute("INSERT INTO facts_fts VALUES(?,?,?,?)",(f["fact_id"],f["text"],f["subject"],str(f["object"])))
    nvec=0
    if embed and facts:
        try:
            from fastembed import TextEmbedding
            import numpy as np
            model = TextEmbedding(model_name="sentence-transformers/all-MiniLM-L6-v2")
            vecs = list(model.embed([f["text"] for f in facts]))
            for f,v in zip(facts,vecs):
                arr=np.asarray(v,dtype="float32"); arr=arr/(np.linalg.norm(arr) or 1)
                db.execute("INSERT INTO vectors VALUES(?,?,?)",(f["fact_id"],len(arr),arr.tobytes())); nvec+=1
            db.execute("INSERT INTO meta VALUES('embedding_model','sentence-transformers/all-MiniLM-L6-v2 (fastembed ONNX, 384d, cosine)')")
        except Exception as e:
            db.execute("INSERT INTO meta VALUES('embedding_error',?)",(str(e)[:300],))
    db.execute("INSERT INTO meta VALUES('head_seq',?)",(str(state["head_seq"]),))
    db.commit(); db.close()
    return {"facts":len(facts),"vectors":nvec,"head_seq":state["head_seq"]}

def rebuild_graph(partition):
    """Replace a partition's Kuzu graph projection from all replayed facts.

    Args:
        partition: Configured partition name.

    Returns:
        Dict with ``facts``, ``entities`` (distinct subjects and stringified
        objects), and the replay's ``head_seq``. Fact nodes link to subject
        and object entities; a present successor links to its predecessor
        through a REPLACES edge. Ended and rejected facts remain in the graph.

    Raises:
        ValueError: The partition is not configured.
        OSError: Replay, directory creation, or removal of old graph files fails.
        ImportError: The Kuzu dependency is unavailable.
        RuntimeError: Kuzu database creation or queries fail.

    Notes:
        Files and directories matching ``graph.kuzu*`` are removed before
        importing Kuzu or building the replacement. Writes use chunks of up
        to 1,000 rows but no encompassing transaction, atomic swap, or partition
        lock. Failure can leave a missing or partial projection; the log is
        unchanged. IDs are constructed from partition/name or supplied fact
        IDs, not authenticated identities. No explicit connection close is
        performed here.
    """
    state = replay(partition)
    gdir = pdir(partition)/"graph"; gdir.mkdir(parents=True, exist_ok=True)
    dbpath = gdir/"graph.kuzu"
    for stale in gdir.glob("graph.kuzu*"):
        shutil.rmtree(stale) if stale.is_dir() else stale.unlink()
    import kuzu
    db = kuzu.Database(str(dbpath)); conn = kuzu.Connection(db)
    conn.execute("CREATE NODE TABLE Entity(id STRING PRIMARY KEY, name STRING, partition STRING)")
    conn.execute("CREATE NODE TABLE Fact(id STRING PRIMARY KEY, subject STRING, predicate STRING, object STRING, text STRING, standing STRING, seq INT64, partition STRING)")
    conn.execute("CREATE REL TABLE HAS_SUBJECT(FROM Fact TO Entity)")
    conn.execute("CREATE REL TABLE HAS_OBJECT(FROM Fact TO Entity)")
    conn.execute("CREATE REL TABLE REPLACES(FROM Fact TO Fact)")
    entities=set()
    for f in state["facts"].values():
        for name in (f["subject"], str(f["object"])): entities.add(name)
    ents=[{"id":f"{partition}:{n}","name":n,"p":partition} for n in entities]
    for k in range(0,len(ents),1000):
        conn.execute("UNWIND $rows AS r CREATE (e:Entity {id:r.id,name:r.name,partition:r.p})",{"rows":ents[k:k+1000]})
    facts=[{"id":f["fact_id"],"s":f["subject"],"pr":f["predicate"],"o":str(f["object"]),"t":f["text"],
            "st":f["standing"],"seq":f["seq"],"p":partition,
            "sid":f"{partition}:{f['subject']}","oid":f"{partition}:{f['object']}"} for f in state["facts"].values()]
    for k in range(0,len(facts),1000):
        rows=facts[k:k+1000]
        conn.execute("UNWIND $rows AS r CREATE (f:Fact {id:r.id,subject:r.s,predicate:r.pr,object:r.o,text:r.t,standing:r.st,seq:r.seq,partition:r.p})",{"rows":rows})
        conn.execute("UNWIND $rows AS r MATCH (f:Fact {id:r.id}),(e:Entity {id:r.sid}) CREATE (f)-[:HAS_SUBJECT]->(e)",{"rows":rows})
        conn.execute("UNWIND $rows AS r MATCH (f:Fact {id:r.id}),(e:Entity {id:r.oid}) CREATE (f)-[:HAS_OBJECT]->(e)",{"rows":rows})
    reps=[{"a":f["fact_id"],"b":f["successor"]} for f in state["facts"].values() if f.get("successor") and f["successor"] in state["facts"]]
    for k in range(0,len(reps),1000):
        conn.execute("UNWIND $rows AS r MATCH (a:Fact {id:r.a}),(b:Fact {id:r.b}) CREATE (b)-[:REPLACES]->(a)",{"rows":reps[k:k+1000]})
    return {"facts":len(state["facts"]),"entities":len(entities),"head_seq":state["head_seq"]}

def rebuild_all(partition):
    """Rebuild graph first, then similarity, without a shared transaction.

    Args:
        partition: Configured partition name.

    Returns:
        Dict with ``graph`` and ``similarity`` rebuild result dicts, each
        containing counts and its independently replayed ``head_seq``.

    Notes:
        Exceptions from either rebuild propagate. Graph failure prevents the
        similarity rebuild; similarity failure leaves the new graph in place.
        Concurrent appends can give the stores different heads. Neither store
        failure undoes an append already completed by the caller.
    """
    return {"graph":rebuild_graph(partition),"similarity":rebuild_similarity(partition)}

def search(partition, query, limit=10):
    """Rank nearby facts with available text/vector scores and replayed text.

    Args:
        partition: Configured partition to search; no global partition is read.
        query: Text used for token matching and optional embedding.
        limit: Integer applied as a Python slice to ranked IDs (default 10).
            Zero yields no hits; negative values have normal slice semantics,
            not validation or an unlimited-results meaning.

    Returns:
        List of dicts containing ``fact_id``, ``subject``, ``predicate``,
        ``object``, ``text``, ``standing``, ``ended_by``, ``successor``, and
        ``score`` rounded to three decimals. Results descend by unrounded
        score; ties follow score insertion order. No scoring-method flag is
        returned. Missing IDs from a stale projection are skipped after the
        limit, so fewer than ``limit`` hits can be returned.

    Raises:
        ValueError: The partition is not configured or replay cannot sort data.
        OSError: Replay cannot read the log.
        sqlite3.Error: Opening or closing an existing projection fails.
        TypeError: Query, limit, or replayed fact fields have incompatible types.

    Notes:
        If SQLite exists, up to 50 OR-matched FTS rows each contribute 1.0;
        FTS rank orders those rows but is not used as the score. Normalized
        MiniLM query/vector cosine values at least 0.25 add their cosine score.
        FTS query errors and all embedding-path exceptions are ignored.
        Model initialization may load or download files on each call.

        Replay text matching always runs, not only on store failure: each
        query token longer than two characters found as a substring in text,
        subject, or object adds 0.1 (repeated tokens count repeatedly). This
        keeps new facts discoverable without a rebuilt projection. Projection
        head freshness is not checked, so stale text/vectors can still affect
        ranking. Ended, future, expired, rejected, and proposed facts are not
        filtered. Scores are retrieval hints, not binding authority. No lock
        or projection rebuild is performed.
    """
    state = replay(partition)
    dbpath = pdir(partition)/"similarity"/"gen-0001.sqlite"
    scores={}
    if dbpath.exists():
        db=sqlite3.connect(dbpath)
        terms=[t for t in re.findall(r"[A-Za-z0-9_-]+",query.lower()) if len(t)>2]
        if terms:
            try:
                rows=db.execute("SELECT fact_id, rank FROM facts_fts WHERE facts_fts MATCH ? ORDER BY rank LIMIT 50",
                                (" OR ".join(terms),)).fetchall()
                for fid,rank in rows: scores[fid]=scores.get(fid,0)+1.0
            except sqlite3.Error: pass
        try:
            from fastembed import TextEmbedding
            import numpy as np
            model=TextEmbedding(model_name="sentence-transformers/all-MiniLM-L6-v2")
            q=np.asarray(list(model.embed([query]))[0],dtype="float32"); q=q/(np.linalg.norm(q) or 1)
            for fid,blob in db.execute("SELECT fact_id, vec FROM vectors"):
                v=np.frombuffer(blob,dtype="float32")
                cos=float(v@q)
                if cos>=0.25: scores[fid]=scores.get(fid,0)+cos
        except Exception:
            pass
        db.close()
    # Always score replayed text too: a stale or absent projection must not
    # make newly appended facts undiscoverable by lexical matching.
    ql=query.lower()
    for f in state["facts"].values():
        hits=sum(1 for w in re.findall(r"[a-z0-9_-]+",ql) if len(w)>2 and w in (f["text"]+" "+f["subject"]+" "+str(f["object"])).lower())
        if hits: scores[f["fact_id"]]=scores.get(f["fact_id"],0)+0.1*hits
    ranked=sorted(scores.items(),key=lambda kv:-kv[1])[:limit]
    out=[]
    for fid,score in ranked:
        f=state["facts"].get(fid)
        if f: out.append({**{k:f.get(k) for k in ("fact_id","subject","predicate","object","text","standing","ended_by","successor")},"score":round(score,3)})
    return out

def brief(partition, context, trigger="task_start", on=None):
    """Build an uncapped binding section plus labelled context and review lists.

    Args:
        partition: Configured destination partition.
        context: Text used to order binding facts within predicate classes
            and to search nearby facts; it never filters the binding section.
        trigger: Label echoed in the result, not a validated trigger or a
            selector for different retrieval behavior.
        on: ISO date string for eligibility and freshness; falsey means today.

    Returns:
        Dict with ``partition``, ``trigger``, ``context``, ``date``, literal
        ``status="COMPLETE"``, and ``head_seq`` keyed by each replayed partition.
        Lists are ``binding`` (all eligible binding facts), ``in_the_gap``
        (binding restrictions on noncanonical terms), ``takes_effect_later``
        (future-effective binding facts), ``awaiting_owner`` (in-force,
        nonbinding/nonrejected prohibitions and approval rules), ``verify_live``
        (binding facts beyond their configured freshness age), ``nearby``
        (search hits), and ``derived`` (always empty).

        Binding, later, awaiting, and live-verification entries contain
        ``fact_id``, subject/predicate/object/text, standing, partition,
        provenance, actor, and stated/effective/expiry dates. Gap entries
        contain fact ID, subject/predicate/object/text, partition, and
        ``provisional_terms``. Nearby entries have the ``search`` result shape.

    Raises:
        ValueError: A partition is unknown, or freshness dates cannot be parsed.
        OSError: Replay cannot read files.
        sqlite3.Error: Search cannot open or close its existing projection.
        KeyError: Replayed data lacks fields needed for selection or ordering.

    Notes:
        The destination and, when configured and distinct, global partition
        are replayed. Only globally flagged facts cross from the global source.
        Rejected facts are omitted from the exact lists. Future-effective
        binding facts enter the later list before expiry/end-date checks; other
        exact eligibility uses ``in_force``. Binding order prioritizes
        PROHIBITED, REQUIRES_APPROVAL, GOVERNED_BY, STATUS_IS, and DUE_ON, then
        context word overlap. Freshness uses observed date and thresholds of
        1 day for device, 30 for project/other or unknown classes.

        Nearby retrieval searches only the destination, excludes binding IDs
        and facts with a truthy ``ended_by``, and applies a small tail limit
        that can retain additional restrictions. It does not check standing,
        expiry, or effective dates, so a nearby hit is not an eligible ruling.
        ``COMPLETE`` is returned even when replay reported damaged lines;
        damage diagnostics are not included. Reads are unlocked and search
        replays again, so this is not a consistent cross-partition snapshot or
        a historical as-of reconstruction. Nothing enforces a send/approval
        workflow, and no facts or projections are changed by this method.
    """
    on = on or date.today().isoformat()
    states=[replay(partition)]
    if GLOBAL_PARTITION and partition!=GLOBAL_PARTITION and GLOBAL_PARTITION in PARTITIONS:
        states.append(replay(GLOBAL_PARTITION))
    binding, gap, awaiting, later, verify, nearby = [], [], [], [], [], []
    for st in states:
        is_global_src = GLOBAL_PARTITION and st["partition"]==GLOBAL_PARTITION and partition!=GLOBAL_PARTITION
        for f in st["facts"].values():
            if is_global_src and not f.get("global"): continue
            if f["standing"]=="rejected": continue
            entry={k:f.get(k) for k in ("fact_id","subject","predicate","object","text","standing","partition","provenance","actor","stated_at","effective_at","expires_at")}
            if f.get("effective_at") and f["effective_at"]>on and f["standing"]=="binding":
                later.append(entry); continue
            if not in_force(f,on): continue
            if f["standing"]=="binding":
                binding.append(entry)
                fc=f.get("freshness_class")
                if fc and f.get("observed_at"):
                    age=(date.fromisoformat(on)-date.fromisoformat(f["observed_at"][:10])).days
                    if age>FRESH_DAYS.get(fc,30): verify.append(entry)
            elif f["predicate"] in ("PROHIBITED","REQUIRES_APPROVAL"):
                awaiting.append(entry)
        gap += [{k:f.get(k) for k in ("fact_id","subject","predicate","object","text","partition","provisional_terms")}
                for f in gap_list(st,on) if not is_global_src or f.get("global")]
    order={"PROHIBITED":0,"REQUIRES_APPROVAL":1,"GOVERNED_BY":2,"STATUS_IS":3,"DUE_ON":4}
    binding.sort(key=lambda f:(order.get(f["predicate"],9),))
    # relevance: context match first within class is kept simple; floor never cut
    ctx=set(re.findall(r"[a-z0-9_-]+",context.lower()))
    def rel(f):
        """Return negative context overlap so more relevant facts sort first."""
        return -len(ctx & set(re.findall(r"[a-z0-9_-]+",(f["text"]+" "+f["subject"]).lower())))
    binding.sort(key=lambda f:(order.get(f["predicate"],9), rel(f)))
    for hit in search(partition,context,limit=10):
        if hit["fact_id"] not in {b["fact_id"] for b in binding} and not hit.get("ended_by"):
            nearby.append(hit)
        if len(nearby)>=3 and hit["predicate"] not in ("PROHIBITED","REQUIRES_APPROVAL"): break
    return {"partition":partition,"trigger":trigger,"context":context,"date":on,"status":"COMPLETE",
            "head_seq":{st["partition"]:st["head_seq"] for st in states},
            "binding":binding,"in_the_gap":gap,"takes_effect_later":later,"awaiting_owner":awaiting,
            "derived":[],"verify_live":verify,"nearby":nearby[:max(3,len([n for n in nearby if n['predicate'] in ('PROHIBITED','REQUIRES_APPROVAL')]))]}

def backup(dest=None):
    """Archive configured partition logs and a diagnostic manifest.

    Args:
        dest: Path-like archive destination. A falsey value selects a local
            timestamped ``.tar.gz`` under ``ROOT/backup``. A custom parent
            directory must already exist.

    Returns:
        Dict with ``backup`` (destination string) and ``manifest``. The manifest
        has ``created_at`` and ``partitions`` keyed by configured name, each
        with valid ``head_seq`` (zero if empty), valid ``records`` count, and
        ``damaged`` line diagnostics.

    Raises:
        OSError: Layout, log reads, archive creation, or file copies fail.
        tarfile.TarError: Archive writing fails.

    Notes:
        Only ``*.jsonl`` under each partition's log directory and the generated
        ``manifest.json`` are archived. Configuration, lock/rejection files,
        derived stores, and other operational files are excluded. Damaged
        segments are copied as-is, not repaired or refused. There is no lock:
        manifest counts and archived bytes can differ under concurrent writes
        or redaction. Opening the destination overwrites an existing archive,
        including a same-second default-name collision. Failures can leave a
        partial archive; no fsync or remote copy is performed. Existing backups
        are not altered by later redaction.
    """
    ensure_layout()
    stamp=datetime.now().strftime("%Y%m%d-%H%M%S")
    dest=Path(dest) if dest else ROOT/"backup"/f"institutional-memory-logs-{stamp}.tar.gz"
    manifest={"created_at":now_iso(),"partitions":{}}
    with tarfile.open(dest,"w:gz") as tar:
        for p in PARTITIONS:
            records,damaged=read_records(p)
            manifest["partitions"][p]={"head_seq":records[-1]["seq"] if records else 0,"records":len(records),"damaged":damaged}
            for seg in sorted((pdir(p)/"log").glob("*.jsonl")):
                tar.add(seg, arcname=f"{p}/log/{seg.name}")
        info=tarfile.TarInfo("manifest.json"); data=json.dumps(manifest,indent=1).encode()
        info.size=len(data)
        import io; tar.addfile(info, io.BytesIO(data))
    return {"backup":str(dest),"manifest":manifest}

def restore(archive, target):
    """Extract an archive, then check payload checksums in configured logs.

    Args:
        archive: Path-like tar archive readable by ``tarfile.open``.
        target: Path-like extraction directory; created if absent. Prefer an
            empty directory because existing files are not cleared and may be
            overwritten or included in the subsequent counts.

    Returns:
        Dict mapping each currently configured partition name to its count of
        nonblank extracted log lines, or zero when its log directory is absent.
        These are record counts, not sequence heads. Unconfigured archive
        partitions can be extracted but are not counted or verified.

    Raises:
        OSError: Target creation, extraction, or log reads fail.
        tarfile.TarError: The archive is unreadable or a data-filter check fails.
        json.JSONDecodeError: A nonblank extracted line is not valid JSON.
        KeyError: A record lacks payload or checksum fields.
        AssertionError: A payload checksum differs, unless Python assertions
            are disabled (for example, with ``-O``).

    Notes:
        Extraction uses tarfile's ``data`` filter, not an application-specific
        member allowlist. It occurs before verification and is not rolled back
        if extraction or verification fails. Only payload SHA-256 is checked:
        lengths, sequence order/continuity, schemas, signatures, and manifest
        agreement are not checked. Manifest contents are not read. No lock,
        live ``ROOT`` switch, configuration load, or projection rebuild occurs;
        callers must select the restored root and rebuild separately.
    """
    target=Path(target); target.mkdir(parents=True,exist_ok=True)
    with tarfile.open(archive) as tar: tar.extractall(target, filter="data")
    result={}
    for p in PARTITIONS:
        logdir=target/p/"log"
        n=0
        if logdir.exists():
            for seg in logdir.glob("*.jsonl"):
                for line in seg.read_text().splitlines():
                    if line.strip():
                        rec=json.loads(line); raw=json.dumps(rec["payload"],sort_keys=True,separators=(",",":")).encode()
                        assert rec["checksum"]==_checksum(raw), f"checksum fail {p}"
                        n+=1
        result[p]=n
    return result

def redact(partition, fact_id, reason, ordered_by):
    """Replace records carrying a fact ID with tombstones, then rebuild stores.

    Args:
        partition: Configured partition whose log files will be rewritten.
        fact_id: ID present in replay's facts mapping. Every event whose nested
            payload ``fact_id`` equals it is replaced, regardless of event type.
        reason: Value retained in each tombstone and the result; not gated for
            sensitive content or otherwise validated.
        ordered_by: Caller-supplied label that must equal configured
            ``OWNER_ACTOR``. This equality check is not authentication.

    Returns:
        Dict with ``fact_id``, ``content_hash``, and ``reason`` after both
        projection rebuilds succeed. Hash is SHA-256 of the last replaced
        event's sorted-key JSON, distinct from the compact-envelope checksum.

    Raises:
        ValueError: The owner label does not match, the fact is absent, or the
            partition is unknown.
        OSError: Reading or rewriting a segment, or rebuilding a store, fails.
        json.JSONDecodeError: Any segment line cannot be decoded during rewrite.
        KeyError: A record lacks fields used to construct its tombstone.
        ImportError: A required graph rebuild dependency is unavailable.

    Notes:
        Tombstones preserve sequence, event ID, request ID, batch metadata,
        and recorded time, with schema version 1, Redaction type, configured
        actor/writer, fixed redaction provenance, and payload containing the
        ID, removed flag, reason, and content hash. Envelope length and checksum
        are recalculated. Replay does not restore tombstoned facts.

        This is an explicit exception to append-only history. All segments are
        rewritten directly, even those with no match; no advisory lock, atomic
        swap, fsync, or transaction protects the operation. Blank or damaged
        lines can fail rewriting even though initial replay skipped them.
        Failure can leave some segments redacted and others untouched. Rebuild
        failure occurs after physical rewrites and does not restore removed
        content; old or partial projections can remain. Related events naming
        ``target``, subject/object terms, other partitions, backups, and external
        copies are not scrubbed. Callers must coordinate concurrent access and
        remove those copies separately; this is not secure filesystem erasure.
    """
    if ordered_by!=OWNER_ACTOR: raise ValueError("only the owner may order removal")
    state=replay(partition)
    if fact_id not in state["facts"]: raise ValueError("fact not found")
    removed_hash=None
    for seg in sorted((pdir(partition)/"log").glob("*.jsonl")):
        lines=[]
        for line in seg.read_text().splitlines():
            rec=json.loads(line); ev=rec["payload"]
            if ev.get("payload",{}).get("fact_id")==fact_id:
                removed_hash=_checksum(json.dumps(ev,sort_keys=True).encode())
                ev={"seq":ev["seq"],"event_id":ev["event_id"],"request_id":ev["request_id"],"batch_id":ev.get("batch_id"),
                    "batch_size":ev.get("batch_size"),"schema_version":1,"type":"Redaction","partition":partition,
                    "recorded_at":ev["recorded_at"],"actor":OWNER_ACTOR,"writer":AGGREGATOR,
                    "provenance":{"source":"redaction order"},
                    "payload":{"fact_id":fact_id,"removed":True,"reason":reason,"content_hash":removed_hash}}
                raw=json.dumps(ev,sort_keys=True,separators=(",",":")).encode()
                line=json.dumps({"seq":ev["seq"],"len":len(raw),"checksum":_checksum(raw),"payload":ev})
            lines.append(line)
        seg.write_text("\n".join(lines)+"\n")
    rebuild_all(partition)
    return {"fact_id":fact_id,"content_hash":removed_hash,"reason":reason}
