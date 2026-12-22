"""Offline input-binding checks; no generation or provider access."""
import hashlib
import json
from pathlib import Path
import tempfile
import unittest

from prepared_inputs import FILES, RECORD, save, validate


class PreparedInputs(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory(dir=".")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.job = self.root / "job-a"
        self.job.mkdir()
        for name in FILES:
            (self.job / name).write_bytes(b"fixture")
        hashes = {key + "_sha256": hashlib.sha256((self.job / (key + ".json")).read_bytes()).hexdigest()
                  for key in ("idea", "script")}
        (self.job / "script_critique.json").write_text(json.dumps(
            dict(passed=True, failing_axes=[], **hashes)))

    def test_valid_and_cross_job(self) -> None:
        save(self.job)
        validate(self.job)
        other = self.root / "job-b"
        other.mkdir()
        for name in FILES + (RECORD,):
            (other / name).write_bytes((self.job / name).read_bytes())
        with self.assertRaisesRegex(ValueError, "another job"):
            validate(other)

    def test_missing_changed_and_symlink_inputs(self) -> None:
        save(self.job)
        for name in FILES:
            path = self.job / name
            original = path.read_bytes()
            path.write_bytes(original + b"x")
            with self.assertRaises(ValueError):
                validate(self.job)
            path.write_bytes(original)
            path.unlink()
            with self.assertRaises((OSError, ValueError)):
                validate(self.job)
            path.symlink_to(self.root / "job-b")
            with self.assertRaises((OSError, ValueError)):
                validate(self.job)
            path.unlink()
            path.write_bytes(original)
        record = self.job / RECORD
        record.unlink()
        record.symlink_to(self.job / "script.json")
        with self.assertRaises((OSError, ValueError)):
            validate(self.job)

    def test_failed_critique_never_installs_record(self) -> None:
        (self.job / "script_critique.json").write_text('{"passed":false,"failing_axes":["facts"]}')
        with self.assertRaisesRegex(ValueError, "not passed"):
            save(self.job)
        self.assertFalse((self.job / RECORD).exists())

    def test_passing_critique_cannot_follow_changed_script(self) -> None:
        (self.job / "script.json").write_bytes(b"different script")
        with self.assertRaisesRegex(ValueError, "different script"):
            save(self.job)
        self.assertFalse((self.job / RECORD).exists())


if __name__ == "__main__":
    unittest.main()
