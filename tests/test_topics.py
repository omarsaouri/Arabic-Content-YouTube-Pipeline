import unittest
from unittest.mock import patch
from pathlib import Path
import json
import tempfile
import generate_idea as idea
import topics
import critique_script


class Topics(unittest.TestCase):
    def setUp(self) -> None:
        self.items = [dict(country="Egypt", category="history", specific_anchor="1869", topic=t)
                      for t in ("Suez Canal opening", "Petra", "Cairo", "Alexandria", "Giza")]
        self.rows = [dict(topics.FLOORS, index=i, overlap=False) for i in range(5)]
        self.verdict = dict(scored=self.rows, best_index=0)

    def test_history_and_critic(self) -> None:
        with tempfile.TemporaryDirectory(dir=".") as d:
            root = Path(d)
            history = root / "history.json"
            history.write_text(json.dumps(dict(topics=["Opening of the Suez canal!"])))
            self.rows[1]["overlap"] = True
            with patch.object(topics, "STATE", history), patch.object(idea, "WORK", root), \
                    patch.object(idea, "ask_json", side_effect=[dict(candidates=self.items), self.verdict]) as model:
                idea.main()
                self.assertEqual(model.call_count, 2)
                self.assertIn("Opening of the Suez", model.call_args.args[0])
                self.assertEqual(json.loads((root / "idea.json").read_text())["topic"], "Cairo")
            (root / "writer.txt").write_text("codex")
            with patch.object(critique_script, "WORK", root), patch.object(critique_script, "ask_json") as judge:
                critique_script.judge("score")
                judge.assert_called_once_with("score", exclude="codex")
        self.assertTrue(topics.overlaps("قناة السويس", ["قَنَاة السُّوَيْس!"]))

    def test_floors(self) -> None:
        self.assertEqual(idea.pick_best(self.items, self.verdict, []), 0)
        for field, floor in topics.FLOORS.items():
            for bad in (floor - .1, True, "10", 11, float("nan")):
                for row in self.rows:
                    row.update(topics.FLOORS)
                    row.update({field: bad, "topical_relevance": 10})
                with self.assertRaises(idea.IdeaQualityError):
                    idea.pick_best(self.items, self.verdict, [])
        self.rows[1]["index"] = 0
        with self.assertRaises(ValueError):
            idea.pick_best(self.items, self.verdict, [])
