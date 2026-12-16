import argparse, hashlib, json, sys
from pathlib import Path
from . import core
from .core import (Owner, replay, brief, search, rebuild_all, backup, restore, redact,
                   PARTITIONS, GLOBAL_PARTITION, OWNER_ACTOR, AGGREGATOR, now_iso)

def fact_event(args, standing=None):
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
    ap=argparse.ArgumentParser(prog="im",description="Institutional memory. Log is truth; stores rebuild by replay.")
    sub=ap.add_subparsers(dest="cmd",required=True)
    def P(name,**kw):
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
        # append new fact first to learn its id, then supersede in same batch is not possible
        # without preassigned id; preassign deterministically from request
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
        for f in st["facts"].values():
            if part==GLOBAL_PARTITION and not f.get("global"): continue
            rows.append({k:f.get(k) for k in ("fact_id","subject","predicate","object","text","standing","ended_by","successor","global")})
        out=core.pdir(part)/"rendered"/"neo4j-projection.jsonl"
        out.write_text("\n".join(json.dumps(r) for r in rows)+"\n")
        print(json.dumps({"file":str(out),"rows":len(rows),"note":"export only; external stores untouched"})); return
    if args.cmd=="redact":
        print(json.dumps(redact(part,args.fact_id,args.reason,args.ordered_by))); return
    if args.cmd=="ingest-file":
        data=Path(args.file).read_bytes()
        ev={"type":"Artifact","actor":AGGREGATOR,"provenance":{"source":args.source or args.file},
            "payload":{"title":Path(args.file).name,"sha256":hashlib.sha256(data).hexdigest(),"bytes":len(data)}}
        print(json.dumps(owner.append(part,[ev]))); return

if __name__=="__main__":
    main()
