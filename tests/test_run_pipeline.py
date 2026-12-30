import unittest
from unittest.mock import patch

import run_pipeline


class PipelineExitCodeTests(unittest.TestCase):
    def setUp(self):
        self.wait_database = patch(
            "run_pipeline.wait_for_database"
        ).start()
        self.wait_ollama = patch(
            "run_pipeline.wait_for_ollama"
        ).start()
        self.run_stage = patch("run_pipeline.run_stage").start()
        self.addCleanup(patch.stopall)

    def configure_stage_results(self, extraction=None, matching=None,
                                embedding=None):
        results = {
            "Bronze ingestion": None,
            "Vocabulary synchronisation": None,
            "Vocabulary embedding": embedding or {
                "total": 4, "success": 4, "failed": 0
            },
            "Clinical note extraction": extraction or {
                "total": 3, "success": 3, "skipped": 0, "failed": 0
            },
            "Concept matching": matching or {
                "total": 2, "processed": 2, "matched": 1,
                "unmatched": 1, "review": 0, "errors": 0
            },
        }

        def run_stage(stage_name, stage_function):
            return results[stage_name]

        self.run_stage.side_effect = run_stage

    def test_returns_zero_when_all_stages_complete_without_errors(self):
        self.configure_stage_results()

        exit_code = run_pipeline.main()

        self.assertEqual(exit_code, 0)
        self.assertEqual(self.run_stage.call_count, 5)

    def test_returns_one_when_extraction_or_matching_has_record_errors(self):
        self.configure_stage_results(
            extraction={
                "total": 3, "success": 1, "skipped": 1, "failed": 1
            },
            matching={
                "total": 2, "processed": 1, "matched": 1,
                "unmatched": 0, "review": 0, "errors": 1
            },
        )

        exit_code = run_pipeline.main()

        self.assertEqual(exit_code, 1)

    def test_unmatched_and_review_results_do_not_fail_the_pipeline(self):
        self.configure_stage_results(
            matching={
                "total": 3, "processed": 3, "matched": 1,
                "unmatched": 1, "review": 1, "errors": 0
            },
        )

        exit_code = run_pipeline.main()

        self.assertEqual(exit_code, 0)

    def test_embedding_failure_stops_before_extraction_and_matching(self):
        self.configure_stage_results(
            embedding={"total": 4, "success": 3, "failed": 1}
        )

        with self.assertRaisesRegex(
            RuntimeError, "Vocabulary embedding incomplete"
        ):
            run_pipeline.main()

        called_stages = [
            call.args[0] for call in self.run_stage.call_args_list
        ]
        self.assertEqual(
            called_stages,
            [
                "Bronze ingestion",
                "Vocabulary synchronisation",
                "Vocabulary embedding",
            ],
        )


if __name__ == "__main__":
    unittest.main()
