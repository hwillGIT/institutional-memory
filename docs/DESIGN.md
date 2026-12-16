# Design

## The problem

Agent context compresses. A ruling stated in one session is gone
in the next, or survives as a summary with the reason stripped out.
Several agents on several machines drift further: each holds a
different slice of what was decided, and none can say which slice
is current. A memory that only searches similar text makes this
worse. Similarity returns near facts. It cannot say what binds.

## The answer in one line

An append-only log is the truth. Everything else is derived.

## Decisions, with why and why-not

### The log is the only truth for typed facts

Each partition holds one append-only log of events. Facts,
supersedes, retirements, reviews, and vocabulary changes are all
events in that log. Derived stores rebuild by replaying it.
Why: one truth ends side-by-side old and new claims.
Why not a database as truth: a database row edits in place, and
the edit erases the claim it replaced.

### A correction supersedes; history is never edited

A new fact replaces an old fact with a `Supersede` event. Both
commit together, or neither commits. Briefs return facts in force.
Ended facts stay readable as history.
Why: "what did we believe then, and what changed it" is a real
question, and only kept history answers it.
Why not delete: deletion makes a wrong past look like no past.
Physical removal exists for content that should never have
entered. Only the owner orders it. A tombstone keeps the id,
the reason, and a hash.

### Partitions are walls

Each project gets a partition: a separate set of files. Every read
and write names one partition. Nothing crosses a wall, with one
exception: global standing rules live once in the global partition,
and only facts flagged global appear in other briefs.
Why: one project's facts must not leak into another brief.
Why not tags: a tag can be missed; a wall cannot.

### Standing: binding, proposed, rejected

Only the owner's words bind. Agent findings and recorded history
enter as proposed: searchable at once, never binding by class
alone. Sync never raises standing.
Why: an agent report can be wrong, and a wrong binding rule is
worse than a waiting one.
Why not bind everything: then the brief cannot separate a ruling
from a rumour.

### An exact predicate set that evolves

Facts use one predicate from the canonical set (`PROHIBITED`,
`REQUIRES_APPROVAL`, `STATUS_IS`, and so on; see `TAXONOMY.md`).
The fifteen seed predicates are MECE at seed time. Meetings,
decisions, approvals, and handoffs produce new relationship
kinds, so the set evolves: a new relationship is captured
under `RELATED_TO`, enters the registry as provisional, and
promotion expands the canonical set. The gate reads the
canonical set from registry replay and refuses any other word.
Why: an exact set makes briefs exact. A prohibition surfaces with
certainty, not by similarity score.
Why not free text: free text cannot fire a trigger with certainty.
Why not a frozen set: new work would force false classes.

### The gate refuses before append

No source, no fact. Credential-shaped content is refused.
Restricted partitions refuse restricted content, fail closed.
Records over 64 KB are refused. A refusal is logged with a hash,
never with the refused content.
Why: content refused at the gate was never held.
Why not clean up later: later means backups and derived stores
already hold copies.

### Terms start provisional; the gap list covers the wait

A new term is searchable at once but fires no trigger until the
weekly review promotes it. Every brief carries the gap list:
binding prohibitions and approval rules that use provisional
terms. So a new prohibition surfaces during the wait.
Why not canonical at once: meaning is not fixed in one statement.
Why not hide provisional terms: the gap list must warn first.

### Derived stores: graph and similarity

Two stores derive from the log. A Kuzu graph projection holds
entities, facts, and replacement edges. A SQLite store holds full
text plus MiniLM embeddings for similarity search. Retrieval reads
replay state; the graph mirrors it, and counts are verified equal.
Why: eligibility logic runs in one place, tested once.
Why not query both stores for decisions: two query dialects drift.

Kuzu is pinned at 0.11.3. Upstream archived Kuzu on 2025-10-10.
No upstream fixes come. The log allows a later exit by replay:
point a new store at the log and rebuild. That is the exit plan,
and it is why the pin is acceptable.

### Each agent keeps its own store; one aggregation unions them

Claude, Codex, and agy each hold their own store, on each machine.
Agents record facts in an outbox. The aggregation pulls every
outbox, unions facts with agent and machine provenance, and
redistributes the logs to every agent. See `SYNC.md`.
Why: no live service to keep up, and no agent drifts after a sync.
Why not one shared store: every agent then depends on one service,
and concurrent writers need locking across machines.

### One appender, file lock, fsync

The CLI takes the partition file lock, appends, fsyncs, and
rebuilds derived stores in the same call. There is no daemon.
Why: one appender and one order hold, and no service can die
unseen.
Why not a daemon: it adds a socket, a supervisor, and a failure
mode, for speed this workload does not need.

## Limits, stated plainly

Capture covers what agents call the CLI for. No harness hook
forces capture before context compression or before every send.
So an act can happen with no record at all. Similarity can miss a
fact and can return near misses. The exact path, not similarity,
decides what binds. The file lock is POSIX `fcntl`: Linux, macOS,
and WSL. Native Windows is not supported for the aggregation;
agent stores on Windows are plain files and sync fine.
