"""Tests for the RetailCSVImporter."""

import csv
from datetime import datetime
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from fs_retail.importer import ImportResult, PriceRecord, RetailCSVImporter


class TestPriceRecord:
    """Tests for PriceRecord dataclass."""

    def test_create_price_record(self):
        record = PriceRecord(
            source_name="Test Lumber Co",
            species_raw="Red Oak",
            species_from_source="Red Oak",
            thickness="4/4",
            grade="FAS",
            price=12.50,
            created_date=datetime(2024, 1, 15),
            row_number=2,
        )

        assert record.source_name == "Test Lumber Co"
        assert record.species_raw == "Red Oak"
        assert record.price == 12.50
        assert record.row_number == 2
        assert record.species_id is None  # Not populated until validation


class TestImportResult:
    """Tests for ImportResult dataclass."""

    def test_success_rate_calculation(self):
        result = ImportResult(total_rows=100, imported=75, rejected=25)
        assert result.success_rate == 75.0

    def test_success_rate_zero_rows(self):
        result = ImportResult(total_rows=0, imported=0, rejected=0)
        assert result.success_rate == 0.0


class TestRetailCSVImporter:
    """Tests for RetailCSVImporter class."""

    def test_parse_price(self):
        """Test price string parsing."""
        importer = MagicMock(spec=RetailCSVImporter)
        importer._parse_price = RetailCSVImporter._parse_price

        assert importer._parse_price(importer, "$12.50") == 12.50
        assert importer._parse_price(importer, "12.50") == 12.50
        assert importer._parse_price(importer, "$1,234.56") == 1234.56
        assert importer._parse_price(importer, "") is None
        assert importer._parse_price(importer, "invalid") is None

    def test_parse_date(self):
        """Test date string parsing."""
        importer = MagicMock(spec=RetailCSVImporter)
        importer._parse_date = RetailCSVImporter._parse_date

        # ISO format
        result = importer._parse_date(importer, "2024-01-15")
        assert result == datetime(2024, 1, 15)

        # US format
        result = importer._parse_date(importer, "01/15/2024")
        assert result == datetime(2024, 1, 15)

        # Empty
        assert importer._parse_date(importer, "") is None

        # Invalid
        assert importer._parse_date(importer, "invalid") is None

    def test_normalize_thickness(self):
        """Test thickness normalization."""
        importer = MagicMock(spec=RetailCSVImporter)
        importer._normalize_thickness = RetailCSVImporter._normalize_thickness

        assert importer._normalize_thickness(importer, "4/4") == "4/4"
        assert importer._normalize_thickness(importer, "8/4") == "8/4"
        assert importer._normalize_thickness(importer, "1 in") == "4/4"
        assert importer._normalize_thickness(importer, "2 inch") == "8/4"
        assert importer._normalize_thickness(importer, "") is None

    def test_normalize_grade(self):
        """Test grade normalization."""
        importer = MagicMock(spec=RetailCSVImporter)
        importer._normalize_grade = RetailCSVImporter._normalize_grade

        assert importer._normalize_grade(importer, "FAS") == "FAS"
        assert importer._normalize_grade(importer, "Select") == "SEL"
        assert importer._normalize_grade(importer, "#1 Common") == "#1C"
        assert importer._normalize_grade(importer, "1 Common") == "#1C"
        assert importer._normalize_grade(importer, "") is None

    def test_generate_source_id(self):
        """Test source ID generation."""
        importer = MagicMock(spec=RetailCSVImporter)
        importer.SOURCE_ID_PREFIX = "retail_"
        importer._generate_source_id = RetailCSVImporter._generate_source_id

        assert importer._generate_source_id(importer, "Test Lumber Co") == "retail_test_lumber_co"
        assert importer._generate_source_id(importer, "Bob's Wood Shop") == "retail_bobs_wood_shop"


class TestCSVParsing:
    """Tests for CSV file parsing."""

    def test_parse_csv_file(self, tmp_path: Path):
        """Test parsing a sample CSV file."""
        # Create sample CSV
        csv_file = tmp_path / "prices.csv"
        with open(csv_file, "w", newline="") as f:
            writer = csv.writer(f)
            writer.writerow(["Source", "Species (from Source)", "Species", "Thickness", "Grade", "Price", "Created"])
            writer.writerow(["Test Lumber", "Red Oak", "Red Oak", "4/4", "FAS", "$12.50", "2024-01-15"])
            writer.writerow(["Test Lumber", "White Oak", "White Oak", "8/4", "Select", "$15.00", "2024-01-15"])

        # Mock the importer without database
        with patch("fs_retail.importer.SpeciesLinker"):
            session = MagicMock()
            importer = RetailCSVImporter(session)
            records = importer._parse_csv(csv_file)

        assert len(records) == 2
        assert records[0].source_name == "Test Lumber"
        assert records[0].species_from_source == "Red Oak"
        assert records[0].price == 12.50
        assert records[0].row_number == 2

        assert records[1].species_from_source == "White Oak"
        assert records[1].price == 15.00
        assert records[1].row_number == 3


@pytest.fixture
def sample_csv(tmp_path: Path) -> Path:
    """Create a sample CSV file for testing."""
    csv_file = tmp_path / "sample_prices.csv"
    with open(csv_file, "w", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(["Source", "Species (from Source)", "Species", "Thickness", "Grade", "Price", "Created"])
        writer.writerow(["Test Lumber", "Red Oak", "Red Oak", "4/4", "FAS", "$12.50", "2024-01-15"])
        writer.writerow(["Test Lumber", "Unknown Species", "Unknown Species", "4/4", "FAS", "$10.00", "2024-01-15"])
    return csv_file
