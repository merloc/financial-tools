import json
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.parse import quote
from urllib.request import Request, urlopen

import app
from local_server import LocalHTTPServer


class ReviewApiTests(unittest.TestCase):
    def test_encoded_compound_result_key_can_save_review(self):
        with tempfile.TemporaryDirectory() as directory, patch.object(app, "TASKS", Path(directory)):
            task_id = "e" * 32
            result = {
                "id": "result:1", "status": "待人工复核", "category": "测试", "scope": "合并 2024",
                "description": "人工复核路由测试", "engine": "自动筛查", "candidates": [],
                "resolution_status": "CONFIRMED", "review": None, "evidence": [],
            }
            app.save_task({
                "id": task_id, "created": "2026-11-27", "updated": "2026-11-27",
                "status": "complete", "files": [{
                    "id": "source", "name": "sample.pdf", "status": "done", "results": [result],
                }],
            })
            server = LocalHTTPServer(("127.0.0.1", 0), app.Handler)
            worker = threading.Thread(target=server.serve_forever, daemon=True)
            worker.start()
            base = f"http://127.0.0.1:{server.server_address[1]}"
            key = quote("source:result:1", safe="")
            try:
                request = Request(
                    f"{base}/api/tasks/{task_id}/results/{key}/review",
                    data=json.dumps({"decision": "一致", "reviewer": "测试人", "reason": "核对无误"}).encode(),
                    headers={"Content-Type": "application/json"}, method="POST",
                )
                with urlopen(request) as response:
                    saved = json.load(response)
                self.assertEqual("一致", saved["status"])
                self.assertEqual("测试人", saved["review"]["reviewer"])
            finally:
                server.shutdown()
                server.server_close()
                worker.join(timeout=2)


if __name__ == "__main__":
    unittest.main()
