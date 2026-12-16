# Taxonomy

One taxonomy serves every person and agent. A fact has one partition, one
predicate, and one standing. A fact also has a source and a date, or
it says the date is unknown.

## Partitions

A partition is a wall, not a tag.
Why: one project's facts must not leak into another brief.
Why not tags: a tag can be missed; a wall cannot.

You name your own partitions in `im.config.json`. Two are special:

- The global partition holds standing rules that bind every project.
  Only facts flagged global leave it in another partition's brief.
  Why: a rule that binds everywhere is stored once.
  Why not copy it everywhere: copies drift apart.
- A restricted partition refuses restricted content at the gate.
  The check fails closed. If it cannot decide, it refuses.
  Why: some content must never enter some partitions.
  Why not review after write: written content is already held.

Classification rule: the named project wins over the file.
No project named means the default partition. It is never forced
elsewhere.

## Predicates

The fifteen predicates below are the seed set. At seed time the
set is MECE: mutually exclusive, collectively exhaustive.
Mutually exclusive: each predicate carries a why-not against
its nearest neighbour. Collectively exhaustive: `RELATED_TO`
is the honest remainder for what no stronger class states.
At any moment the canonical set is exact. The gate refuses
any predicate outside the canonical set of that moment.
Why: an exact set makes briefs certain, not similar.
Why not free text: free text cannot fire a trigger with certainty.
Why not a frozen set: the work keeps producing new kinds of
relationships. A frozen set forces them into a false class.

- `PROHIBITED`: a thing must not happen.
  Why not `GOVERNED_BY`: a ban must surface in every gap list.
- `REQUIRES_APPROVAL`: a named approval must come first.
  Why not `PROHIBITED`: the act is allowed after approval.
- `GOVERNED_BY`: a rule controls a subject.
  Why not `RELATED_TO`: a governing rule binds; a link does not.
- `DECIDED_BY`: a decision was made, and by whom.
  Why not `STATUS_IS`: a decision has an owner and a date.
- `OWNED_BY`: one person owns a thing.
  Why not `RELATED_TO`: ownership must answer "whose is this?"
- `DEPENDS_ON`: work waits on a named thing.
  Why not `STATUS_IS`: a wait names what unblocks the work.
- `DUE_ON`: a date carries an obligation.
  Why not `STATUS_IS`: a due date must fire the deadline guard.
- `SUPERSEDES`: a record replaces an older record.
  Why not editing: history keeps both; the old fact ends.
- `USES`: a thing runs on or is built with another.
  Why not `PART_OF`: use is not membership.
- `PART_OF`: a thing belongs to a larger thing.
- `LOCATED_AT`: a thing sits at a named place.
- `SENDS_TO`: work or a message goes to one destination.
- `STATUS_IS`: the state of a thing at a date.
  Why not `RELATED_TO`: status answers "where does it stand?"
- `RELATED_TO`: recorded history, no stronger relation stated.
  This is the honest class for actions and events.
  Why not a forced class: a forced class states a false relation.
  These facts are searchable. They do not bind by class alone.
- `CONTRADICTS`: two facts clash and both show.
  A clash stays visible until the owner rules on it.

No fact is forced into a stronger class than its text states.

### The relationship set evolves

MECE is a property at a point in time. It is not a frozen list.
Interactions, decisions, and activities keep producing new
kinds of relationships. Some cannot be stated by the seed set
without forcing a false class. Those relationships are real.
The set must grow to state them, or the record lies by class.

Capture never waits for the set to grow. The fact is recorded
at once under `RELATED_TO`. The new relationship enters the
registry as a provisional term, on the gap list. Writing is
never blocked by a missing predicate.
Why: a blocked write loses the fact. A remainder class keeps
it, searchable, until the set can state it exactly.

Promotion is the MECE check. A candidate relationship must
show three things:

- No overlap: a why-not against each neighbouring predicate.
  If an existing predicate states it, the candidate is a
  synonym, not a new relationship.
- A coverage gain: facts now forced into `RELATED_TO` that
  the candidate states exactly.
- Trigger value: a brief or a gate decision changes because
  the relationship exists. A class that changes nothing
  earns no slot.

A candidate that passes expands the canonical set. The
expansion is a `VocabularyChange` event in the log, with a
rollback id. Every agent replays to the same set.
Why: every agent must refuse and accept the same words.
Why not a config edit per agent: copies drift; the log does not.

Evolution also splits, merges, and deprecates. A predicate
that grows two meanings splits. Two predicates that converge
merge. One that stops earning its place deprecates. Old facts
are never rewritten. A mapping in the log carries retrieval
from the old predicate to the new one. Split, merge, and
deprecate mappings are designed. They are not yet in code.
No mapping is read today. Promotion and rollback are in code.

The health measure is the `RELATED_TO` share. A rising share
means the set is falling behind the work. A falling share
after a promotion means the new relationship earns its place.

The gate reads the canonical set from registry replay. The
set is the seed fifteen plus each canonical predicate term.
A fact with a provisional or unknown predicate is refused.
The refusal names the predicate and the promotion path.
A fact with a newly canonical predicate passes the gate.
Why: the log is the one record every team member replays.
Why not a fixed list in code: a promotion would wait for a
code change, and copies of the list would drift apart.

## Entity types

The subject names the entity. The source names its type.
Why: the same name can be a person in one record, a rule in another.
Why not a type field on every fact: the subject and source carry it.

- Person: a named owner or actor.
- Group: a team or community.
- Project: a partition subject.
- Goal: an outcome with a date.
- Rule: a standing instruction.
- Record: a dated note section.

## Standing levels

- `binding`: the owner's own words, heard or quoted.
  Why: only the owner's word binds the agents.
  Why not agent reports: an agent report can be wrong.
- `proposed`: recorded history and agent findings.
  Proposed facts are searchable at once. They do not bind.
  Promotion to binding needs the owner or the weekly review.
- `rejected`: the owner ruled against it. Briefs never show it.

## Term governance

Seed terms are canonical by approval. New terms start provisional.
They are searchable at once. A provisional term fires no trigger
until promotion. The gap list covers the wait in every brief.
It lists binding prohibitions and approval rules on new terms.
Promotion runs in the weekly review, with rollback ids.
Why not canonical at once: meaning is not fixed in one statement.
Why not hidden until promotion: the gap list must warn first.

## The term registry

The registry records every term and its standing:
provisional, active, or canonical. It is not a side file.
Each change is a `VocabularyChange` event in the partition log,
so replay rebuilds the registry with the rest of the state.
Why: a registry in a side file drifts from the log it governs.
Why not a database table: a table edits in place; the log keeps
who promoted a term, when, and under what review.

Lifecycle, with thresholds:

- Seed terms are canonical by approval at ingest.
- A new term is provisional. It is searchable at once.
  It fires no trigger. Briefs carry it on the gap list when a
  binding prohibition or approval rule uses it.
- Provisional to active: use in three distinct sessions over
  at least two weeks. The weekly review makes the move.
- Active to canonical: six months active, plus an adversarial
  review pass recorded in the review. Without the pass, the
  term is deferred and the digest says so.
- Gap-list terms take the fast track: the weekly digest lists
  them for owner approval ahead of the thresholds.
- Every automatic move carries a rollback id and a window:
  seven days at tier 1, fourteen days at tier 2.
- The owner can promote directly at any time with
  `bin/im promote --partition <name> --term <term>`.
  That move is also a log event, with its source stated.
- A term carries a kind: `predicate` or `entity`. The kind is
  set on the `VocabularyChange` event and replayed with it.
  Only a canonical term marked `predicate` expands the gate
  set. A canonical entity term never passes as a predicate.
  Why: a team name or a project name is not a relationship.
  Why not guess from the name: a guess can widen the gate.
- To register a candidate relationship, mark it first:
  `bin/im promote --partition <name> --term <TERM> --kind
  predicate --to provisional`. Facts captured under
  `RELATED_TO` name the candidate in their terms. The weekly
  review then carries the kind through each move. The owner
  can also promote it straight to canonical.
- Rollback demotes the term. Run `bin/im promote --partition
  <name> --term <TERM> --to provisional`. The move records
  `rollback_of` with the promotion it undoes. Replay then
  removes the predicate from the canonical set. New facts
  with it are refused again. Facts already recorded stay in
  the log. They stay readable in briefs and search. History
  is never rewritten.
- Order inside a batch matters. A `VocabularyChange` earlier
  in a batch counts for facts later in that batch. A fact
  before its promotion in the same batch is refused. A
  refused batch writes none of its events.

The digest is the registry's review surface. It lists fast-track
terms, what moved, what was deferred and why, and the gap list.
Nothing in a digest binds by default.

## Dates

`stated_at` is the date in the source record.
A future date is a deadline, not a stated date.
It goes in `effective_at` and in the provenance text.
No date in the source means provenance says "date unknown".
No date is invented to fill the field.
