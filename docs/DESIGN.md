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
Owner-ordered redaction is the explicit history-rewriting exception.
The [API reference](API.md) records current contracts and failure boundaries;
the [documentation standard](DOCUMENTATION.md) governs changes to those promises.

## Decisions, with why and why-not

### The log is the only truth for typed facts

Each partition holds one append-only log of events. Facts,
supersedes, retirements, reviews, and vocabulary changes are all
events in that log. Derived stores rebuild by replaying it.
Why: one truth ends side-by-side old and new claims.
Why not a database as truth: a database row edits in place, and
the edit erases the claim it replaced.

### A correction supersedes; redaction is the exception

A new fact replaces an old fact with a `Supersede` event. Both
are validated in one locked append call. A gate refusal writes neither
prepared event; serialization, I/O, or fsync failure can leave a partial
batch, and replay does not check completeness. Briefs select facts in force.
Ended facts stay readable as history.
Why: "what did we believe then, and what changed it" is a real
question, and only kept history answers it.
Why not delete: deletion makes a wrong past look like no past.
Physical removal exists for content that should never have
entered. Owner approval is the policy; code checks a configured local
owner label, not an authenticated identity. A tombstone keeps the id,
the reason, and a hash.
Redaction rewrites segments directly without the append lock, atomic swap,
or fsync. Rebuild failure does not undo those rewrites. Backups, external
copies, and related references need separate removal; secure erasure is not provided.

### Partitions are walls

Each project gets a partition: a separate set of files. Every read
and write names one partition. Nothing crosses a wall, with one
exception: global standing rules live once in the global partition,
and only facts flagged global appear in other briefs.
These are file-selection boundaries, not user access controls. Configured
partition names must be safe trusted relative paths.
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
This is the authority policy. Core accepts supplied standing and reviews
without authentication. CLI default standing uses owner/aggregator label
matches, and explicit binding overrides that default. Seed downgrades
non-owner literal binding; sync always creates proposed facts. Weekly
vocabulary review does not promote fact standing.

### An exact predicate set that evolves

Facts use one predicate from the canonical set (`PROHIBITED`,
`REQUIRES_APPROVAL`, `STATUS_IS`, and so on; see `TAXONOMY.md`).
The fifteen seed predicates are MECE at seed time. Meetings,
decisions, approvals, and handoffs produce new relationship
kinds, so the set evolves: a new relationship is captured
under `RELATED_TO`, enters the registry as provisional, and
promotion expands the canonical set. The gate reads the
canonical set from registry replay and refuses any other word.
Callers choose the `RELATED_TO` fallback and name candidate terms; the gate
does not rewrite unknown predicates. MECE and coverage checks remain review
policy. Direct promotion records a caller decision without verifying them.
Why: an exact set makes briefs exact. A prohibition surfaces with
certainty, not by similarity score.
Why not free text: free text cannot fire a trigger with certainty.
Why not a frozen set: new work would force false classes.

### The gate refuses before append

No source, no fact. Credential-shaped content is refused.
Restricted partitions refuse restricted content, fail closed.
The implementation uses regex matches, not complete secret or sensitive-data detection.
The gate refuses a pre-envelope JSON representation over 65,536 bytes;
this is not an exact stored-record limit. An append-time gate refusal is
logged with a reason and hash, without raw event content. Preliminary seed
refusals are returned, while sync can retain raw refused outbox lines remotely.
Why: a gate-refused event does not enter the authoritative partition log.
Why not clean up later: later means backups and derived stores
already hold copies.

### Terms start provisional; the gap list covers the wait

A new term is searchable through its facts. Every brief carries the gap list:
binding prohibitions and approval rules that use provisional
terms. So a new prohibition surfaces during the wait.
Trigger moments are harness retrieval policy. The current `trigger`
argument is echoed metadata; it neither selects a different predicate set
nor installs an automatic hook or action gate. Weekly review promotes
vocabulary under date thresholds and a caller adversarial-pass assertion;
it does not verify signed approval or enforce rollback windows.
Why not canonical at once: meaning is not fixed in one statement.
Why not hide provisional terms: the gap list must warn first.

### Derived stores: graph and similarity

Two stores derive from the log. A Kuzu graph projection holds
entities, facts, and replacement edges. A SQLite store holds full
text plus MiniLM embeddings for similarity search. Retrieval reads
replay state; the graph mirrors it. Verification compares graph fact counts
to replay counts. Embedding failures can leave a text-only similarity store.
Why: eligibility logic runs in one place, tested once.
Why not query both stores for decisions: two query dialects drift.

Kuzu is pinned at 0.11.3. Upstream archived Kuzu on 2025-10-10.
No upstream fixes come. The log allows a later exit by replay:
point a new store at the log and rebuild. That is the exit plan,
and it is why the pin is acceptable.
Projection rebuilds destructively replace old stores without an atomic
generation swap. Graph and similarity replay independently, so concurrent
appends can produce different heads. Stale projections can affect search
ranking; replay lexical matching always runs. Similarity never grants standing.

### Each agent keeps its own store; one aggregation unions them

Claude, Codex, and agy each hold their own store, on each machine.
Agents record facts in an outbox. The aggregation pulls every
outbox, unions facts with agent and machine provenance, and
redistributes the logs to every agent. See the [sync guide](../SYNC.md).
Why: no live service to keep up; aggregate log copies give agents a common record.
Why not one shared store: every agent then depends on one service,
and concurrent writers need locking across machines.
Convergence is the goal, not a verified guarantee: tar extraction overwrites
matching remote logs and leaves unrelated files. It is not a remote-log
merge. Outbox read/deletion, overlapping syncs, and archive snapshots need
external coordination; only local appends are locked. Limited taxonomy
presence checks do not prove equal logs or fresh projections.

### One appender, file lock, fsync

`Owner.append` takes a blocking advisory partition lock, appends, and
fsyncs the segment before returning. Several CLI commands then rebuild
derived stores after printing acknowledgements; other append paths do not.
The lock ends before rebuilding. There is no daemon.
Why: one appender and one order hold, and no service can die
unseen.
Why not a daemon: it adds a socket, a supervisor, and a failure
mode, for speed this workload does not need.
Readers, rebuilds, backup, and redaction do not share the append lock.
A later rebuild failure leaves durable events in place. Checksums and
lengths detect corruption, not cryptographic authenticity or writer identity.
Backup archives logs and a diagnostic manifest without configuration or
projections. Restore extracts before checksum assertions, does not validate
manifest agreement or lengths, and does not rebuild or switch the live root.

## Limits, stated plainly

Capture covers what agents call the CLI for. No harness hook
forces capture before context compression or before every send.
So an act can happen with no record at all. Similarity can miss a
fact and can return near misses. The exact path, not similarity,
decides what binds. The file lock is POSIX `fcntl`: Linux, macOS,
and WSL. Native Windows is not supported for the aggregation;
agent stores on Windows are plain files and sync fine.
The current brief always reports literal `COMPLETE`, even when replay
skips damaged lines, and includes no damage diagnostics. Inspect health or
replay separately. Unlocked reads are not consistent snapshots; a dated
brief is not a historical reconstruction. No server authentication or
automatic send/approval enforcement exists. Stateful verification can
append probes, retain backups, and replace projections; recorded failures
do not automatically make the CLI exit unsuccessfully.
