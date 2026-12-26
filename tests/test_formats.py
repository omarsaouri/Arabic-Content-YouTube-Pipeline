import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import formats


class Formats(unittest.TestCase):
    def test_next_format_is_the_one_unused_for_longest(self):
        folder = tempfile.TemporaryDirectory(dir=".")
        self.addCleanup(folder.cleanup)
        jobs = Path(folder.name)
        with patch.dict(os.environ):
            os.environ.pop("VIDEO_FORMAT", None)
            used = []
            for day in range(10):
                name = formats.choose(jobs)
                used.append(name)
                idea = jobs / f"job{day}/idea.json"
                idea.parent.mkdir()
                idea.write_text(json.dumps({"format": name}))
                os.utime(idea, (1000 + day, 1000 + day))
            self.assertEqual(set(used[:5]), set(formats.FORMATS))
            self.assertEqual(used[:5], used[5:])
            os.environ["VIDEO_FORMAT"] = "slideshow"
            with self.assertRaises(ValueError):
                formats.choose(jobs)

    def test_missing_or_shuffled_parts_are_refused(self):
        self.assertEqual(formats.story_keys([{"key": k} for k in ("intro", "sub0", "sub1", "sub2", "sub3", "outro")]),
                         ["sub0", "sub1", "sub2", "sub3"])
        for keys in (("sub0", "sub1", "sub3", "sub4"), ("sub1", "sub0", "sub2", "sub3"), ("sub0",)):
            with self.assertRaises(ValueError):
                formats.story_keys([{"key": k} for k in keys])


if __name__ == "__main__":
    unittest.main()
