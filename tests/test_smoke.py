"""Smoke tests on temporary partitions.

Covers init, seed ingest, brief, search, record, supersede, retire,
the gates, backup/restore, and verify. No test touches a real data
root: every run sets IM_ROOT to a fresh temporary folder.
"""
import json
import os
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


if __name__ == "__main__":
    unittest.main()
