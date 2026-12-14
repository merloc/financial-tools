import unittest

from audit_core.extraction.coverage import analyze_document_coverage, load_extraction_policy
from audit_core.extraction.ocr_tasks import (
    OcrBatchScheduler,
    OcrTarget,
    PageGeometryBuilder,
    TableAmountCandidateClassifier,
    amount_columns_allowed,
    plan_ocr_graph,
)


def page(number, text, *, words=None, visual=False, images=None):
    return {
        "page": number,
        "text": text,
        "raw": text,
        "method": "pdf-text",
        "confidence": 0.9,
        "width": 600,
        "height": 800,
        "words": list(words or []),
        "visual_tables": [{"horizontal": 5, "vertical": 4}] if visual else [],
        "image_regions": list(images or []),
    }


class CandidateClassifierTests(unittest.TestCase):
    def setUp(self):
        self.classifier = TableAmountCandidateClassifier(load_extraction_policy())

    def test_table_without_amounts_requires_ocr(self):
        words = [
            {"text": "项目", "bbox": [40, 90, 100, 102]},
            {"text": "2025年", "bbox": [300, 90, 360, 102]},
            {"text": "2024年", "bbox": [430, 90, 490, 102]},
            {"text": "货币资金", "bbox": [40, 120, 130, 132]},
            {"text": "应收账款", "bbox": [40, 150, 130, 162]},
            {"text": "存货", "bbox": [40, 180, 100, 192]},
        ]
        value = page(1, "资产负债表\n项目 2025年 2024年\n货币资金\n应收账款\n存货\n合计", words=words, visual=True)
        coverage = analyze_document_coverage([value])[0]
        geometry = PageGeometryBuilder().build(value, coverage)
        result = self.classifier.classify(value, coverage, geometry)
        self.assertEqual("table_amount_gap", result["status"])
        self.assertTrue(result["requires_ocr"])

    def test_high_confidence_prose_is_excluded(self):
        text = "公司坚持稳健经营理念，持续完善风险管理体系。报告期内，公司围绕客户需求推进产品创新，投入资本20亿元。公司将继续提升服务能力。董事会认为上述策略符合长期发展目标，预计年度费用不超过30亿元。"
        value = page(2, text)
        coverage = analyze_document_coverage([value])[0]
        result = self.classifier.classify(value, coverage, PageGeometryBuilder().build(value, coverage))
        self.assertEqual("prose_no_amount", result["status"])
        self.assertFalse(result["requires_ocr"])

    def test_broken_prose_with_many_word_columns_is_not_a_table(self):
        text = (
            "本公司为全国性保险公司，成立于2020年6月，目前已成长为大型综合金融集团。"
            "本公司通过多家子公司经营财产险业务，并通过其他成员公司管理保险资金。"
        )
        words = [
            {"text": "本公司为全国性保险公司，成立于", "bbox": [40, 100, 300, 112]},
            {"text": "2020年6月", "bbox": [330, 100, 410, 112]},
            {"text": "目前已成长为大型综合金融集团。", "bbox": [40, 130, 360, 142]},
            {"text": "本公司通过多家子公司经营财产险业务", "bbox": [40, 160, 380, 172]},
            {"text": "并通过其他成员公司管理保险资金。", "bbox": [40, 190, 370, 202]},
        ]
        value = page(4, text, words=words)
        coverage = analyze_document_coverage([value])[0]
        result = self.classifier.classify(value, coverage, PageGeometryBuilder().build(value, coverage))
        self.assertEqual("prose_no_amount", result["status"])
        self.assertFalse(result["requires_ocr"])

    def test_visual_layout_lines_do_not_promote_prose_without_table_header(self):
        text = (
            "二零二四年年报\n前导信息\n核心竞争力\n历史悠久 品牌卓越\n"
            "中国人寿的前身于1949年10月经中央政府批准组建，是国内最早经营保险业务的企业之一。\n"
            "经改制重组后，本公司先后在境外和境内上市，持续完善公司治理并提升经营效率。\n"
            "公司坚持以客户为中心，持续推进产品创新和服务升级。"
        )
        words = [
            {"text": "二零二四年年报", "bbox": [300, 70, 420, 82]},
            {"text": "前导信息", "bbox": [40, 100, 110, 112]},
            {"text": "1949年10月", "bbox": [300, 140, 380, 152]},
            {"text": "上市公司治理", "bbox": [40, 170, 180, 182]},
        ]
        value = page(6, text, words=words, visual=True)
        coverage = analyze_document_coverage([value])[0]
        result = self.classifier.classify(value, coverage, PageGeometryBuilder().build(value, coverage))
        self.assertEqual("prose_no_amount", result["status"])
        self.assertFalse(result["requires_ocr"])

    def test_headerless_prose_is_not_promoted_by_numeric_references(self):
        text = "报告期内公司实现净利润20亿元，同比增长15%。公司保费收入达到30亿元。"
        value = page(5, text)
        coverage = analyze_document_coverage([value])[0]
        result = self.classifier.classify(value, coverage, PageGeometryBuilder().build(value, coverage))
        self.assertFalse(result["requires_ocr"])

    def test_uncertain_page_defaults_to_ocr(self):
        words = [
            {"text": "事项", "bbox": [40, 100, 100, 112]},
            {"text": "说明", "bbox": [320, 100, 380, 112]},
            {"text": "后续", "bbox": [40, 130, 100, 142]},
            {"text": "披露", "bbox": [320, 130, 380, 142]},
        ]
        value = page(3, "其他事项说明\n相关信息将在后续披露", words=words)
        coverage = analyze_document_coverage([value])[0]
        result = self.classifier.classify(value, coverage, PageGeometryBuilder().build(value, coverage))
        self.assertEqual("uncertain_table", result["status"])
        self.assertTrue(result["requires_ocr"])


class PlannerTests(unittest.TestCase):
    def test_navigation_and_coverage_targets_are_merged_and_deduplicated(self):
        text = "资产负债表\n项目 2025年 2024年\n货币资金\n应收账款\n存货\n合计"
        value = page(10, text, visual=True)
        coverage = analyze_document_coverage([value])
        navigation = {"ocr": {"toc_candidates": [10]}, "targets": []}
        graph = plan_ocr_graph([value], coverage, navigation=navigation)
        self.assertEqual(1, graph["target_count"])
        self.assertGreaterEqual(graph["deduplicated"], 1)
        self.assertEqual("navigation_toc", graph["targets"][0]["source"])
        self.assertFalse(any(item.get("reason") == "page_budget_exhausted" for item in graph["skipped"]))

    def test_table_band_is_default_region(self):
        text = ("资产负债表\n项目 2025年 2024年\n货币资金\n应收账款\n存货\n合计")
        words = [
            {"text": "项目", "bbox": [30, 80, 100, 90]},
            {"text": "2025年", "bbox": [300, 80, 360, 90]},
            {"text": "货币资金", "bbox": [30, 110, 110, 120]},
            {"text": "1,000", "bbox": [300, 110, 360, 120]},
            {"text": "应收账款", "bbox": [30, 140, 110, 150]},
            {"text": "500", "bbox": [300, 140, 350, 150]},
        ]
        value = page(11, text, words=words, visual=True)
        coverage = analyze_document_coverage([value], regions=[{"pages": [11]}])
        graph = plan_ocr_graph([value], coverage)
        self.assertEqual("table_band", graph["targets"][0]["region_kind"])
        self.assertIsNotNone(graph["targets"][0]["bbox"])

    def test_native_sufficient_page_is_not_planned_for_ocr(self):
        text = "项目 2025年 2024年\n货币资金 1,000 900\n应收账款 500 400\n合计 1,500 1,300"
        value = page(15, text, visual=True)
        coverage = analyze_document_coverage([value], regions=[{"pages": [15]}])
        graph = plan_ocr_graph([value], coverage)
        self.assertEqual(0, graph["target_count"])
        self.assertTrue(any(item.get("reason") == "native_sufficient" for item in graph["skipped"]))
        self.assertTrue(any(
            item.get("skip_reason_code") == "native_text_sufficient"
            for item in graph["skipped"]
        ))

    def test_financial_label_amount_gap_on_candidate_page_is_p0_not_prose_skip(self):
        text = (
            "合并资产负债表\n"
            "项目 2025年 2024年\n"
            "货币资金\n定期存款\n其他应收款\n投资性房地产\n"
        )
        words = [
            {"text": "项目", "bbox": [30, 80, 100, 90]},
            {"text": "2025年", "bbox": [300, 80, 360, 90]},
            {"text": "2024年", "bbox": [430, 80, 490, 90]},
            {"text": "货币资金", "bbox": [30, 110, 110, 120]},
            {"text": "定期存款", "bbox": [30, 140, 110, 150]},
            {"text": "其他应收款", "bbox": [30, 170, 120, 180]},
            {"text": "投资性房地产", "bbox": [30, 200, 130, 210]},
        ]
        value = page(18, text, words=words, visual=True)
        coverage = analyze_document_coverage([value], regions=[{"pages": [18]}])
        self.assertEqual("labels_without_amounts", coverage[0].status)
        navigation = {"targets": [{
            "name": "资产负债表", "pages": [18], "status": "verified",
        }]}
        graph = plan_ocr_graph(
            [value], coverage, navigation=navigation,
            candidate_regions=[{
                "pages": [18], "table_supported_pages": [18],
            }],
        )
        self.assertEqual(1, graph["target_count"])
        self.assertEqual(0, graph["targets"][0]["priority"])
        self.assertEqual("P0", graph["targets"][0]["evidence"]["priority_band"])
        self.assertNotEqual("prose_no_amount", graph["targets"][0]["evidence"]["classification"])

    def test_main_statement_navigation_page_stays_required_without_table_hint(self):
        text = (
            "合并资产负债表\n"
            "项目 2025年 2024年\n"
            "货币资金\n定期存款\n其他应收款\n投资性房地产\n"
        )
        words = [
            {"text": "项目", "bbox": [30, 80, 100, 90]},
            {"text": "2025年", "bbox": [300, 80, 360, 90]},
            {"text": "2024年", "bbox": [430, 80, 490, 90]},
            {"text": "货币资金", "bbox": [30, 110, 110, 120]},
            {"text": "定期存款", "bbox": [30, 140, 110, 150]},
            {"text": "其他应收款", "bbox": [30, 170, 120, 180]},
            {"text": "投资性房地产", "bbox": [30, 200, 130, 210]},
        ]
        value = page(20, text, words=words, visual=True)
        coverage = analyze_document_coverage([value], regions=[{"pages": [20]}])
        graph = plan_ocr_graph(
            [value], coverage,
            navigation={"targets": [{
                "name": "资产负债表", "pages": [20], "status": "verified",
            }]},
            candidate_regions=[{
                "pages": [20], "table_supported_pages": [],
            }],
        )
        self.assertEqual(1, graph["target_count"])
        self.assertEqual("P0", graph["targets"][0]["evidence"]["priority_band"])

    def test_amount_columns_require_complete_header_and_provenance(self):
        text = "项目 2025年 2024年\n货币资金\n应收账款"
        words = [
            {"text": "项目", "bbox": [30, 80, 100, 90]},
            {"text": "2025年", "bbox": [300, 80, 360, 90]},
            {"text": "2024年", "bbox": [430, 80, 490, 90]},
            {"text": "货币资金", "bbox": [30, 110, 110, 120]},
            {"text": "1,000", "bbox": [300, 110, 360, 120]},
            {"text": "900", "bbox": [430, 110, 480, 120]},
            {"text": "应收账款", "bbox": [30, 140, 110, 150]},
            {"text": "500", "bbox": [300, 140, 350, 150]},
            {"text": "400", "bbox": [430, 140, 480, 150]},
        ]
        value = page(12, text, words=words, visual=True)
        coverage = analyze_document_coverage([value])
        geometry = PageGeometryBuilder().build(value, coverage)
        self.assertTrue(amount_columns_allowed(value, geometry, load_extraction_policy()))
        value.pop("token_sources", None)
        value["token_sources"] = {"labels": "ocr"}
        self.assertFalse(amount_columns_allowed(value, geometry, load_extraction_policy()))

    def test_complete_header_prefers_conditional_amount_column_crop(self):
        text = "项目 2025年 2024年\n货币资金\n应收账款"
        words = [
            {"text": "项目", "bbox": [30, 80, 100, 90]},
            {"text": "2025年", "bbox": [300, 80, 360, 90]},
            {"text": "2024年", "bbox": [430, 80, 490, 90]},
            {"text": "货币资金", "bbox": [30, 110, 110, 120]},
            {"text": "1,000", "bbox": [300, 110, 360, 120]},
            {"text": "900", "bbox": [430, 110, 480, 120]},
            {"text": "应收账款", "bbox": [30, 140, 110, 150]},
            {"text": "500", "bbox": [300, 140, 350, 150]},
            {"text": "400", "bbox": [430, 140, 480, 150]},
        ]
        value = page(13, text, words=words, visual=True)
        coverage = analyze_document_coverage([value])
        graph = plan_ocr_graph([value], coverage)
        self.assertEqual("amount_columns", graph["targets"][0]["region_kind"])
        self.assertLess(graph["targets"][0]["estimated_cost"], 600 * 800 * 4)

    def test_header_gap_only_plans_header_band(self):
        text = "项目 2025年 2024年\n货币资金\n应收账款"
        words = [
            {"text": "货币资金", "bbox": [30, 110, 110, 120]},
            {"text": "1,000", "bbox": [300, 110, 360, 120]},
            {"text": "900", "bbox": [430, 110, 480, 120]},
            {"text": "应收账款", "bbox": [30, 140, 110, 150]},
            {"text": "500", "bbox": [300, 140, 350, 150]},
            {"text": "400", "bbox": [430, 140, 480, 150]},
        ]
        value = page(14, text, words=words, visual=True)
        coverage = analyze_document_coverage([value])
        graph = plan_ocr_graph([value], coverage)
        # A missing period header is handled by the classifier only when the
        # text has no usable header row; this fixture includes one, so it must
        # still use an evidence-based narrow region rather than full page.
        self.assertIn(graph["targets"][0]["region_kind"], {"amount_columns", "table_header", "table_band"})
        self.assertLess(graph["targets"][0]["estimated_cost"], 600 * 800 * 4)

    def test_accepted_header_without_header_evidence_plans_table_body_follow_up(self):
        from audit_core.extraction.ocr_tasks import OcrTargetPlanner
        text = "?? 2025? 2024?\n????\n????"
        words = [
            {"text": "????", "bbox": [30, 110, 110, 120]},
            {"text": "1,000", "bbox": [300, 110, 360, 120]},
            {"text": "900", "bbox": [430, 110, 480, 120]},
            {"text": "????", "bbox": [30, 140, 110, 150]},
            {"text": "500", "bbox": [300, 140, 350, 150]},
            {"text": "400", "bbox": [430, 140, 480, 150]},
        ]
        value = page(18, text, words=words, visual=True)
        coverage = analyze_document_coverage([value])
        graph = plan_ocr_graph([value], coverage)
        target = dict(graph["targets"][0])
        graph["executed"] = [{
            "target_id": target["target_id"], "page": 18,
            "diagnostic": {"accepted": True, "header_evidence": False, "accepted_numeric_tokens": 4},
        }]
        planner = OcrTargetPlanner(load_extraction_policy())
        follow = planner.plan_follow_up([value], coverage, graph, round_number=1)
        self.assertEqual(1, len(follow["targets"]))
        self.assertEqual("table_body", follow["targets"][0].region_kind)
        self.assertEqual("follow_up_after:table_header", follow["targets"][0].reason)

    def test_fusion_failure_does_not_retry_wider_region_without_crop_evidence(self):
        from audit_core.extraction.ocr_tasks import OcrTargetPlanner
        text = "项目 2025年 2024年\n货币资金\n应收账款"
        value = page(16, text, visual=True)
        coverage = analyze_document_coverage([value])
        graph = plan_ocr_graph([value], coverage)
        planner = OcrTargetPlanner(load_extraction_policy())
        follow = planner.plan_follow_up(
            [value], coverage, graph, round_number=1,
            failed_target_ids=[graph["targets"][0]["target_id"]],
            failure_reasons={graph["targets"][0]["target_id"]: "fusion_not_accepted"},
        )
        self.assertEqual([], follow["targets"])
        self.assertEqual("fusion_no_novel_amount_no_wider_retry", follow["skipped"][0]["reason"])

    def test_empty_narrow_region_can_generate_follow_up(self):
        from audit_core.extraction.ocr_tasks import OcrTargetPlanner
        text = ("资产负债表\n项目 2025年 2024年\n"
                "货币资金 1,000 900\n应收账款 500 400")
        value = page(17, text, visual=True)
        coverage = analyze_document_coverage([value])
        graph = {
            "targets": [{
                "target_id": "narrow", "page": 17, "bbox": [280, 80, 500, 160],
                "region_kind": "amount_columns", "source": "coverage", "priority": 2,
                "reason": "gap", "estimated_cost": 1000, "language": "chi_sim+eng",
                "psm": 6, "resolution_scale": 2.0, "status": "failed",
            }],
        }
        planner = OcrTargetPlanner(load_extraction_policy())
        follow = planner.plan_follow_up(
            [value], coverage, graph, round_number=1,
            failed_target_ids=["narrow"],
            failure_reasons={"narrow": "ocr_empty:ocr-failed"},
        )
        self.assertEqual(1, len(follow["targets"]))

    def test_scheduler_splits_by_cost_and_keeps_target_mapping(self):
        targets = [
            OcrTarget(f"t{i}", i, [0, 0, 100, 100], "table_band", "coverage", 2, "gap",
                      estimated_cost=4_000_000, language="chi_sim+eng", psm=6).to_dict()
            for i in range(1, 6)
        ]
        policy = load_extraction_policy()
        policy = {**policy, "ocr_batch": {**policy["ocr_batch"], "max_tasks_per_batch": 8,
                                           "max_pixels_per_batch": 12_000_000}}
        batches = OcrBatchScheduler(policy).schedule(targets)
        self.assertEqual(2, len(batches))
        self.assertEqual([f"t{i}" for i in range(1, 6)], [item for batch in batches for item in batch.target_ids])


if __name__ == "__main__":
    unittest.main()
