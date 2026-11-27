import unittest

import app


class UploadFrontendTests(unittest.TestCase):
    def test_multiple_files_are_created_as_separate_tasks(self):
        source = (app.ROOT / "web" / "app.js").read_text(encoding="utf-8")
        start = source.index("async function upload(input)")
        end = source.index("for(let id of ['fileInput'", start)
        upload = source[start:end]
        self.assertIn("for(let index=0;index<files.length;index++)", upload)
        self.assertIn("data.append('files',file,file.name)", upload)
        self.assertIn("created.push(await api('/api/tasks'", upload)
        self.assertNotIn("files.forEach(f=>data.append('files',f,f.name))", upload)


if __name__ == "__main__":
    unittest.main()
