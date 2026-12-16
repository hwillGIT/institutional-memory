"""Smoke tests on temporary partitions.

Covers init, seed ingest, brief, search, record, supersede, retire,
the gates, backup/restore, and verify. No test touches a real data
root: every run sets IM_ROOT to a fresh temporary folder.
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent


class Smoke(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.root = Path(self.td.name) / "data"
        self.root.mkdir(parents=True)
        (self.root / "im.config.json").write_text(json.dumps({
            "partitions": ["main", "global"],
            "global_partition": "global",
            "restricted_partitions": ["main"],
            "owner_actor": "owner",
            "aggregator": "aggregator",
        }))
        self.env = dict(os.environ, IM_ROOT=str(self.root),
                        PYTHONPATH=str(REPO))

    def tearDown(self):
        self.td.cleanup()

    def im(self, *args, expect=0):
        r = subprocess.run([sys.executable, "-m", "im.cli", *args],
                           env=self.env, capture_output=True, text=True,
                           cwd=str(REPO), timeout=300)
        self.assertEqual(r.returncode, expect,
                         f"{args}\nstdout: {r.stdout[-500:]}\nstderr: {r.stderr[-500:]}")
        return r

    def im_json(self, *args):
        return json.loads(self.im(*args).stdout)

    def record(self, predicate, text, expect=0, **kw):
        args = ["record-fact", "--partition", kw.pop("partition", "main"),
                "--subject", kw.pop("subject", "handoff"),
                "--predicate", predicate,
                "--object", kw.pop("object", "duty-lead"),
                "--text", text, "--source", "smoke test"]
        for key, value in kw.items():
            args += ["--" + key.replace("_", "-"), value]
        return self.im(*args, expect=expect)

    def log_payloads(self, partition="main"):
        out = []
        for seg in sorted((self.root / partition / "log").glob("*.jsonl")):
            for line in seg.read_text().splitlines():
                if line.strip():
                    out.append(json.loads(line)["payload"])
        return sorted(out, key=lambda ev: ev["seq"])

    def test_full_cycle(self):
        out = self.im_json("init")
        self.assertEqual(out["partitions"], ["main", "global"])

        out = self.im_json("ingest-seed", "--file", str(REPO / "examples" / "seed.jsonl"))
        self.assertEqual(out["refused"], [])
        self.assertEqual(out["ingested"], {"global": 2, "main": 3})

        health = self.im_json("health")
        self.assertEqual(health["main"]["facts"], 3)
        self.assertEqual(health["global"]["facts"], 2)
        self.assertEqual(health["main"]["damaged"], [])

        # Brief: binding rules first, global rules cross into main,
        # proposed facts stay labelled and non-binding.
        brief = self.im_json("brief", "--partition", "main",
                             "--context", "send a draft message")
        self.assertEqual(brief["status"], "COMPLETE")
        binding_text = " ".join(f["text"] for f in brief["binding"])
        self.assertIn("exact-text approval", binding_text)
        self.assertIn("must not state a claim", binding_text)
        awaiting_text = " ".join(f["text"] for f in brief["awaiting_owner"])
        self.assertNotIn("release notes", binding_text)

        hits = self.im_json("search", "--partition", "main",
                            "--query", "release notes owner")
        self.assertTrue(any("release notes" in h["text"] for h in hits), hits)

        # Record a proposed fact as an agent: it must not bind.
        out = self.im_json("record-fact", "--partition", "main",
                           "--subject", "deploy-window", "--predicate", "STATUS_IS",
                           "--object", "friday", "--text", "Deploys happen on Friday.",
                           "--source", "smoke test", "--actor", "agent-one",
                           "--writer", "agent-one")
        fact_id = out[0]["fact_id"]
        brief = self.im_json("brief", "--partition", "main",
                             "--context", "deploy window")
        self.assertNotIn("Friday", " ".join(f["text"] for f in brief["binding"]))

        # Supersede it: the old fact ends, history keeps both.
        out = self.im_json("supersede", "--partition", "main",
                           "--fact-id", fact_id, "--object", "tuesday",
                           "--text", "Deploys happen on Tuesday.",
                           "--source", "smoke test correction")
        new_id = out[0]["fact_id"]
        hits = self.im_json("search", "--partition", "main",
                            "--query", "deploys happen")
        by_id = {h["fact_id"]: h for h in hits}
        self.assertEqual(by_id[fact_id]["successor"], new_id)
        self.assertIsNotNone(by_id[fact_id]["ended_by"])

        # Retire the replacement.
        self.im_json("retire", "--partition", "main", "--fact-id", new_id,
                     "--source", "smoke test retire")

        # Gates: credential-shaped and restricted content are refused.
        r = self.im("record-fact", "--partition", "main",
                    "--subject", "x", "--predicate", "STATUS_IS", "--object", "y",
                    "--text", "key " + "sk-" + "1" * 20,
                    "--source", "smoke test", expect=1)
        self.assertIn("credential", (r.stdout + r.stderr).lower())
        r = self.im("record-fact", "--partition", "main",
                    "--subject", "x", "--predicate", "STATUS_IS", "--object", "y",
                    "--text", "patient diagnosis and medication dosage",
                    "--source", "smoke test", expect=1)
        self.assertIn("restricted", (r.stdout + r.stderr).lower())

        # No source, no fact: the CLI requires --source.
        self.im("record-fact", "--partition", "main",
                "--subject", "x", "--predicate", "STATUS_IS", "--object", "y",
                "--text", "unsourced", expect=2)

        # Backup and restore match the live log heads.
        bk = self.im_json("backup")
        restored = self.im_json("restore", "--archive", bk["backup"],
                                "--target", str(Path(self.td.name) / "restored"))
        health = self.im_json("health")
        self.assertEqual(restored, {p: health[p]["head_seq"] for p in health})

        # Verify suite passes on the seeded root.
        result = self.im_json("verify")
        self.assertEqual(result["passed"], result["total"], result)

    def test_predicate_promotion_and_rollback(self):
        text = "A blocked handoff escalates to the duty lead."

        # Unknown predicate: refused, and the refusal names the
        # predicate and the promotion path.
        r = self.record("ESCALATES_TO", text, expect=1)
        self.assertIn("ESCALATES_TO", r.stderr)
        self.assertIn("RELATED_TO", r.stderr)
        self.assertIn("promote", r.stderr)

        # Capture never waits: record under RELATED_TO and register
        # the candidate as a term. It is provisional, so the gate
        # still refuses it as a predicate.
        self.record("RELATED_TO", text, terms="ESCALATES_TO,handoff")
        r = self.record("ESCALATES_TO", text, expect=1)
        self.assertIn("provisional", r.stderr)

        # Owner promotion to canonical, marked as a predicate,
        # expands the gate set.
        self.im_json("promote", "--partition", "main", "--term", "ESCALATES_TO",
                     "--kind", "predicate", "--to", "canonical",
                     "--source", "smoke test promotion")
        promotion = [ev for ev in self.log_payloads()
                     if ev["type"] == "VocabularyChange"][-1]["payload"]
        self.assertEqual(promotion["kind"], "predicate")
        self.assertTrue(promotion["rollback_id"])

        # Replay rebuilds the expanded set from the log alone:
        # derived stores deleted, the set and the gate still hold.
        for sub in ("graph", "similarity", "rendered"):
            shutil.rmtree(self.root / "main" / sub, ignore_errors=True)
        health = self.im_json("health")
        self.assertIn("ESCALATES_TO", health["main"]["canonical_predicates"])
        self.assertEqual(len(health["main"]["canonical_predicates"]), 16)
        self.record("ESCALATES_TO", text)

        # Rollback: demote to provisional. The move records which
        # promotion it undoes, and the predicate leaves the set.
        self.im_json("promote", "--partition", "main", "--term", "ESCALATES_TO",
                     "--to", "provisional", "--source", "smoke test rollback")
        rollback = [ev for ev in self.log_payloads()
                    if ev["type"] == "VocabularyChange"][-1]["payload"]
        self.assertEqual(rollback["to"], "provisional")
        self.assertEqual(rollback["kind"], "predicate")
        self.assertEqual(rollback["rollback_of"], promotion["rollback_id"])
        health = self.im_json("health")
        self.assertNotIn("ESCALATES_TO", health["main"]["canonical_predicates"])
        self.assertEqual(len(health["main"]["canonical_predicates"]), 15)
        r = self.record("ESCALATES_TO", text, expect=1)
        self.assertIn("provisional predicate", r.stderr)

        # Facts already recorded stay in the log, readable in
        # search and brief. History is never rewritten.
        hits = self.im_json("search", "--partition", "main",
                            "--query", "blocked handoff escalates")
        self.assertTrue(any(h["predicate"] == "ESCALATES_TO" for h in hits), hits)
        brief = self.im_json("brief", "--partition", "main",
                             "--context", "blocked handoff escalates")
        self.assertIn(text, " ".join(f["text"] for f in brief["binding"]))

    def test_canonical_entity_term_is_not_a_predicate(self):
        # A canonical term marked as an entity never expands the
        # gate set. The seed set is unchanged.
        self.im_json("promote", "--partition", "main", "--term", "RELEASE_NOTES",
                     "--kind", "entity", "--to", "canonical",
                     "--source", "smoke test promotion")
        r = self.record("RELEASE_NOTES", "Release notes go to the team.", expect=1)
        self.assertIn("canonical entity", r.stderr)
        health = self.im_json("health")
        self.assertEqual(len(health["main"]["canonical_predicates"]), 15)
        self.assertIn("STATUS_IS", health["main"]["canonical_predicates"])
        self.record("STATUS_IS", "The handoff status is open.",
                    object="open")

    def test_weekly_review_promotes_predicate(self):
        # Three sessions over two weeks, first seen over six months
        # ago, captured under RELATED_TO with the candidate term.
        code = (
            "from datetime import date, timedelta\n"
            "from im.core import Owner\n"
            "events = []\n"
            "for days in (200, 190, 180):\n"
            "    when = (date.today() - timedelta(days=days)).isoformat()\n"
            "    events.append({'type': 'Fact', 'actor': 'owner',\n"
            "        'recorded_at': when + 'T09:00:00+00:00',\n"
            "        'provenance': {'source': 'smoke test history'},\n"
            "        'payload': {'subject': 'handoff', 'predicate': 'RELATED_TO',\n"
            "            'object': 'duty-lead', 'standing': 'proposed',\n"
            "            'terms': ['ESCALATES_TO', 'handoff'],\n"
            "            'text': 'A blocked handoff escalates to the duty lead.'}})\n"
            "events.append({'type': 'VocabularyChange', 'actor': 'owner',\n"
            "    'provenance': {'source': 'smoke test registration'},\n"
            "    'payload': {'term': 'ESCALATES_TO', 'to': 'provisional',\n"
            "                'kind': 'predicate'}})\n"
            "Owner().append('main', events)\n"
        )
        r = subprocess.run([sys.executable, "-c", code], env=self.env,
                           capture_output=True, text=True, cwd=str(REPO),
                           timeout=300)
        self.assertEqual(r.returncode, 0, r.stderr[-500:])

        # Provisional still refuses before the review runs.
        self.record("ESCALATES_TO",
                    "A blocked handoff escalates to the duty lead.", expect=1)

        out = self.im_json("weekly-review", "--partition", "main")
        self.assertIn({"term": "ESCALATES_TO", "to": "active",
                       "kind": "predicate"},
                      [{k: m[k] for k in ("term", "to", "kind")}
                       for m in out["moves"]])
        out = self.im_json("weekly-review", "--partition", "main",
                           "--adversarial-pass")
        self.assertIn({"term": "ESCALATES_TO", "to": "canonical",
                       "kind": "predicate"},
                      [{k: m[k] for k in ("term", "to", "kind")}
                       for m in out["moves"]])
        digest = Path(out["digest"]).read_text()
        self.assertIn("ESCALATES_TO to canonical (predicate)", digest)

        self.record("ESCALATES_TO",
                    "A blocked handoff escalates to the duty lead.")

    def test_batch_vocabulary_change_counts_in_order(self):
        # A VocabularyChange earlier in a batch counts for facts
        # later in that batch. The reverse order refuses, and the
        # refused batch writes nothing.
        code = (
            "from im.core import Owner, replay\n"
            "vocab = {'type': 'VocabularyChange', 'actor': 'owner',\n"
            "    'provenance': {'source': 'smoke test batch'},\n"
            "    'payload': {'term': 'ESCALATES_TO', 'to': 'canonical',\n"
            "                'kind': 'predicate', 'rollback_id': 'rb-batch'}}\n"
            "fact = {'type': 'Fact', 'actor': 'owner',\n"
            "    'provenance': {'source': 'smoke test batch'},\n"
            "    'payload': {'subject': 'handoff', 'predicate': 'ESCALATES_TO',\n"
            "        'object': 'duty-lead', 'standing': 'proposed',\n"
            "        'text': 'A blocked handoff escalates to the duty lead.'}}\n"
            "Owner().append('main', [vocab, fact])\n"
            "assert 'ESCALATES_TO' in replay('main')['canonical_predicates']\n"
            "try:\n"
            "    Owner().append('global', [fact, vocab])\n"
            "    raise AssertionError('fact before promotion accepted')\n"
            "except ValueError:\n"
            "    pass\n"
            "assert replay('global')['head_seq'] == 0\n"
            "print('ok')\n"
        )
        r = subprocess.run([sys.executable, "-c", code], env=self.env,
                           capture_output=True, text=True, cwd=str(REPO),
                           timeout=300)
        self.assertEqual(r.returncode, 0, r.stderr[-500:])
        self.assertIn("ok", r.stdout)


if __name__ == "__main__":
    unittest.main()
