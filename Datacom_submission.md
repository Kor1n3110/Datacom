# Datacom Data Processing Submission

This single Markdown file contains the three required submission artifacts.

## 1. `process_data_final.py`

```python
#!/usr/bin/env python3
"""Reliable customer transaction processing and report generation."""

from __future__ import annotations

import csv
import json
import logging
from collections import Counter, defaultdict
from datetime import datetime, timezone
from heapq import nlargest
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Union


logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

PathLike = Union[str, Path]


class DataProcessor:
    """Load customer data, aggregate transactions, and generate reports."""

    CUSTOMER_FIELDS = ("customer_id", "name", "email", "join_date")
    TRANSACTION_FIELDS = (
        "transaction_id",
        "customer_id",
        "amount",
        "date",
        "category",
    )

    def __init__(self, input_file: PathLike):
        self.input_file = Path(input_file)
        self.customers: Dict[str, Dict[str, Any]] = {}
        self.transactions: List[Dict[str, Any]] = []

    @staticmethod
    def _validate_columns(
        fieldnames: Optional[List[str]], required: tuple[str, ...], source: Path
    ) -> None:
        available = set(fieldnames or [])
        missing = set(required) - available
        if missing:
            missing_text = ", ".join(sorted(missing))
            raise ValueError(f"{source} is missing required columns: {missing_text}")

    def load_data(self) -> bool:
        """Load customers from CSV, replacing any data loaded previously."""
        try:
            loaded: Dict[str, Dict[str, Any]] = {}
            with self.input_file.open("r", encoding="utf-8-sig", newline="") as file:
                reader = csv.DictReader(file)
                self._validate_columns(
                    reader.fieldnames, self.CUSTOMER_FIELDS, self.input_file
                )

                for line_number, raw_row in enumerate(reader, start=2):
                    row = {key: (value or "").strip() for key, value in raw_row.items()}
                    customer_id = row["customer_id"]
                    if not customer_id:
                        raise ValueError(
                            f"{self.input_file}:{line_number} has an empty customer_id"
                        )
                    if customer_id in loaded:
                        raise ValueError(
                            f"{self.input_file}:{line_number} has duplicate customer_id "
                            f"{customer_id!r}"
                        )

                    loaded[customer_id] = {
                        "name": row["name"],
                        "email": row["email"],
                        "join_date": row["join_date"],
                        "total_spent": 0.0,
                        "transaction_count": 0,
                    }

            self.customers = loaded
            self.transactions = []
            logger.info("Loaded %d customers", len(self.customers))
            return True
        except (OSError, UnicodeError, ValueError, csv.Error) as exc:
            logger.error("Error loading customer data from %s: %s", self.input_file, exc)
            return False

    def process_transactions(self, transaction_file: PathLike) -> bool:
        """Parse and aggregate transactions in O(T) time using dictionary lookups.

        Work is staged before the instance is updated, so a malformed row cannot
        leave half-applied totals. Calling the method again replaces the previous
        transaction batch instead of double-counting it.
        """
        source = Path(transaction_file)
        try:
            parsed: List[Dict[str, Any]] = []
            totals: Dict[str, List[Union[float, int]]] = defaultdict(
                lambda: [0.0, 0]
            )

            with source.open("r", encoding="utf-8-sig", newline="") as file:
                reader = csv.DictReader(file)
                self._validate_columns(reader.fieldnames, self.TRANSACTION_FIELDS, source)

                for line_number, raw_row in enumerate(reader, start=2):
                    row = {key: (value or "").strip() for key, value in raw_row.items()}
                    try:
                        amount = float(row["amount"])
                    except ValueError as exc:
                        raise ValueError(
                            f"{source}:{line_number} has invalid amount "
                            f"{row['amount']!r}"
                        ) from exc

                    transaction = {
                        "transaction_id": row["transaction_id"],
                        "customer_id": row["customer_id"],
                        "amount": amount,
                        "date": row["date"],
                        "category": row["category"],
                    }
                    parsed.append(transaction)

                    customer_id = transaction["customer_id"]
                    if customer_id in self.customers:
                        totals[customer_id][0] += amount
                        totals[customer_id][1] += 1
                    else:
                        logger.warning(
                            "Transaction %s references unknown customer %s",
                            transaction["transaction_id"],
                            customer_id,
                        )

            for customer_id, customer in self.customers.items():
                total_spent, transaction_count = totals.get(customer_id, (0.0, 0))
                customer["total_spent"] = total_spent
                customer["transaction_count"] = transaction_count
            self.transactions = parsed

            logger.info("Processed %d transactions", len(self.transactions))
            return True
        except (OSError, UnicodeError, ValueError, csv.Error) as exc:
            logger.error("Error processing transactions from %s: %s", source, exc)
            return False

    def calculate_customer_metrics(self) -> Dict[str, Any]:
        """Return summary metrics for the currently loaded data."""
        if not self.customers:
            logger.error("No customer data available")
            return {}

        total_revenue = sum(
            customer["total_spent"] for customer in self.customers.values()
        )
        total_transactions = len(self.transactions)

        top_customers = nlargest(
            10,
            self.customers.items(),
            key=lambda item: item[1]["total_spent"],
        )

        return {
            "total_customers": len(self.customers),
            "total_transactions": total_transactions,
            "total_revenue": total_revenue,
            "average_transaction_value": (
                total_revenue / total_transactions if total_transactions else 0.0
            ),
            "top_customers": [
                {"customer_id": customer_id, **data}
                for customer_id, data in top_customers
            ],
            "category_breakdown": dict(
                Counter(transaction["category"] for transaction in self.transactions)
            ),
        }

    def find_matches(
        self, search_term: str, field: str = "name"
    ) -> List[Dict[str, Any]]:
        """Return customers whose selected field contains the search text."""
        needle = search_term.casefold()
        return [
            {"customer_id": customer_id, **customer}
            for customer_id, customer in self.customers.items()
            if field in customer and needle in str(customer[field]).casefold()
        ]

    def _customer_rows(self) -> List[Dict[str, Any]]:
        return [
            {"customer_id": customer_id, **customer}
            for customer_id, customer in self.customers.items()
        ]

    @staticmethod
    def _write_json(output_file: Path, data: Mapping[str, Any]) -> None:
        output_file.parent.mkdir(parents=True, exist_ok=True)
        with output_file.open("w", encoding="utf-8", newline="") as file:
            json.dump(data, file, indent=2, ensure_ascii=False)
            file.write("\n")

    def generate_report(self, report_type: str, output_file: PathLike) -> bool:
        """Generate a customer, metrics, or transaction JSON report."""
        destination = Path(output_file)
        generated_at = datetime.now(timezone.utc).isoformat()

        if report_type == "customer_summary":
            report_data = {
                "generated_at": generated_at,
                "customers": self._customer_rows(),
            }
        elif report_type == "metrics":
            report_data = {
                "generated_at": generated_at,
                "metrics": self.calculate_customer_metrics(),
            }
        elif report_type == "transactions":
            report_data = {
                "generated_at": generated_at,
                "transactions": self.transactions,
            }
        else:
            logger.error("Unknown report type: %s", report_type)
            return False

        try:
            self._write_json(destination, report_data)
            logger.info("Generated %s report: %s", report_type, destination)
            return True
        except (OSError, TypeError, ValueError) as exc:
            logger.error("Error generating %s report: %s", report_type, exc)
            return False

    def export_customer_data(
        self, output_file: PathLike, file_format: str = "csv", **legacy_options: Any
    ) -> bool:
        """Export customers as CSV or JSON.

        The legacy ``format=`` keyword remains accepted for compatibility, while
        avoiding use of ``format`` as a parameter name.
        """
        if "format" in legacy_options:
            file_format = legacy_options.pop("format")
        if legacy_options:
            unsupported = ", ".join(sorted(legacy_options))
            logger.error("Unsupported export options: %s", unsupported)
            return False

        destination = Path(output_file)
        normalized_format = file_format.casefold()
        try:
            destination.parent.mkdir(parents=True, exist_ok=True)
            if normalized_format == "csv":
                fieldnames = [
                    "customer_id",
                    "name",
                    "email",
                    "join_date",
                    "total_spent",
                    "transaction_count",
                ]
                with destination.open(
                    "w", encoding="utf-8", newline=""
                ) as file:
                    writer = csv.DictWriter(file, fieldnames=fieldnames)
                    writer.writeheader()
                    writer.writerows(self._customer_rows())
            elif normalized_format == "json":
                self._write_json(destination, self.customers)
            else:
                logger.error("Unsupported format: %s", file_format)
                return False

            logger.info("Exported customer data to %s", destination)
            return True
        except (OSError, TypeError, ValueError, csv.Error) as exc:
            logger.error("Error exporting customer data to %s: %s", destination, exc)
            return False


def run_pipeline(
    customer_file: PathLike = "customers.csv",
    transaction_file: PathLike = "transactions.csv",
    output_directory: PathLike = ".",
) -> bool:
    """Run the full pipeline and return whether every required step succeeded."""
    processor = DataProcessor(customer_file)
    if not processor.load_data():
        logger.error("Pipeline stopped: failed to load customer data")
        return False
    if not processor.process_transactions(transaction_file):
        logger.error("Pipeline stopped: failed to process transactions")
        return False

    output_dir = Path(output_directory)
    operations = (
        ("customer_summary report", processor.generate_report,
         ("customer_summary", output_dir / "customer_summary.json")),
        ("metrics report", processor.generate_report,
         ("metrics", output_dir / "metrics.json")),
        ("transactions report", processor.generate_report,
         ("transactions", output_dir / "transactions.json")),
        ("customer CSV export", processor.export_customer_data,
         (output_dir / "customers_export.csv", "csv")),
        ("customer JSON export", processor.export_customer_data,
         (output_dir / "customers_export.json", "json")),
    )

    for description, operation, arguments in operations:
        if not operation(*arguments):
            logger.error("Pipeline stopped: failed to create %s", description)
            return False

    logger.info("Data processing completed successfully")
    return True


def main() -> bool:
    """Run the pipeline with the legacy default file names."""
    return run_pipeline()


if __name__ == "__main__":
    raise SystemExit(0 if main() else 1)
```

## 2. `TEST_CASES.py`

```python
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
```

## 3. `DEBUG_LOG.md`

# Debugging and Refactoring Log

## Project context

The task was to understand an unfamiliar customer analytics script, investigate
the supplied failure log, write regression tests, fix the confirmed defects,
improve reliability and performance, and verify the result with the supplied
CSV files.

The files examined were:

- `process_data.py` — the legacy implementation.
- `error.log` — a sample production log.
- `customers.csv` and `transactions.csv` — sample input data.

The AI's suggestions were treated as hypotheses. Each important claim was
checked against the source code or by executing a test.

## Step 1 — Understand the codebase

### Key prompt

> This is a legacy Python script. Please provide a high-level summary of what
> it is supposed to do. Then break down the explanation function by function,
> including inputs, outputs, side effects, and possible complexity or
> performance concerns.

### AI response (useful extract)

The script implements a sequential customer analytics pipeline:

1. Load customer rows into an in-memory dictionary keyed by `customer_id`.
2. Load transactions, store every transaction, and update each matching
   customer's total spend and transaction count.
3. Calculate totals, an average transaction value, the ten highest-spending
   customers, and a category breakdown.
4. Search customers by a selected field.
5. Generate three JSON reports and export customer data to CSV and JSON.

Function-by-function summary:

| Function | Input | Output | Main side effects / concerns |
|---|---|---|---|
| `DataProcessor.__init__` | Customer CSV path | New processor | Creates mutable in-memory dictionaries/lists. |
| `load_data` | Uses the path from `__init__` | `bool` | Reads a file and mutates `customers`; catches every exception and loses detailed failure context. |
| `process_transactions` | Transaction CSV path | `bool` | Appends transactions and updates customer totals. A failed row can leave earlier rows partially applied, and calling it twice double-counts data. |
| `calculate_customer_metrics` | Current object state | Metrics dictionary | Fully sorts all customers for a top-10 result (`O(C log C)`) and manually counts categories. |
| `find_matches` | Search text and field | List of customers | Linear substring scan (`O(C)`), appropriate without a specialised search index. |
| `generate_report` | Report type and output path | `bool` | Writes JSON. The customer summary omits the customer ID because only dictionary values are exported. |
| `export_customer_data` | Output path and format | `bool` | Writes CSV/JSON. It derives the CSV schema from the first record and does not create parent directories. |
| `main` | None | `None` | Reads and writes fixed relative paths. It ignores report/export return values and can log success after a failed output. |

Other concerns identified:

- CSV values are not trimmed. The supplied data contains `books `, which is
  counted separately from `books`.
- Files do not specify an encoding.
- Invalid amounts can leave partially updated state.
- Broad `except Exception` blocks make diagnosis harder.
- The supplied implementation already uses a dictionary lookup for
  transactions; there is no nested customer/transaction loop to replace.

### My annotation

I used this explanation to form a mental model before changing anything. I
also checked the performance claim in the task against the actual source. The
source did not contain the described nested loop, so I did not invent one.

## Step 2 — Diagnose the reported failure

### Key prompt

> Given `export_customer_data`, `main`, and the full supplied error log, what is
> the most likely root cause? Explain the reasoning using the code and log, and
> distinguish confirmed facts from assumptions.

The important log lines were:

```text
ERROR - Error exporting data: 'dict' object has no attribute 'keys'
ERROR - Data processing completed successfully
```

### AI response (useful extract)

The second line exposes a confirmed control-flow bug: `main()` does not check
the return value from either export call, so it always logs success after the
load and transaction stages, even when an output fails.

The first line cannot be produced by the supplied code and data:

- The CSV branch calls `.keys()` on the first customer record, which is created
  by `load_data` as a normal Python dictionary. A normal dictionary has a
  `keys()` method.
- The log says the CSV export succeeded and the following JSON export failed.
  The JSON branch does not call `.keys()` at all.
- Direct execution of the supplied version with the supplied CSV files made
  both exports successfully.

The evidence therefore indicates version/configuration drift: the production
code that created `error.log`, or its runtime data, differed from the submitted
script. The exact `.keys()` root cause cannot be responsibly inferred without
that deployed version or a traceback. The confirmed defect that can be fixed
from the supplied artefacts is the false-success handling in `main()`.

### My annotation

This was an important human-oversight checkpoint. An initial error message is
not enough to justify a code change when its claimed execution path conflicts
with the source. I retained the discrepancy in this log instead of presenting
an unverified explanation as fact.

## Step 3 — Write tests that expose the defects

### Key prompt

> Write `unittest` regression tests that prove the pipeline must return failure
> and must not log "completed successfully" when the second export fails. Add
> focused tests for whitespace normalisation, repeat processing, partial state
> after a malformed amount, metrics, and readable CSV/JSON exports. Allow the
> same test file to target the original script for before/after evidence.

### AI response (useful extract)

The generated `TEST_CASES.py` accepts `PROCESS_DATA_PATH` to load the legacy
file; otherwise it imports `process_data_final`. The pipeline regression test
uses a mock processor whose first export succeeds and second export fails. It
then asserts that `main()` returns exactly `False` and that no success message
is logged.

The remaining tests use temporary CSV files and verify observable behaviour,
not implementation details.

### Test result against the original script

```text
Ran 6 tests
FAILED (failures=5, errors=1)
```

The failures confirmed:

- The pipeline returned `None` and logged success after the mocked export
  failure.
- Reprocessing doubled transaction totals and the stored transaction list.
- A malformed later row left an earlier amount partially applied.
- Trailing spaces split one category into two categories.
- Exporting to a new parent directory failed.
- The old top-customer shape was inconsistent with the new report-friendly
  schema.

### My annotation

The false-success test is the regression test tied directly to `error.log`.
The other tests document additional defects discovered while inspecting and
executing the supplied inputs.

## Step 4 — Refactor and fix

### Key prompt

> Refactor the processor to make the confirmed regression test pass, prevent
> partial and duplicate updates, normalise CSV input, and improve performance.
> Preserve the public class workflow and both export formats. Use dictionary
> aggregation and avoid sorting every customer when only the top ten are
> needed. Do not hide output failures.

### AI response (useful extract)

The refactored script:

- stages parsed transactions and per-customer totals in dictionaries, then
  commits them only after the complete file validates (`O(T)` processing);
- replaces an earlier transaction batch rather than adding it again;
- trims all CSV fields and reads UTF-8 (including files with a BOM);
- validates required columns, customer IDs, duplicate IDs, and numeric amounts;
- uses `Counter` for categories;
- uses `heapq.nlargest(10, ...)`, reducing top-10 selection from
  `O(C log C)` sorting to `O(C log 10)`;
- includes `customer_id` in customer summary/top-customer records;
- uses fixed CSV field names and creates output directories;
- checks every report and export operation, stops on failure, returns `False`,
  and logs success only after all five outputs succeed;
- narrows exception handling and adds useful context to error messages.

### My annotation

The task suggested replacing nested loops with a dictionary lookup, but the
submitted transaction function already had that lookup. The final refactor
keeps linear transaction processing and improves the actual remaining hot
spot: full sorting for a ten-item result.

## Step 5 — Verify the final result

### Final unit-test result

```text
Ran 6 tests in 0.981s
OK
```

### End-to-end run with the supplied CSV files

```text
pipeline_ok = True
outputs = customer_summary.json, customers_export.csv,
          customers_export.json, metrics.json, transactions.json
total_customers = 5
total_transactions = 10
total_revenue = 1282.24
category_breakdown = {
  "electronics": 3,
  "clothing": 3,
  "food": 2,
  "books": 2
}
```

The two book transactions are now correctly combined despite trailing
whitespace in the supplied transaction CSV.

## Conclusion

The final implementation fixes the reproducible false-success bug, prevents
duplicate and partial state, normalises the provided data, makes output errors
visible to the caller, and improves top-customer selection complexity. The
specific `.keys()` exception in the historic log remains evidence of a
different deployed version or runtime state; a full traceback and that exact
version would be required to diagnose it further.


