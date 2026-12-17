# institutional-memory

A team makes a decision in a meeting. Three weeks later, a
different person starts the work and asks the same question
again. This system exists to stop that.

It keeps durable memory for a team of people and agents. The
memory is built on relationships, because relationships are
where the work lives. A list of people, decisions, and
documents does nothing on its own. What matters is who decided,
who owns the work, what is due, and what needs approval first.
So each fact is typed by its relationship, and each one carries
its provenance: who stated it, and where. Facts sit behind partition walls, one wall per
project, in a log that only grows. Before work starts, an agent
gets a brief. Binding rules come first. Proposed facts are
labelled, and they do not bind. When a fact changes, a
correction supersedes it. History is retained except for
owner-ordered redaction. The record does not compress when a
conversation compresses.

Design and decisions: [design notes](docs/DESIGN.md). Taxonomy and term
registry: [taxonomy](TAXONOMY.md). Agent stores and sync: [sync guide](SYNC.md).
For callable signatures, data shapes, and runnable fictional examples, use
the [API reference](docs/API.md). Changes follow the
[documentation standard](docs/DOCUMENTATION.md) and
[contributor guide](CONTRIBUTING.md).

## Architecture

Each agent keeps its own store, and one aggregation unions those
stores with provenance attached. Partitions are walls between
projects, so one project's facts do not leak into another
project's brief. Standing rules that bind everywhere live once,
in the global partition. Only facts flagged global cross into
other briefs.

![Three agents each hold their own store; arrows with provenance tags union into one central aggregation, which feeds three walled partitions whose facts do not cross the walls.](docs/images/architecture.png)

## The log is the truth

Each partition holds one append-only log, and the log is the
truth. A Kuzu graph projection and a SQLite similarity store
derive from it. Both rebuild by replaying the log, so only the
log must survive. The rest can be rebuilt.

![One central log labelled as truth, with a graph store and a similarity store derived from it and rebuilt by replay; a new entry supersedes an old entry, which stays visible and is never edited.](docs/images/append-only-log.png)

Kuzu is pinned at 0.11.3. Upstream archived Kuzu on 2025-10-10,
so no upstream fixes come. The log allows a later exit by
replay. Why keep it? The graph is derived, so the pin risks a
rebuild, not the record. Why not replace it? A replacement must
pass the same checks first, and the log makes that a replay,
not a migration.

## Taxonomy and the term registry

Relationships come first, because they carry the action.
People, decisions, projects, documents, and deadlines are
nouns. On their own they are only a list. Nothing acts until a
relationship connects them. The relationships are the verbs of
the organization. Who decided? Who owns? What is due, and what
blocks what? What must not happen, and what needs approval?

Follow one thread. A decision comes out of a meeting, and it
is `DECIDED_BY` the people in it. The work is `OWNED_BY` a
person and `DUE_ON` a date. A commitment
`REQUIRES_APPROVAL`, a named approval, before it goes out. A document `SUPERSEDES` an
earlier one. The brief is useful because it
carries these connections to the person starting work. A list
of entities would not tell anyone what to do next.

That is why the relationship set is typed, MECE, and evolving.
A new kind of organizational action needs its verb. Without
it, callers record the fact under `RELATED_TO`, searchable at
once. What is lost is exactness: no trigger can fire on it
with certainty.
Typed retrieval is the design goal; current brief triggers are labels,
as described under [Engrams and proactive predicates](#engrams-and-proactive-predicates).

One taxonomy serves every person and agent. A fact has one
partition, one predicate, and one standing: `binding`,
`proposed`, or `rejected`. It also has a source, and a date or
an explicit unknown date.

The fifteen predicates are the seed set. They are MECE at seed
time. They are mutually exclusive, each with a why-not against
its nearest neighbour. They are collectively exhaustive only
with `RELATED_TO` as the honest remainder. But MECE is a property
at a point in time, not a frozen list. Interactions, decisions,
and activities keep producing new kinds of relationships, so the
set evolves with the work.

A new relationship is captured at once under `RELATED_TO`. It
enters the registry when named in the fact's terms; a predicate
candidate needs explicit registration with `--kind predicate`.
The gap list carries binding prohibitions and approval rules on
noncanonical terms. The fallback avoids an unknown-predicate refusal;
content and provenance gates still apply. Promotion is the MECE review policy. The
candidate must show three things. No overlap with an existing
predicate. A coverage gain over `RELATED_TO`. And trigger
value in a brief or gate decision. A promotion expands the canonical set as a
log event, so every agent replays to the same set.
The code records promotion decisions; it does not perform these semantic checks.

Under the review policy, a new verb passes through filtering
first rather than entering on one person's say-so. The gap list holds restrictions where briefs
can warn. Weekly review tests it against the work. Promotion
to canonical ends the filtering. What remains is one common
taxonomy for the organization. Every person and agent uses
the same set of verbs. The same verb means the same action
everywhere.

At any moment, the accepted canonical set is exact. An eligible binding
`PROHIBITED` fact from the selected partition, or flagged global source,
surfaces through exact selection rather than similarity score.
The gate refuses any predicate outside the canonical
set of that moment. It reads that set from registry replay:
the seed fifteen, plus each term marked `kind="predicate"`
and promoted to canonical in the log. A
canonical entity term never passes as a predicate. Rollback
demotes the term to provisional and records the promotion it
undoes. Replay then removes a non-seed predicate term from the set.
The fifteen seed predicates remain accepted even after demotion.
Facts already recorded stay readable.

No fact is forced into a stronger class than its text states.
The `RELATED_TO` share is the health measure. When it rises,
the set is falling behind the work. Entity types,
classification rules, and each predicate with its why and
why-not are in `TAXONOMY.md`.

The registry is the record of terms and their standing. Seed
terms are canonical by approval. A new term enters as
provisional. Its facts are searchable at once. Canonical meaning
requires review under the policy, rather than one statement.
The gap list covers the wait. Every brief carries eligible binding
prohibitions and approval rules that use provisional terms, so
a new prohibition still warns.

Weekly-review eligibility uses recording history. Provisional to active
needs three distinct fact-recording dates and an earliest
date at least fourteen days old. Active to canonical checks
182 days since the first registry date, not time spent active,
plus the caller's adversarial-pass assertion. Terms on the gap list
are fast-track suggestions for owner review, not automatic promotions.
Direct `promote` bypasses these thresholds.
Explicit registry changes are `VocabularyChange` events. Promotion commands
record rollback ids; weekly moves also record windows, without enforcing them.
So the registry rebuilds by replay
like everything else. There is no side file to drift.

![A fact card with subject, predicate, and object fields, its predicate chosen from the canonical row of labelled slots; binding and proposed standing badges; below, a term moves from provisional through active to canonical across two gates, with a gap list tag on the provisional stage.](docs/images/taxonomy-registry.png)

![The seed predicate row; new relationship cards from a meeting, a decision, and a handoff gather in a full RELATED_TO pool with a provisional tag; a MECE check gate tests no overlap, coverage gain, and trigger value; the canonical row gains a new relationship slot and the RELATED_TO pool is visibly smaller.](docs/images/taxonomy-evolution.png)

```sh
bin/im weekly-review --partition main
bin/im digest --partition main
bin/im promote --partition main --term <term>
bin/im promote --partition main --term <TERM> --kind predicate
```

## Engrams and proactive predicates

An engram is one durable fact trace: a typed fact with its
provenance, written once into the log. A correction supersedes
it without editing it. Owner redaction is the removal exception.
The conversation can compress and
fade, but the engram stays whole, with its source.

Proactive retrieval is the harness policy: pull a brief before
the agent asks or acts. The suggested moments are `task_start`,
`send_or_draft`, `person_named`, and `context_restore`.
The current CLI accepts a trigger label and echoes it; the label
does not change selection or run an action. Every brief returns
the same uncapped binding floor, ordered by predicate and context.
The gap list carries binding prohibitions and approval rules on
noncanonical terms, so a new prohibition still warns.

```sh
bin/im brief --partition main --trigger send_or_draft \
  --context "draft a reply to a named person"
```

![Conceptual workflow: conversation compression leaves the fact trace intact, and a harness pulls a brief at four suggested trigger moments.](docs/images/engram-proactive-predicates.png)

The honest limit: no harness hook forces a trigger to fire.
The agent or its harness pulls the brief at those moments. The
predicate and standing rules decide what the brief must carry. They do not make
the call by themselves.

## User journeys

Four journeys show what this looks like in use. Each one is
ordinary organizational work: a meeting, a commitment, a
changed decision, a new team member. Each step says what the
memory does, for people and for agents.
These are intended workflows with an agent or harness making the calls;
the illustrations do not add automatic execution or approval enforcement.

### Journey: a meeting decision

1. A team meets and discusses the work.
2. The team makes a decision, with an owner and a due date:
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
5. The person approves. The commitment goes out, and the
   send is recorded.

![Five numbered steps: an agent drafts a message; a before-send gate lights up; requires-approval and prohibited fact cards surface; in an amber panel the agent stops with hand raised and asks the responsible person; approved, sent, and recorded badges close the journey.](docs/images/journey-before-commitment.png)

### Journey: a decision changes

1. Leadership reverses an earlier decision in a meeting.
2. The old fact is superseded. It is never edited, and it
   stays readable.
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
5. The team brief includes their facts, so the memory grows
   with the team.

![Five numbered steps: a new member arrives at an empty desk; a brief with a binding section is handed over; the new member works on day one under pinned fact cards; recorded cards move from an outbox into shared memory; the team shares one team brief around a table.](docs/images/journey-new-member.png)

The honest limit stands in every journey: no harness hook
forces a trigger to fire. The agent or its harness pulls the
brief at those moments.

## Install

You need Python 3.11 or later, on Linux, macOS, or WSL.

```sh
git clone https://github.com/hwillGIT/institutional-memory.git
cd institutional-memory
python3 -m venv .venv
.venv/bin/pip install -e .
export IM_PYTHON="$PWD/.venv/bin/python"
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

Name your partitions in `$IM_ROOT/im.config.json`: the list,
the global partition, any restricted partitions, the owner
actor, and the aggregator name.
Environment variables override the file: `IM_PARTITIONS`,
`IM_GLOBAL_PARTITION`, `IM_RESTRICTED_PARTITIONS`,
`IM_OWNER_ACTOR`, `IM_AGGREGATOR`.
These values are captured at Python import time. Owner and writer
names are local labels, not authenticated identities. Use trusted
relative partition names and control access to the root and configuration.
`verify` is stateful: it can append a probe, create a backup, and
replace projections. Inspect its JSON counts and failures.

## Seed

Seed facts are JSON Lines, one fact per line, with partition,
subject, predicate, object, text, and source. Invented examples
are in `examples/seed.jsonl`.

```sh
bin/im ingest-seed --file examples/seed.jsonl
bin/im health
```

Facts enter as proposed, unless the seed says binding and the
actor matches the configured owner label. That match does not
authenticate the source. The gate runs on every fact; it does not
comprehensively validate standing values. Seed ingestion appends
lines independently and does not rebuild projections. A later malformed
line can fail after earlier facts persist.

## The brief at task start

Get a brief before work starts, and before any send or draft.
The brief lists binding rules first. Then it lists the gap
list, later rules, and awaiting items, and it ends with nearby
facts found by search. Proposed facts are labelled. They do
not bind.

```sh
bin/im brief --partition main --context "draft a reply to a named person"
```

Each brief states its status near the top. `COMPLETE` means
the implementation has returned its uncapped binding section from
valid replayed records. The current code always emits this literal,
even when damaged lines were skipped. Check `health` for damage;
the status is not an approval, authenticity, or send-safety verdict.
The harness must enforce any before-send policy itself.

![An agent receives one brief document with binding rules first and proposed facts labelled non-binding below, while a gate refuses incoming fact cards that carry no source.](docs/images/brief.png)

## Record

Record activity in the turn it happens: decisions, status
changes, and promises.

```sh
bin/im record-activity --partition main \
  --title "Task closed" \
  --text "What was decided, changed, or promised." \
  --source "session record, stated date"
```

A fact names a subject, a predicate, and an object. It also
names its source and who stated it. No source, no fact: the
gate refuses it. Credential-shaped content is refused too. A
restricted partition refuses content matching its configured
restricted regex. These pattern checks are heuristic, not a complete
secret or sensitive-data classifier.

```sh
bin/im record-fact --partition main \
  --subject "public-copy" --predicate PROHIBITED \
  --object "unreviewed-claims" \
  --text "Public copy must not state a claim the record does not support." \
  --actor owner --source "owner ruling, stated date"
```

Owner-attributed facts bind by default when the actor and writer
match the configured owner and aggregator. Other labels default
to proposed. Explicit `--standing binding` overrides that default
without an authority check; callers must enforce the owner-approval policy.
Proposed prohibitions and approval rules show as awaiting the owner.

## Search

```sh
bin/im search --partition main --query "release notes owner"
```

Search combines available full-text and MiniLM scores with
lexical matching over replay. Embeddings can be absent, and stale
projections can affect ranking. Search does not filter standing or dates. A
near fact is not a binding fact. Each result is labelled with
its standing, and ended facts name their successor.

## Correct or end a fact

A correction writes a new fact and supersedes the old one.
Both events pass validation in one locked append call. Gate refusal
writes neither prepared event, but serialization, I/O, or fsync
failure can leave a partial batch. Replay does not check batch completeness.
The CLI's replay-derived successor id is not reserved against concurrent writes.

```sh
bin/im supersede --partition main --fact-id <old-fact-id> \
  --object "<new object>" --text "<new plain text>" \
  --source "owner correction, stated date"
bin/im retire --partition main --fact-id <fact-id> \
  --source "owner ruling, stated date"
```

Use `retire` when a fact ends with no replacement. Ended facts
stay in the log as history, and briefs return facts in force
by default.

## Agent stores and the sync loop

Each agent records new facts in its own store outbox, one JSON
line per fact. The aggregation pulls every agent outbox on
every machine. It unions the facts with agent and machine
provenance, then redistributes the logs to every agent store.
Accepted facts append locally and standing never rises in sync.
Redistribution overwrites matching remote files; it is not a remote-log
merge or a verified consistent snapshot. Coordinate outbox writers and
overlapping syncs externally. Full detail: [SYNC.md](SYNC.md).

![Conceptual sync loop: outboxes feed local aggregation and aggregate logs redistribute to seat stores; matching remote files are overwritten.](docs/images/sync-loop.png)

```sh
cp sync.config.example.json sync.config.json
# Edit sync.config.json: your machines, commands, and paths.
python3 bin/sync-seats.py
```

## Promotion and the weekly review

New terms start provisional. They are searchable at once, but
canonical status requires review under the policy. This lag is intended.
The gap list covers the wait: each brief carries eligible binding
prohibitions and approval rules that use provisional terms.

```sh
bin/im weekly-review --partition main
bin/im digest --partition main
bin/im promote --partition main --term <term>
```

The digest lists decisions needed, what moved, and health
counts. Nothing in a digest binds by default.

## Backup and restore

```sh
bin/im backup
bin/im restore --archive <backup-path> --target <empty-folder>
bin/im verify
bin/im health
```

Backup copies the partition logs with a manifest. Restore
extracts first, then checks payload checksums with assertions.
It does not check lengths or manifest agreement, rebuild stores,
or switch the active root. Keep configuration separately. Select the
restored root in a new process and run `rebuild --partition` for each
partition with dependencies installed. `verify` above still uses the
currently configured root. Neither backup nor restore takes the append lock.
Keep a second copy on another machine; the sync script can refresh an
optional configured backup directory.

## Redaction

```sh
bin/im redact --partition main --fact-id <fact-id> \
  --reason "<reason>" --ordered-by owner
```

Redaction removes content that should not have entered. Only
the owner should order it; code checks only the local `ordered-by`
label. This is the history-rewriting exception. A tombstone keeps
the id, reason, and content hash. Rewrites are unlocked and not atomic;
later rebuild failure does not restore removed content. Backups,
external copies, and related references are not scrubbed automatically.
Remove retained copies separately; this is not secure filesystem erasure.

## Tests

```sh
.venv/bin/python -m unittest discover -s tests -v
```

Tests run on temporary partitions: init, seed, brief, search,
record, supersede, retire, gates, backup/restore, and verify.

## Limits, stated plainly

Capture covers what agents call the CLI for. No harness hook
forces capture before context compression or before every
send. So an act can happen with no record at all. Similarity
can miss a fact, and it can return near misses. The exact
path, not similarity, decides what binds. The file lock is
POSIX: Linux, macOS, and WSL. Native Windows agent stores sync
as plain files, so run the aggregation on a POSIX machine.
Only appends take the advisory lock; readers and multi-file operations
need external coordination. Checksums detect corruption, not who wrote
the record. No server authentication or automatic approval enforcement exists.
Kuzu is pinned and archived upstream. The log allows a later
exit by replay.

## License

MIT. See `LICENSE`.
