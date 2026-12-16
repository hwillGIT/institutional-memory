"""Institutional memory core: append-only log is truth; stores rebuild by replay."""
import hashlib, json, os, re, sqlite3, fcntl, shutil, tarfile, uuid
from datetime import datetime, timezone, date, timedelta
from pathlib import Path

ROOT = Path(os.environ.get("IM_ROOT", Path.cwd() / "institutional-memory-data"))


def _config():
    """Config from $IM_ROOT/im.config.json, with environment overrides.

    Keys: partitions (list), global_partition, restricted_partitions (list),
    owner_actor, aggregator. Environment: IM_PARTITIONS (comma list),
    IM_GLOBAL_PARTITION, IM_RESTRICTED_PARTITIONS (comma list),
    IM_OWNER_ACTOR, IM_AGGREGATOR.
    """
    cfg = {}
    path = ROOT / "im.config.json"
    if path.exists():
        cfg = json.loads(path.read_text())
    def env_list(name, key, default):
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
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")

def pdir(partition):
    if partition not in PARTITIONS: raise ValueError(f"unknown partition {partition}")
    return ROOT / partition

def ensure_layout():
    for p in PARTITIONS:
        for sub in ("log","graph","similarity","rendered"):
            (pdir(p)/sub).mkdir(parents=True, exist_ok=True)
    (ROOT/"ops").mkdir(parents=True, exist_ok=True)
    (ROOT/"backup").mkdir(parents=True, exist_ok=True)

def _checksum(payload_bytes):
    return hashlib.sha256(payload_bytes).hexdigest()

def segment_path(partition, when=None):
    d = (when or date.today()).isoformat()
    return pdir(partition)/"log"/f"{d}.001.jsonl"

def read_records(partition):
    """Return (records, damaged) where records are verified payloads in sequence order."""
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
    """Fold one event into a term registry dict {term: {status, kind}}.

    A fact registers its terms (or subject and object) as provisional.
    A VocabularyChange sets status and, when present, kind. Only a
    term that is canonical and marked kind="predicate" is a
    canonical predicate. A canonical entity term never is.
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
    """Rebuild the term registry from log records alone. No side file."""
    terms = {}
    for ev in records: _fold_term_event(terms, ev)
    return terms

def canonical_predicates(records=None, terms=None):
    """Canonical predicate set: the seed set plus every registry term
    that replay shows canonical with kind="predicate"."""
    if terms is None: terms = term_registry(records or [])
    return set(PREDICATES) | {name for name, term in terms.items()
        if term.get("status") == "canonical" and term.get("kind") == "predicate"}

def gate(partition, event, terms=None):
    """Refuse before append. Returns reason or None.

    terms is the registry folded from the partition log plus any
    earlier events in the same batch, so a VocabularyChange earlier
    in a batch counts for facts later in that batch. When terms is
    not given and the predicate is outside the seed set, the log is
    read here.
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
    """One appender: OS file lock per partition, fsync before acknowledge."""
    def __enter__(self): return self
    def __exit__(self,*a): pass
    def append(self, partition, events, writer=None):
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
            # for facts later in the batch. The batch still commits
            # whole or not at all; a refusal writes none of it.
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
    """Fold the log into current state. Decisions are read, never recomputed."""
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
    on = on or date.today().isoformat()
    if fact.get("effective_at") and fact["effective_at"] > on: return False
    if fact.get("expires_at") and fact["expires_at"] < on: return False
    if fact.get("ended_at") and fact["ended_at"] <= on: return False
    return True

def gap_list(state, on=None):
    out=[]
    for f in state["facts"].values():
        if f["predicate"] in ("PROHIBITED","REQUIRES_APPROVAL") and f["standing"]=="binding" and in_force(f,on):
            prov=[t for t in (f.get("terms") or [f["subject"],f["object"]])
                  if state["terms"].get(t,{}).get("status")!="canonical"]
            if prov: out.append({**f,"provisional_terms":prov})
    return out

# ---------- derived stores ----------
def rebuild_similarity(partition, embed=True):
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
    return {"graph":rebuild_graph(partition),"similarity":rebuild_similarity(partition)}

def search(partition, query, limit=10):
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
    # lexical fallback over replay state (labelled by caller via similarity flag)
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
    def rel(f): return -len(ctx & set(re.findall(r"[a-z0-9_-]+",(f["text"]+" "+f["subject"]).lower())))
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
    """The owner alone may order physical removal; a tombstone keeps id, reason, hash."""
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
