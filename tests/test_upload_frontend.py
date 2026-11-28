import unittest

import app


class UploadFrontendTests(unittest.TestCase):
    def test_multiple_files_are_created_as_separate_tasks(self):
        source = (app.ROOT / "web" / "main.js").read_text(encoding="utf-8")
        start = source.index("async function upload(input)")
        end = source.index("function setupRerunControls()", start)
        upload = source[start:end]
        self.assertIn("for (let index = 0; index < files.length; index++)", upload)
        self.assertIn("uploadTask(file)", upload)
        self.assertIn("created.push(await uploadTask(file))", upload)
        self.assertNotIn("files.forEach", upload)


if __name__ == "__main__":
    unittest.main()
