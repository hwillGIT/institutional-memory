# institutional-memory

Durable memory for an agent team. Typed facts with provenance, in
partition walls, in an append-only log. Before work starts, an agent
gets a brief: binding rules first, proposed facts labelled and
non-binding. A correction supersedes an old fact. History is never
edited. The record does not compress when a conversation compresses.

Design and decisions: `docs/DESIGN.md`. Taxonomy and term
registry: `TAXONOMY.md`. Agent stores and sync: `SYNC.md`.

## Architecture

Each agent keeps its own store. One aggregation unions the agent
stores with provenance. Partitions are walls between projects:
one project's facts do not leak into another project's brief.
Global standing rules live once, in the global partition.
Only facts flagged global cross into other briefs.

![Three agents each hold their own store; arrows with provenance tags union into one central aggregation, which feeds three walled partitions whose facts do not cross the walls.](docs/images/architecture.png)

## The log is the truth

Each partition holds one append-only log. The log is the truth.
A Kuzu graph projection and a SQLite similarity store derive from
it. Derived stores rebuild by replaying the log. Only the log must
survive. The rest can be rebuilt.

![One central log labelled as truth, with a graph store and a similarity store derived from it and rebuilt by replay; a new entry supersedes an old entry, which stays visible and is never edited.](docs/images/append-only-log.png)

Kuzu is pinned at 0.11.3. Upstream archived Kuzu on 2025-10-10.
No upstream fixes come. The log allows a later exit by replay.
Why keep it: the graph is derived, so the pin risks a rebuild,
not the record. Why not replace it now: a replacement must pass
the same checks first, and the log makes that a replay, not a
migration.

## Taxonomy and the term registry

One taxonomy serves every person and agent. A fact has one partition, one
predicate, one standing (`binding`, `proposed`, or `rejected`),
a source, and a date or an explicit unknown date. The fifteen
predicates are the seed set, MECE at seed time: mutually
exclusive, each with a why-not against its nearest neighbour,
and collectively exhaustive only with `RELATED_TO` as the
honest remainder. MECE is a property at a point in time, not
a frozen list. Interactions, decisions, and activities keep
producing new kinds of relationships, so the set evolves.
A new relationship is captured at once under `RELATED_TO` and
enters the registry as a provisional term on the gap list;
writing is never blocked. Promotion is the MECE check: no
overlap with an existing predicate, a coverage gain over
`RELATED_TO`, and trigger value in a brief or gate decision.
A promotion expands the canonical set as a log event, so
every agent replays to the same set. At any moment the
canonical set is exact: a `PROHIBITED` fact surfaces in every
brief with certainty, not by similarity score, and the gate
refuses any predicate outside the canonical set of that
moment. The gate reads that set from registry replay: the
seed fifteen plus each term marked `kind="predicate"` and
promoted to canonical in the log. A canonical entity term
never passes as a predicate. Rollback demotes the term to
provisional and records the promotion it undoes; replay
then removes it from the set, and facts already recorded
stay readable. No fact is forced into a stronger class
than its text states. The `RELATED_TO` share is the health measure: rising
means the set falls behind the work. Entity types,
classification rules, and each predicate with its why and
why-not are in `TAXONOMY.md`.

The registry is the record of terms and their standing. Seed
terms are canonical by approval. A new term enters the registry
as provisional: searchable at once, but it fires no trigger
until promotion, so meaning is not fixed by one statement. The
gap list covers the wait — every brief carries binding
prohibitions and approval rules that use provisional terms, so
a new prohibition still warns. Promotion is earned, not timed
by hand alone: provisional to active needs use in three distinct
sessions over at least two weeks; active to canonical needs six
months active plus an adversarial review pass. Terms on the gap
list take a fast track to owner approval in the weekly review.
Every registry change is a `VocabularyChange` event in the log
with a rollback id and window, so the registry rebuilds by
replay like everything else. There is no side file to drift.

![A fact card with subject, predicate, and object fields, its predicate chosen from the canonical row of labelled slots; binding and proposed standing badges; below, a term moves from provisional through active to canonical across two gates, with a gap list tag on the provisional stage.](docs/images/taxonomy-registry.png)

![The seed predicate row; new relationship cards from a meeting, a decision, and a handoff gather in a full RELATED_TO pool with a provisional tag; a MECE check gate tests no overlap, coverage gain, and trigger value; the canonical row gains a new relationship slot and the RELATED_TO pool is visibly smaller.](docs/images/taxonomy-evolution.png)

```sh
bin/im weekly-review --partition main
bin/im digest --partition main
bin/im promote --partition main --term <term>
bin/im promote --partition main --term <TERM> --kind predicate
```

## Engrams and proactive predicates

An engram is one durable fact trace. It is a typed fact with
its provenance, written once into the log. A correction
supersedes it. It is never edited. The conversation can
compress and fade. The engram stays whole, with its source.

Proactive predicates fire retrieval before the agent asks.
A canonical predicate is bound to a trigger moment. The
trigger declares retrieval. It never declares an action.
The trigger moments are `task_start`, `send_or_draft`,
`person_named`, and `context_restore`. Every trigger returns
the binding floor: prohibitions and approval rules. It also
returns the predicates matched to that moment. A provisional
term fires no trigger until promotion. The gap list covers
the wait, so a new prohibition still warns.

```sh
bin/im brief --partition main --trigger send_or_draft \
  --context "draft a reply to a named person"
```

![A conversation compresses into a thin faded strip while an engram fact card with a provenance tag stays intact; below, four trigger gates pull prohibited, governed-by, and due-on fact cards into a brief automatically, with no request step in between.](docs/images/engram-proactive-predicates.png)

The honest limit: no harness hook forces a trigger to fire.
The agent or its harness pulls the brief at those moments.
The predicates decide what the brief must carry. They do not
make the call by themselves.

## User journeys

The parts above serve four journeys. Each journey is
organizational work — a meeting, a commitment, a changed
decision, a new team member — and what the memory does in it,
step by step, for people and for agents.

### Journey: a meeting decision

1. A team meets. The work is discussed.
2. A decision is made, with an owner and a due date:
   `DECIDED_BY`, `OWNED_BY`, `DUE_ON`.
3. The agent records the decision as facts. The meeting is
   the provenance.
4. Next week, a different person or agent starts related
   work. The brief surfaces the decision, the owner, and
   the date before work begins.
5. Nobody re-litigates the decision. The record carries it.

![Five numbered steps: a team meets around a table; decided-by, owned-by, and due-on fact cards rise from the meeting; an agent records them with a meeting provenance tag; next week a brief surfaces the decision cards; two people work under the pinned cards, no re-litigation.](docs/images/journey-meeting-decision.png)

### Journey: before a commitment goes out

1. An agent drafts a client email or a proposal.
2. The before-send check fires.
3. Approval and prohibition facts surface: the approval
   policy, a prior commitment.
4. The agent stops and asks the responsible person. This
   step is the point of the journey.
5. The person approves. The commitment goes out. The send
   is recorded.

![Five numbered steps: an agent drafts a message; a before-send gate lights up; requires-approval and prohibited fact cards surface; in an amber panel the agent stops with hand raised and asks the responsible person; approved, sent, and recorded badges close the journey.](docs/images/journey-before-commitment.png)

### Journey: a decision changes

1. Leadership reverses an earlier decision in a meeting.
2. The old fact is superseded. It is never edited. It stays
   readable.
3. The new fact is appended with its provenance.
4. The next brief for anyone on the project carries the new
   decision.
5. Every team member and agent sees the same current
   decision.

![Five numbered steps: a leadership meeting reverses a decision; the old fact card stays readable in the ledger under a supersession arrow with a superseded tag; a new fact card with provenance is appended below it; a brief carries the new card; five team members and agents each hold the same decision card.](docs/images/journey-decision-changes.png)

### Journey: a new team member joins

1. A new team member or agent joins the project. They
   arrive with no history.
2. Their first brief carries the project's binding
   decisions, owners, deadlines, and prohibitions.
3. They work inside them from day one.
4. Their own recorded activities join the shared memory.
5. The team brief includes their facts. The memory grows
   with the team.

![Five numbered steps: a new member arrives at an empty desk; a brief with a binding section is handed over; the new member works on day one under pinned fact cards; recorded cards move from an outbox into shared memory; the team shares one team brief around a table.](docs/images/journey-new-member.png)

The honest limit stands in every journey: no harness hook
forces a trigger to fire. The agent or its harness pulls
the brief at those moments.

## Install

Needs Python 3.11 or later, on Linux, macOS, or WSL.

```sh
git clone https://github.com/hwillGIT/institutional-memory.git
cd institutional-memory
python3 -m venv .venv
.venv/bin/pip install -e .
export IM_ROOT="$PWD/institutional-memory-data"
mkdir -p "$IM_ROOT"
cp im.config.example.json "$IM_ROOT/im.config.json"
bin/im init
bin/im health
bin/im verify
```

`bin/im` uses `python3` unless `IM_PYTHON` names another Python:

```sh
export IM_PYTHON="$PWD/.venv/bin/python"
```

Name your partitions in `$IM_ROOT/im.config.json`: the partition
list, the global partition, any restricted partitions, the owner
actor, and the aggregator name. Environment variables override the
file: `IM_PARTITIONS`, `IM_GLOBAL_PARTITION`,
`IM_RESTRICTED_PARTITIONS`, `IM_OWNER_ACTOR`, `IM_AGGREGATOR`.

## Seed

Seed facts are JSON Lines: one fact per line, with partition,
subject, predicate, object, text, and source. Invented examples
are in `examples/seed.jsonl`.

```sh
bin/im ingest-seed --file examples/seed.jsonl
bin/im health
```

Facts enter as proposed unless the seed says binding and the actor
is the owner. The gate runs on every fact.

## The brief at task start

Get a brief before work starts, and before any send or draft.
The brief lists binding rules first. It then lists the gap list,
later rules, and awaiting items. It ends with nearby facts found
by search. Proposed facts are labelled. They do not bind.

```sh
bin/im brief --partition main --context "draft a reply to a named person"
```

Each brief states its status near the top. `COMPLETE` means every
binding rule is shown. Do not send on any other status.

![An agent receives one brief document with binding rules first and proposed facts labelled non-binding below, while a gate refuses incoming fact cards that carry no source.](docs/images/brief.png)

## Record

Record activity in the turn it happens: decisions, status changes,
and promises.

```sh
bin/im record-activity --partition main \
  --title "Task closed" \
  --text "What was decided, changed, or promised." \
  --source "session record, stated date"
```

A fact names a subject, a predicate, and an object. A fact also
names its source and who stated it. No source, no fact. The gate
refuses it. Credential-shaped content is refused. A restricted
partition refuses restricted content, fail closed.

```sh
bin/im record-fact --partition main \
  --subject "public-copy" --predicate PROHIBITED \
  --object "unreviewed-claims" \
  --text "Public copy must not state a claim the record does not support." \
  --actor owner --source "owner ruling, stated date"
```

Facts from the owner's own words can bind at once. Facts from
agents or outside content stay proposed. Proposed facts show as
awaiting the owner. They do not bind.

## Search

```sh
bin/im search --partition main --query "release notes owner"
```

Search uses full text and MiniLM similarity together.
A near fact is not a binding fact. Each result is labelled with
its standing, and ended facts name their successor.

## Correct or end a fact

A correction writes a new fact and supersedes the old one.
Both events commit together, or neither commits.

```sh
bin/im supersede --partition main --fact-id <old-fact-id> \
  --object "<new object>" --text "<new plain text>" \
  --source "owner correction, stated date"
bin/im retire --partition main --fact-id <fact-id> \
  --source "owner ruling, stated date"
```

Use `retire` when a fact ends with no replacement.
Ended facts stay in the log as history.
Briefs return facts in force by default.

## Agent stores and the sync loop

Each agent records new facts in its own store outbox, one JSON line
per fact. The aggregation pulls every agent outbox on every
machine, unions facts with agent and machine provenance, and
redistributes the logs to every agent store. Nothing is
overwritten. Standing never rises in sync. No agent drifts after
a sync. Full detail: `SYNC.md`.

![A circular loop: agent outboxes feed an aggregation that unions facts, the aggregated logs redistribute to every agent store, and nothing is overwritten.](docs/images/sync-loop.png)

```sh
cp sync.config.example.json sync.config.json
# Edit sync.config.json: your machines, commands, and paths.
python3 bin/sync-seats.py
```

## Promotion and the weekly review

New terms start provisional. Provisional terms are searchable at
once. They fire no trigger until promotion. This lag is intended.
The gap list covers the wait: each brief carries binding
prohibitions and approval rules that use provisional terms.

```sh
bin/im weekly-review --partition main
bin/im digest --partition main
bin/im promote --partition main --term <term>
```

The digest lists decisions needed, what moved, and health counts.
Nothing in a digest binds by default.

## Backup and restore

```sh
bin/im backup
bin/im restore --archive <backup-path> --target <empty-folder>
bin/im verify
bin/im health
```

Backup copies the partition logs with a manifest. Restore checks
checksums and rebuilds derived stores by replay. Keep a second
copy on another machine. The sync script refreshes one for you.

## Redaction

```sh
bin/im redact --partition main --fact-id <fact-id> \
  --reason "<reason>" --ordered-by owner
```

Redaction removes content that should not have entered.
Only the owner orders it. A tombstone keeps the id, the reason,
and a hash. The same removal must run on backups you keep.

## Tests

```sh
.venv/bin/python -m unittest discover -s tests -v
```

Tests run on temporary partitions: init, seed, brief, search,
record, supersede, retire, gates, backup/restore, and verify.

## Limits, stated plainly

Capture covers what agents call the CLI for. No harness hook
forces capture before context compression or before every send.
So an act can happen with no record at all. Similarity can miss a
fact, and can return near misses. The exact path, not similarity,
decides what binds. The file lock is POSIX: Linux, macOS, and
WSL. Native Windows agent stores sync as plain files; run the
aggregation on a POSIX machine. Kuzu is pinned and archived
upstream. The log allows a later exit by replay.

## License

MIT. See `LICENSE`.
