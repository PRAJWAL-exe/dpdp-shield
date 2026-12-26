import unittest

from dpdp_shield.evaluation import evaluate


class EvaluationTests(unittest.TestCase):
    def test_frozen_holdout_has_all_slices_and_passes_thresholds(self):
        report = evaluate()
        self.assertEqual(report["corpus_sha256"], "ecf851a422455b4589911a78944f761d0e45605d09cdf009e08e3562ad0395d2")
        self.assertEqual(report["split"], "holdout")
        self.assertEqual(sum(row["messages"] for row in report["clean_by_slice"].values()), 1320)
        for entity in ("AADHAAR", "PAN", "UPI_ID", "PHONE"):
            self.assertEqual(report["recall"][entity]["total"], 1100)
            self.assertEqual(report["precision"][entity]["total"], 1100)
            for language in ("hindi", "kannada", "tamil", "telugu"):
                self.assertEqual(report["recall"][f"{entity}/{language}"]["total"], 220)
        self.assertTrue(all(report["gates"].values()), report["gates"])
