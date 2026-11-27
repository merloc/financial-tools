import json
import tempfile
import unittest
from pathlib import Path

import report_adapters as adapters


class AdapterConfigTests(unittest.TestCase):
    def test_adapter_rules_are_loaded_from_independent_json_profiles(self):
        profiles = adapters.load_adapter_profiles()
        self.assertEqual(["新华保险", "中国人寿", "友邦保险"], list(profiles))
        self.assertEqual(18, sum(len(rules) for rules in profiles["新华保险"]["rules"].values()))
        self.assertEqual(16, sum(len(rules) for rules in profiles["中国人寿"]["rules"].values()))
        self.assertEqual(14, sum(len(rules) for rules in profiles["友邦保险"]["rules"].values()))
        self.assertEqual("xinhua", profiles["新华保险"]["column_policy"])
        self.assertEqual("china_life", profiles["中国人寿"]["column_policy"])
        self.assertEqual("aia", profiles["友邦保险"]["column_policy"])
        first = profiles["中国人寿"]["rules"]["资产负债表"][0]
        self.assertEqual(("BS01", "资产总计 = 负债合计 + 股东权益合计", "资产总计",
                          ("负债合计", "股东权益合计")), first)

    def test_unseen_profile_is_not_inherited_from_known_adapters(self):
        profiles = adapters.load_adapter_profiles()
        self.assertNotIn("中国太保", profiles)

    def test_invalid_rule_schema_is_rejected(self):
        source = Path(adapters.ADAPTER_RULES_PATH)
        data = json.loads(source.read_text(encoding="utf-8"))
        data["profiles"][0]["rules"]["资产负债表"][0]["inputs"] = "负债合计"
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "invalid.json"
            path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
            with self.assertRaises(ValueError):
                adapters.load_adapter_profiles(path)


if __name__ == "__main__":
    unittest.main()
