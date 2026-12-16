# institutional-memory

Durable memory for an agent team. Typed facts with provenance, in
partition walls, in an append-only log. Before work starts, an agent
gets a brief: binding rules first, proposed facts labelled and
non-binding. A correction supersedes an old fact. History is never
edited. The record does not compress when a conversation compresses.

Design and decisions: `docs/DESIGN.md`. Taxonomy and term
registry: `TAXONOMY.md`. Seat stores and sync: `SYNC.md`.

## Architecture

Each agent seat owns its own store. One aggregation unions the seat
stores with provenance. Partitions are walls between projects:
one project's facts do not leak into another project's brief.
Global standing rules live once, in the global partition.
Only facts flagged global cross into other briefs.

![Three agent seats each hold their own store; arrows with provenance tags union into one central aggregation, which feeds three walled partitions whose facts do not cross the walls.](docs/images/architecture.png)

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

One taxonomy serves every seat. A fact has one partition, one
predicate from a closed set of fifteen, one standing
(`binding`, `proposed`, or `rejected`), a source, and a date or
an explicit unknown date. The closed predicate set is the point:
a `PROHIBITED` fact surfaces in every brief with certainty, not
by similarity score. The gate refuses any predicate outside the
set, and no fact is forced into a stronger class than its text
states. `RELATED_TO` is the honest class for recorded history.
Entity types, classification rules, and each predicate with its
why and why-not are in `TAXONOMY.md`.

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

![A fact card with subject, predicate, and object fields, its predicate chosen from a closed row of labelled slots; binding and proposed standing badges; below, a term moves from provisional through active to canonical across two gates, with a gap list tag on the provisional stage.](docs/images/taxonomy-registry.png)

```sh
bin/im weekly-review --partition main
bin/im digest --partition main
bin/im promote --partition main --term <term>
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

The parts above serve four journeys. Each journey is what
using the system looks like, step by step, for the person
and for the agent seat.

### Journey: starting a task

1. The person gives the agent a task.
2. The agent pulls the brief. The `task_start` trigger fires.
3. Binding facts surface first: prohibitions, governing
   rules, and due dates.
4. The agent works inside those rules.
5. A new fact goes to the seat outbox as `proposed`.

![Five numbered steps: a person hands an agent a task card; the agent pulls a brief from its store; prohibited, governed-by, and due-on fact cards surface; the agent works inside a boundary with those cards pinned above the desk; a new proposed card goes into the outbox tray.](docs/images/journey-task-start.png)

### Journey: before a send

1. The agent drafts a message.
2. The `send_or_draft` trigger fires before the send.
3. Approval and prohibition facts surface.
4. The agent stops and asks the person. This step is the
   point of the journey.
5. The person approves. The message goes out.

![Five numbered steps: an agent drafts a message; a before-send gate lights up; approval and prohibition fact cards surface; in an amber panel the agent stops with hand raised and asks the person; the person approves and the message goes out through the open gate.](docs/images/journey-before-send.png)

### Journey: a correction

1. The person corrects a fact.
2. The old engram is marked superseded. It is never edited.
   It stays readable.
3. The new engram is appended with its provenance.
4. The next brief shows the new fact.
5. Every seat receives it on sync.

![Five numbered steps: a person points at a fact card to correct it; the old card stays readable in the ledger with a superseded tag; a new fact card with a provenance tag is appended below it; the next brief carries the new card on top; three seat stores each receive the same card.](docs/images/journey-correction.png)

### Journey: a new seat joins

1. A new machine or agent seat arrives.
2. Its store is seeded from the aggregation.
3. The instruction block is placed in its instruction file.
4. Its first brief returns the same binding facts as every
   other seat.
5. It records to its outbox and syncs back.

![Five numbered steps: a new empty desk and store; fact cards pour from the aggregation into the new store; an instruction sheet is pinned above the desk; the new agent pulls a brief with the same binding cards; it records a card to its outbox and syncs back.](docs/images/journey-new-seat.png)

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

## Seat stores and the sync loop

Each seat records new facts in its own store outbox, one JSON line
per fact. The aggregation pulls every seat outbox on every
machine, unions facts with seat and machine provenance, and
redistributes the logs to every seat store. Nothing is
overwritten. Standing never rises in sync. No seat drifts after
a sync. Full detail: `SYNC.md`.

![A circular loop: seat outboxes feed an aggregation that unions facts, the aggregated logs redistribute to every seat store, and nothing is overwritten.](docs/images/sync-loop.png)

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
WSL. Native Windows seat stores sync as plain files; run the
aggregation on a POSIX machine. Kuzu is pinned and archived
upstream. The log allows a later exit by replay.

## License

MIT. See `LICENSE`.
