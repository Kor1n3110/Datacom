"""Regression and behaviour tests for the customer data processor.

By default this tests ``process_data_final.py``. To demonstrate the legacy
failure, set PROCESS_DATA_PATH to the original ``process_data.py`` path.
"""

import csv
import importlib.util
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch


def _load_target():
    legacy_path = os.environ.get("PROCESS_DATA_PATH")
    if legacy_path:
        spec = importlib.util.spec_from_file_location(
            "process_data_under_test", legacy_path
        )
        if spec is None or spec.loader is None:
            raise ImportError(f"Cannot import {legacy_path}")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module

    import process_data_final

    return process_data_final


process_data = _load_target()


class DataProcessorTests(unittest.TestCase):
    def setUp(self):
        self.temp_directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp_directory.cleanup)
        self.root = Path(self.temp_directory.name)
        self.customers_file = self.root / "customers.csv"
        self.transactions_file = self.root / "transactions.csv"

        self.customers_file.write_text(
            "customer_id,name,email,join_date\n"
            "C001,John Smith,john@example.com,2023-01-15\n"
            "C002,Jane Doe,jane@example.com,2023-02-20   \n",
            encoding="utf-8",
        )
        self.transactions_file.write_text(
            "transaction_id,customer_id,amount,date,category\n"
            "T001,C001,10.50,2024-01-10,books\n"
            "T002,C001,4.50,2024-01-11,books   \n"
            "T003,C002,5.00,2024-01-12,food\n",
            encoding="utf-8",
        )

    def _loaded_processor(self):
        processor = process_data.DataProcessor(self.customers_file)
        self.assertTrue(processor.load_data())
        self.assertTrue(processor.process_transactions(self.transactions_file))
        return processor

    def test_whitespace_is_normalized_before_aggregation(self):
        processor = self._loaded_processor()

        metrics = processor.calculate_customer_metrics()

        self.assertEqual(metrics["category_breakdown"], {"books": 2, "food": 1})
        self.assertEqual(processor.customers["C002"]["join_date"], "2023-02-20")

    def test_reprocessing_does_not_double_count_customer_totals(self):
        processor = self._loaded_processor()

        self.assertTrue(processor.process_transactions(self.transactions_file))

        self.assertEqual(processor.customers["C001"]["total_spent"], 15.0)
        self.assertEqual(processor.customers["C001"]["transaction_count"], 2)
        self.assertEqual(len(processor.transactions), 3)

    def test_invalid_amount_does_not_partially_apply_batch(self):
        processor = self._loaded_processor()
        invalid_file = self.root / "invalid_transactions.csv"
        invalid_file.write_text(
            "transaction_id,customer_id,amount,date,category\n"
            "T100,C001,20.00,2024-02-01,books\n"
            "T101,C001,not-a-number,2024-02-02,books\n",
            encoding="utf-8",
        )

        self.assertFalse(processor.process_transactions(invalid_file))

        self.assertEqual(processor.customers["C001"]["total_spent"], 15.0)
        self.assertEqual(len(processor.transactions), 3)

    def test_csv_and_json_exports_are_readable(self):
        processor = self._loaded_processor()
        csv_output = self.root / "output" / "customers.csv"
        json_output = self.root / "output" / "customers.json"

        self.assertTrue(processor.export_customer_data(csv_output, "csv"))
        self.assertTrue(processor.export_customer_data(json_output, "json"))

        with csv_output.open(encoding="utf-8", newline="") as file:
            rows = list(csv.DictReader(file))
        exported_json = json.loads(json_output.read_text(encoding="utf-8"))
        self.assertEqual([row["customer_id"] for row in rows], ["C001", "C002"])
        self.assertEqual(exported_json["C001"]["transaction_count"], 2)

    def test_metrics_are_correct(self):
        processor = self._loaded_processor()

        metrics = processor.calculate_customer_metrics()

        self.assertEqual(metrics["total_customers"], 2)
        self.assertEqual(metrics["total_transactions"], 3)
        self.assertAlmostEqual(metrics["total_revenue"], 20.0)
        self.assertAlmostEqual(metrics["average_transaction_value"], 20.0 / 3)
        self.assertEqual(metrics["top_customers"][0]["customer_id"], "C001")


class PipelineRegressionTests(unittest.TestCase):
    def test_pipeline_does_not_claim_success_after_an_export_failure(self):
        """Reproduces the false-success defect visible in error.log."""
        processor = Mock()
        processor.load_data.return_value = True
        processor.process_transactions.return_value = True
        processor.generate_report.return_value = True
        processor.export_customer_data.side_effect = [True, False]

        with patch.object(process_data, "DataProcessor", return_value=processor):
            with self.assertLogs(process_data.logger, level="INFO") as captured:
                result = process_data.main()

        messages = "\n".join(captured.output)
        self.assertIs(result, False)
        self.assertNotIn("completed successfully", messages.lower())


if __name__ == "__main__":
    unittest.main(verbosity=2)

