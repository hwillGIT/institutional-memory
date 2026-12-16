# Contributing

## Set up

```sh
python3 -m venv .venv
.venv/bin/pip install -e .
export IM_ROOT="$PWD/institutional-memory-data"
bin/im init
```

## Run the tests

```sh
IM_PYTHON="$PWD/.venv/bin/python" .venv/bin/python -m unittest discover -s tests -v
```

Tests run on temporary partitions. They never touch your data root.

## Rules for a change

- The log is the truth. A change that edits history in place is
  refused, except owner-ordered redaction with a tombstone.
- The gate fails closed. A change that lets unsourced,
  credential-shaped, or restricted content in is refused.
- Standing never rises in sync. Agent facts enter as proposed.
- No personal data in the repository. No real partition data, no
  host names, no absolute personal paths, no email addresses.
  Examples use invented facts only.
- Plain English in documents. Short sentences. One word per
  meaning. State why, and why not, for each technical choice.
- A new predicate needs a design note first. The set is closed
  on purpose: a new word changes what every brief can promise.

## Before you open a pull request

1. Run the tests. Paste the result in the pull request.
2. Run `bin/im verify` on a seeded data root. Paste the counts.
3. Search your diff for personal names, host names, and paths.
   The count must be zero.
