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

