import unittest
from types import SimpleNamespace

from application.evaluation_metrics import MetricEvaluator
from application.processing_service import attach_generic_extraction


class P2QualityProjectionTests(unittest.TestCase):
    def test_binding_and_ocr_decisions_are_projected_to_public_diagnostics(self):
        result = SimpleNamespace(
            tables=[],
            sections=[],
            amount_cells=[],
            facts=[],
            pending_items=[],
            diagnostics={
                "pipeline_version": "generic-extraction-2",
                "fact_binding": {
                    "candidate_worklist_count": 3,
                    "top_reasons": [{"reason": "concept_ambiguous", "count": 2}],
                },
                "ocr_plan": {
                    "decisions": {
                        "required_target_count": 4,
                        "required_execution_rate": 0.75,
                        "required_failed_count": 1,
                        "required_acceptance_rate": 0.5,
                        "required_error_count": 0,
                    },
                },
            },
        )
        source = {"diagnostics": {}}
        attach_generic_extraction(source, result)

        self.assertEqual(
            3,
            source["generic_extraction"]["counts"]["binding_candidate_worklist"],
        )
        self.assertEqual(
            3,
            source["diagnostics"]["generic_extraction"]["fact_binding"]
            ["candidate_worklist_count"],
        )

        metrics = MetricEvaluator().file_metrics({
            "diagnostics": source["diagnostics"],
            "generic_extraction": source["generic_extraction"],
        })
        self.assertEqual(3, metrics["binding_candidate_worklist_count"].value)
        self.assertEqual("concept_ambiguous", metrics["binding_top_reason"].value)
        self.assertEqual(4, metrics["ocr_required_target_count"].value)
        self.assertEqual(0.75, metrics["ocr_required_execution_rate"].value)
        self.assertEqual(1, metrics["ocr_required_failed_count"].value)
        self.assertEqual(0.5, metrics["ocr_required_acceptance_rate"].value)
        self.assertEqual(0, metrics["ocr_required_error_count"].value)


if __name__ == "__main__":
    unittest.main()
