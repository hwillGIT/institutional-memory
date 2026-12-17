# Contributing

## Set up

```sh
python3 -m venv .venv
.venv/bin/pip install -e .
export IM_PYTHON="$PWD/.venv/bin/python"
export IM_ROOT="$PWD/institutional-memory-data"
bin/im init
```

## Run the tests

```sh
IM_PYTHON="$PWD/.venv/bin/python" .venv/bin/python -m unittest discover -s tests -v
```

Tests run on temporary partitions. They never touch your data root.

## Document contracts

Follow the [documentation standard](docs/DOCUMENTATION.md). It applies
Javadoc-style caller contracts to Python docstrings and uses readable code
plus selective intent comments. The [API reference](docs/API.md) maps real
signatures, data shapes, dependencies, and fictional examples to source.

Document purpose, inputs/defaults, outputs, errors, side effects, invariants,
and the reason for non-obvious choices. Keep comments proportionate. Link
guides to detailed source contracts instead of copying exhaustive algorithms.
Test observable promises and partial-failure boundaries, not just the happy path.
Local owner labels are not authentication; checksums are not signatures;
brief pulls do not enforce execution. Owner redaction rewrites history as
the explicit exception to append-only operation.

## Rules for a change

- The log is the truth. A change that edits history in place is
  refused, except owner-ordered redaction with a tombstone.
- The gate fails closed. A change that lets unsourced,
  credential-shaped, or restricted content in is refused.
- Standing never rises in sync. Agent facts enter as proposed.
- Keep intended policy distinct from implemented enforcement. A local
  actor label or a recorded review assertion does not prove authority.
- No personal data in the repository. No real partition data, no
  host names, no absolute personal paths, no email addresses.
  Examples use invented facts only.
- Plain English in documents. Short sentences. One word per
  meaning. State why, and why not, for each technical choice.
- A new predicate needs a design note first. The set is closed
  on purpose: a new word changes what every brief can promise.

## Before you open a pull request

1. Run the tests. Paste the result in the pull request.
2. Run `bin/im verify` on a disposable seeded data root with dependencies
   installed and other writers stopped. It can append a probe, record
   rejection metadata, create a backup, and replace projections. Inspect
   `passed`, `total`, and each result; a normal exit does not mean all passed.
   Paste the counts and failures, and state which tests were actually run.
3. Search your diff for personal names, host names, and paths.
   The count must be zero.
4. Check relative links, image references, and examples against the actual
   parser and source. Run `git diff --check` and compile changed Python into
   a disposable cache. For documentation-only Python changes, compare
   executable ASTs after stripping leading docstrings and review runtime
   literals separately. Do not change behavior under a documentation label.
