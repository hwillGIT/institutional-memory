"""Promotion pipeline: provisional terms are searchable at once.
A term becomes canonical only after promotion.
Thresholds: provisional to active needs 3 distinct sessions
(calendar days) over at least 2 weeks. Active to canonical needs
6 months active plus an adversarial review pass.
Terms in the gap list take the weekly fast track for owner approval."""
import uuid
from datetime import date
from .core import Owner, replay, gap_list, pdir, now_iso

def _days(a,b): return (date.fromisoformat(b)-date.fromisoformat(a)).days

def candidates(partition, today=None):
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
    today=today or date.today().isoformat()
    c=candidates(partition,today); owner=Owner(); moves=[]
    kinds={t["term"]:t.get("kind") for t in replay(partition)["terms"].values()}
    def move(term, to, tier, window, source):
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
    text=digest(partition,moves=moves,deferred=deferred,fast_track=c["fast_track"])
    out=pdir(partition)/"rendered"/f"digest-{today}.md"; out.write_text(text)
    queue=pdir(partition)/"review-queue.md"; queue.write_text(text)
    return {"moves":moves,"deferred":deferred,"fast_track":c["fast_track"],"digest":str(out)}

def digest(partition, moves=None, deferred=None, fast_track=None):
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
