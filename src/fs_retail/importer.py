"""Retail lumber CSV importer.

Imports retail lumber pricing from CSV files to PostgreSQL fsmd.pricing_observations.

CRITICAL: Species MUST be validated against ForestSource canonical species.
Records that cannot be mapped are REJECTED and logged.

Usage:
    from fs_retail import RetailCSVImporter, create_session

    session = create_session()
    importer = RetailCSVImporter(session)
    result = importer.import_csv(Path("prices.csv"))
"""

import csv
import re
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from uuid import uuid4

from loguru import logger
from sqlalchemy import text
from sqlalchemy.orm import Session

from fs_retail.species_linker import LinkResult, SpeciesLinker


@dataclass
class ImportResult:
    """Result of CSV import operation."""

    total_rows: int = 0
    imported: int = 0
    rejected: int = 0
    skipped: int = 0  # Duplicates or already exists
    errors: list[str] = field(default_factory=list)
    rejection_log: list[dict] = field(default_factory=list)

    @property
    def success_rate(self) -> float:
        """Calculate success rate as percentage."""
        if self.total_rows == 0:
            return 0.0
        return (self.imported / self.total_rows) * 100


@dataclass
class PriceRecord:
    """Parsed price record from CSV."""

    source_name: str
    species_raw: str
    species_from_source: str
    thickness: str
    grade: str
    price: float | None
    created_date: datetime | None
    row_number: int

    # Populated during validation
    species_id: str | None = None
    forestsource_species_id: str | None = None
    species_group_id: str | None = None
    match_confidence: float = 0.0
    match_type: str = ""


class RetailCSVImporter:
    """Import retail lumber pricing from CSV to PostgreSQL.

    Validates species against ForestSource canonical species via SpeciesLinker.
    Records that cannot be mapped are rejected and logged.

    Example:
        session = create_session()
        importer = RetailCSVImporter(session)

        # Validate only (no database writes)
        result = importer.import_csv(Path("prices.csv"), validate_only=True)
        print(f"Would import {result.imported} of {result.total_rows} records")

        # Dry run (shows what would happen)
        result = importer.import_csv(Path("prices.csv"), dry_run=True)

        # Full import
        result = importer.import_csv(Path("prices.csv"))
        print(f"Imported {result.imported} records")
    """

    # Default source_id pattern for retail sources
    SOURCE_ID_PREFIX = "retail_"

    # Market level for all retail imports
    MARKET_LEVEL = "retail"

    # Price unit for retail lumber (board feet)
    PRICE_UNIT = "USD_per_bdft"

    # Product form for lumber
    PRODUCT_FORM = "lumber"

    # Default country for retail lumber sources
    GEO_COUNTRY = "US"

    def __init__(self, session: Session, source_configs: dict | None = None):
        """Initialize importer with database session.

        Args:
            session: SQLAlchemy database session
            source_configs: Optional dict of source_name -> source_id mappings
        """
        self.session = session
        self.linker = SpeciesLinker(session)
        self.source_configs = source_configs or {}
        self._source_cache: dict[str, str] = {}

    def import_csv(
        self,
        csv_path: Path,
        dry_run: bool = False,
        validate_only: bool = False,
    ) -> ImportResult:
        """Import retail pricing data from CSV.

        Args:
            csv_path: Path to the CSV file
            dry_run: If True, don't commit to database
            validate_only: If True, only validate species (no import)

        Returns:
            ImportResult with counts and rejection details
        """
        result = ImportResult()

        if not csv_path.exists():
            result.errors.append(f"CSV file not found: {csv_path}")
            return result

        logger.info(f"Loading CSV from {csv_path}")
        records = self._parse_csv(csv_path)
        result.total_rows = len(records)
        logger.info(f"Parsed {len(records)} price records")

        # Phase 1: Validate ALL species first (BLOCKING)
        logger.info("Phase 1: Validating species...")
        validated, rejected = self._validate_species(records)

        result.rejection_log = [
            {
                "row": r.row_number,
                "source": r.source_name,
                "species_raw": r.species_raw,
                "species_from_source": r.species_from_source,
                "reason": "species_not_mapped",
            }
            for r in rejected
        ]
        result.rejected = len(rejected)

        if validate_only:
            result.imported = len(validated)
            self._print_validation_summary(validated, rejected)
            return result

        # Phase 2: Import validated records
        if dry_run:
            logger.info("Phase 2: DRY RUN - would import records")
            result.imported = len(validated)
            self._print_validation_summary(validated, rejected)
            return result

        logger.info(f"Phase 2: Importing {len(validated)} validated records...")

        # Pre-create all sources first to avoid repeated inserts
        unique_sources = {r.source_name for r in validated}
        for source_name in unique_sources:
            try:
                self._get_or_create_source(source_name)
                self.session.commit()
            except Exception as e:
                self.session.rollback()
                logger.warning(f"Error creating source {source_name}: {e}")

        for record in validated:
            try:
                success = self._insert_observation(record)
                if success:
                    result.imported += 1
                else:
                    result.skipped += 1
                # Commit after each successful insert to avoid transaction issues
                self.session.commit()
            except Exception as e:
                self.session.rollback()
                result.errors.append(f"Row {record.row_number}: {e}")
                logger.warning(f"Error inserting row {record.row_number}: {e}")

        logger.info(
            f"Import complete: {result.imported} imported, "
            f"{result.rejected} rejected, {result.skipped} skipped"
        )

        return result

    def _parse_csv(self, csv_path: Path) -> list[PriceRecord]:
        """Parse CSV file into PriceRecord objects.

        Expected columns:
            Source, Species (from Source), Species, Thickness, Grade, Price, Created
        """
        records = []

        with open(csv_path, "r", encoding="utf-8-sig") as f:
            reader = csv.DictReader(f)

            for row_num, row in enumerate(reader, start=2):  # Start at 2 (header is 1)
                # Parse price (remove $ and commas)
                price_str = row.get("Price", "").strip()
                price = self._parse_price(price_str)

                # Parse date
                created_str = row.get("Created", "").strip()
                created_date = self._parse_date(created_str)

                # Handle compound species (e.g., "Black Walnut,Walnut")
                species_raw = row.get("Species (from Source)", "").strip()
                species = row.get("Species", "").strip()

                # Use "Species" column if available, otherwise use "Species (from Source)"
                species_to_match = species if species else species_raw

                record = PriceRecord(
                    source_name=row.get("Source", "").strip(),
                    species_raw=species_raw,
                    species_from_source=species_to_match,
                    thickness=row.get("Thickness", "").strip(),
                    grade=row.get("Grade", "").strip(),
                    price=price,
                    created_date=created_date,
                    row_number=row_num,
                )
                records.append(record)

        return records

    def _parse_price(self, price_str: str) -> float | None:
        """Parse price string to float."""
        if not price_str:
            return None
        # Remove $ and commas
        cleaned = re.sub(r"[$,]", "", price_str)
        try:
            return float(cleaned)
        except ValueError:
            return None

    def _parse_date(self, date_str: str) -> datetime | None:
        """Parse date string to datetime."""
        if not date_str:
            return None

        # Try common formats
        formats = [
            "%Y-%m-%d",
            "%m/%d/%Y",
            "%m/%d/%y",
            "%Y-%m-%dT%H:%M:%S",
            "%Y-%m-%dT%H:%M:%S.%fZ",
        ]

        for fmt in formats:
            try:
                return datetime.strptime(date_str, fmt)
            except ValueError:
                continue

        return None

    def _validate_species(
        self, records: list[PriceRecord]
    ) -> tuple[list[PriceRecord], list[PriceRecord]]:
        """Validate species for all records.

        Returns:
            Tuple of (validated records, rejected records)
        """
        validated = []
        rejected = []

        # Get unique species to match
        unique_species = {r.species_from_source for r in records if r.species_from_source}

        # Handle compound species (comma-separated)
        species_to_match = set()
        for species in unique_species:
            if "," in species:
                # For compound species, just use the first part for matching
                parts = [p.strip() for p in species.split(",")]
                species_to_match.add(parts[0])
            else:
                species_to_match.add(species)

        # Batch link species
        logger.info(f"Linking {len(species_to_match)} unique species...")
        link_results = self.linker.link_batch(list(species_to_match))

        # Apply results to records
        for record in records:
            species_key = record.species_from_source

            # For compound species, use first part
            if "," in species_key:
                species_key = species_key.split(",")[0].strip()

            link_result = link_results.get(species_key)

            if link_result and (
                link_result.forestsource_species_id or link_result.group_id
            ):
                # Valid species match
                record.species_id = link_result.species_id
                record.forestsource_species_id = link_result.forestsource_species_id
                record.species_group_id = link_result.group_id
                record.match_confidence = link_result.confidence
                record.match_type = link_result.match_type
                validated.append(record)
            else:
                # No valid match - REJECT
                rejected.append(record)

        return validated, rejected

    def _get_or_create_source(self, source_name: str) -> str:
        """Get or create source_id for a seller name.

        Returns source_id string.
        """
        if source_name in self._source_cache:
            return self._source_cache[source_name]

        # Check if configured
        if source_name in self.source_configs:
            source_id = self.source_configs[source_name]
        else:
            # Generate source_id from name
            source_id = self._generate_source_id(source_name)

        # Ensure source exists in database
        # Note: Using 'api' type since the DB constraint doesn't have 'retail_web'
        self.session.execute(
            text(
                """
            INSERT INTO fsmd.sources (source_id, name, type, cadence, access, parser)
            VALUES (:source_id, :name, 'api', 'weekly', 'public', 'retail_csv')
            ON CONFLICT (source_id) DO UPDATE SET
                name = EXCLUDED.name,
                updated_at = NOW()
            """
            ),
            {"source_id": source_id, "name": source_name},
        )

        self._source_cache[source_name] = source_id
        return source_id

    def _generate_source_id(self, source_name: str) -> str:
        """Generate source_id from source name."""
        # Normalize: lowercase, replace spaces with underscore, remove special chars
        normalized = source_name.lower()
        normalized = re.sub(r"[^a-z0-9\s]", "", normalized)
        normalized = re.sub(r"\s+", "_", normalized.strip())
        return f"{self.SOURCE_ID_PREFIX}{normalized}"

    def _insert_observation(self, record: PriceRecord) -> bool:
        """Insert a single pricing observation.

        Returns True if inserted, False if skipped (duplicate).
        """
        source_id = self._get_or_create_source(record.source_name)

        # Prepare observation data
        effective_date = record.created_date or datetime.now()
        effective_period = effective_date.strftime("%Y-%m")

        # Map thickness to product_dimension
        product_dimension = self._normalize_thickness(record.thickness)

        # Map grade to product_grade
        product_grade = self._normalize_grade(record.grade)

        # Skip if no price
        if record.price is None:
            return False

        try:
            # Use ON CONFLICT on columns instead of constraint name
            # since idx_pricing_dedup is an index, not a constraint
            self.session.execute(
                text(
                    """
                INSERT INTO fsmd.pricing_observations (
                    obs_id, source_id,
                    effective_date, effective_period,
                    market_level, product_form, product_dimension, product_grade,
                    species_raw, species_id, forestsource_species_id, species_group,
                    price_avg, price_unit, currency,
                    geo_country, confidence, mapping_quality
                ) VALUES (
                    :obs_id, :source_id,
                    :effective_date, :effective_period,
                    :market_level, :product_form, :product_dimension, :product_grade,
                    :species_raw, :species_id, :forestsource_species_id, :species_group,
                    :price_avg, :price_unit, :currency,
                    :geo_country, :confidence, :mapping_quality
                )
                ON CONFLICT DO NOTHING
                """
                ),
                {
                    "obs_id": str(uuid4()),
                    "source_id": source_id,
                    "effective_date": effective_date,
                    "effective_period": effective_period,
                    "market_level": self.MARKET_LEVEL,
                    "product_form": self.PRODUCT_FORM,
                    "product_dimension": product_dimension,
                    "product_grade": product_grade,
                    "species_raw": record.species_raw,
                    "species_id": record.species_id,
                    "forestsource_species_id": record.forestsource_species_id,
                    "species_group": record.species_group_id,
                    "price_avg": record.price,
                    "price_unit": self.PRICE_UNIT,
                    "currency": "USD",
                    "geo_country": self.GEO_COUNTRY,
                    "confidence": record.match_confidence,
                    "mapping_quality": (
                        "exact" if record.match_type in ("alias", "exact")
                        else "approximate" if record.match_type in ("transform", "group")
                        else "inferred"
                    ),
                },
            )
            return True
        except Exception as e:
            logger.debug(f"Insert error: {e}")
            return False

    def _normalize_thickness(self, thickness: str) -> str | None:
        """Normalize thickness to standard format."""
        if not thickness:
            return None

        # Common formats: "4/4", "8/4", "1 in", "2 inch"
        thickness = thickness.strip().lower()

        # Already in X/4 format
        if re.match(r"^\d+/\d+$", thickness):
            return thickness.upper()

        # Convert "1 in" or "1 inch" to "4/4"
        inch_match = re.match(r"(\d+(?:\.\d+)?)\s*(?:in(?:ch)?|\")", thickness)
        if inch_match:
            inches = float(inch_match.group(1))
            quarters = int(inches * 4)
            return f"{quarters}/4"

        return thickness

    def _normalize_grade(self, grade: str) -> str | None:
        """Normalize lumber grade to standard format."""
        if not grade:
            return None

        grade = grade.strip().upper()

        # Common grade mappings
        grade_map = {
            "FAS": "FAS",
            "F1F": "FAS",
            "SELECT": "SEL",
            "SEL": "SEL",
            "#1 COMMON": "#1C",
            "1 COMMON": "#1C",
            "#1C": "#1C",
            "1C": "#1C",
            "#2 COMMON": "#2C",
            "2 COMMON": "#2C",
            "#2C": "#2C",
            "2C": "#2C",
            "RUSTIC": "RUSTIC",
            "UTILITY": "UTIL",
        }

        return grade_map.get(grade, grade)

    def _print_validation_summary(
        self,
        validated: list[PriceRecord],
        rejected: list[PriceRecord],
    ) -> None:
        """Print validation summary."""
        print("\n" + "=" * 60)
        print("SPECIES VALIDATION SUMMARY")
        print("=" * 60)

        print(f"\nValidated: {len(validated)}")
        print(f"Rejected:  {len(rejected)}")

        if rejected:
            print("\n" + "-" * 60)
            print("REJECTED RECORDS (species not mapped):")
            print("-" * 60)

            # Group by species
            by_species: dict[str, list[PriceRecord]] = {}
            for r in rejected:
                key = r.species_from_source
                if key not in by_species:
                    by_species[key] = []
                by_species[key].append(r)

            for species, records in sorted(by_species.items()):
                sources = {r.source_name for r in records}
                print(f"  {species!r} ({len(records)} records)")
                print(f"    Sources: {', '.join(sorted(sources))}")

        print("\n" + "=" * 60)
