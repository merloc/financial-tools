import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from application.task_service import _atomic_json


class AtomicJsonTests(unittest.TestCase):
    def test_atomic_json_retries_transient_windows_replace_error(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "task.json"
            real_replace = Path.replace
            attempts = []

            def flaky_replace(source, target):
                attempts.append(target)
                if len(attempts) == 1:
                    raise PermissionError("file is temporarily locked")
                return real_replace(source, target)

            with patch.object(Path, "replace", flaky_replace), patch(
                "application.task_service.time.sleep",
            ):
                _atomic_json(path, {"status": "done"})

            self.assertEqual(2, len(attempts))
            self.assertTrue(path.is_file())
            self.assertFalse(path.with_suffix(".json.tmp").exists())


if __name__ == "__main__":
    unittest.main()
