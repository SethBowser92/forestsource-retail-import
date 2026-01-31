#!/usr/bin/env python3
"""Retail lumber pricing species audit.

Validates species names from retail CSV against the database species tables.
Reports matched, unmatched, and low-confidence species.

Usage:
    python scripts/audit_species.py --csv ~/Downloads/'Prices-All Lumber Prices.csv'
    python scripts/audit_species.py --csv ~/Downloads/'Prices-All Lumber Prices.csv' --output report.json
"""

import argparse
import csv
import json
import sys
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path

from sqlalchemy import create_engine, text

# Try to import from installed package first, fall back to environment
try:
    from fs_retail.config import get_settings
except ImportError:
    import os
    class Settings:
        database_url = os.environ.get(
            "FS_RETAIL_DATABASE_URL",
            "postgresql://postgres:postgres@localhost:5432/postgres"
        )
    def get_settings():
        return Settings()


@dataclass
class AuditResult:
    """Result of species audit."""

    total_unique_species: int
    matched_count: int
    unmatched_count: int
    low_confidence_count: int
    matched: list[dict]
    unmatched: list[str]
    low_confidence: list[dict]
    compound_species: list[str]


def normalize_for_lookup(name: str) -> str:
    """Normalize species name for lookup (alphanumeric only, lowercase)."""
    import re
    name = name.lower().strip()
    # Remove common suffixes
    name = re.sub(r"\s+(group|spp\.?|sp\.?|logs?|lumber|timber|wood)$", "", name, flags=re.IGNORECASE)
    return re.sub(r"[^a-zA-Z0-9]", "", name)


def extract_species_from_csv(csv_path: Path) -> tuple[set[str], dict[str, int]]:
    """Extract unique species and their counts from retail pricing CSV.

    Returns:
        Tuple of (unique species set, species -> count dict)
    """
    species_counts: dict[str, int] = defaultdict(int)

    with open(csv_path, "r", encoding="utf-8-sig") as f:
        reader = csv.DictReader(f)
        for row in reader:
            species = row.get("Species", "").strip()
            if species:
                species_counts[species] += 1

    return set(species_counts.keys()), dict(species_counts)


def match_species_from_db(engine, species_name: str) -> dict | None:
    """Match a species name against database aliases and nodes."""
    normalized = normalize_for_lookup(species_name)

    with engine.connect() as conn:
        # Check species aliases
        result = conn.execute(
            text("""
                SELECT sa.alias, sa.confidence, sn.species_id, sn.common_name,
                       sn.forestsource_species_id
                FROM fsmd.species_alias sa
                JOIN fsmd.species_node sn ON sa.species_id = sn.species_id
                WHERE sa.alias_normalized = :normalized
            """),
            {"normalized": normalized}
        )
        row = result.fetchone()
        if row:
            return {
                "matched_name": row[3],  # common_name
                "species_id": str(row[2]) if row[2] else None,
                "forestsource_species_id": str(row[4]) if row[4] else None,
                "confidence": float(row[1]) if row[1] else 1.0,
                "match_type": "alias",
            }

        # Check species groups
        result = conn.execute(
            text("""
                SELECT ga.alias, ga.confidence, g.group_id, g.name
                FROM fsmd.species_group_alias ga
                JOIN fsmd.species_group g ON ga.group_id = g.group_id
                WHERE ga.alias_normalized = :normalized
            """),
            {"normalized": normalized}
        )
        row = result.fetchone()
        if row:
            return {
                "matched_name": row[3],  # group name
                "species_id": None,
                "species_group_id": row[2],
                "forestsource_species_id": None,
                "confidence": float(row[1]) if row[1] else 0.8,
                "match_type": "group",
            }

    return None


def audit_species(
    engine,
    species_set: set[str],
    species_counts: dict[str, int],
    confidence_threshold: float = 0.85,
) -> AuditResult:
    """Audit species against database species tables.

    Args:
        engine: SQLAlchemy engine
        species_set: Set of unique species names
        species_counts: Dict mapping species -> occurrence count
        confidence_threshold: Minimum confidence for "good" match

    Returns:
        AuditResult with categorized species
    """
    matched = []
    unmatched = []
    low_confidence = []
    compound_species = []

    for species in sorted(species_set):
        # Check for compound species (contains comma)
        if "," in species:
            compound_species.append(species)
            # For audit, just use the first part
            parts = [p.strip() for p in species.split(",")]
            species_to_match = parts[0]
        else:
            species_to_match = species

        result = match_species_from_db(engine, species_to_match)

        if result and (result.get("species_id") or result.get("species_group_id")):
            entry = {
                "raw": species,
                "matched_name": result["matched_name"],
                "species_id": result.get("species_id"),
                "species_group_id": result.get("species_group_id"),
                "forestsource_species_id": result.get("forestsource_species_id"),
                "confidence": result["confidence"],
                "match_type": result["match_type"],
                "occurrences": species_counts.get(species, 0),
            }

            if result["confidence"] < confidence_threshold:
                low_confidence.append(entry)
            else:
                matched.append(entry)
        else:
            unmatched.append(species)

    return AuditResult(
        total_unique_species=len(species_set),
        matched_count=len(matched),
        unmatched_count=len(unmatched),
        low_confidence_count=len(low_confidence),
        matched=matched,
        unmatched=unmatched,
        low_confidence=low_confidence,
        compound_species=compound_species,
    )


def print_report(result: AuditResult, verbose: bool = False) -> None:
    """Print human-readable audit report."""
    print("\n" + "=" * 70)
    print("RETAIL LUMBER SPECIES AUDIT REPORT")
    print("=" * 70)

    print(f"\nTotal unique species: {result.total_unique_species}")
    print(f"  Matched:            {result.matched_count}")
    print(f"  Unmatched:          {result.unmatched_count}")
    print(f"  Low confidence:     {result.low_confidence_count}")
    print(f"  Compound species:   {len(result.compound_species)}")

    match_rate = (
        (result.matched_count + result.low_confidence_count)
        / result.total_unique_species
        * 100
        if result.total_unique_species > 0
        else 0
    )
    print(f"\nMatch rate: {match_rate:.1f}%")

    if result.unmatched:
        print("\n" + "-" * 70)
        print("UNMATCHED SPECIES (need aliases):")
        print("-" * 70)
        for species in sorted(result.unmatched):
            print(f"  - {species}")

    if result.low_confidence:
        print("\n" + "-" * 70)
        print("LOW CONFIDENCE MATCHES (review recommended):")
        print("-" * 70)
        for entry in sorted(result.low_confidence, key=lambda x: x["confidence"]):
            print(
                f"  - {entry['raw']!r} -> {entry['matched_name']!r} "
                f"({entry['match_type']}, conf={entry['confidence']:.2f})"
            )

    if verbose and result.matched:
        print("\n" + "-" * 70)
        print("MATCHED SPECIES:")
        print("-" * 70)
        for entry in sorted(result.matched, key=lambda x: x["raw"]):
            print(
                f"  + {entry['raw']!r} -> {entry['matched_name']!r} "
                f"({entry['match_type']})"
            )

    if result.compound_species:
        print("\n" + "-" * 70)
        print("COMPOUND SPECIES (contain commas):")
        print("-" * 70)
        for species in sorted(result.compound_species):
            print(f"  - {species!r}")

    print("\n" + "=" * 70)

    # Summary for action
    if result.unmatched:
        print("\nACTION REQUIRED:")
        print(f"  Add aliases for {len(result.unmatched)} unmatched species")
        print("  to fsmd.species_alias table.")
    else:
        print("\nNo action required - all species matched!")


def main():
    parser = argparse.ArgumentParser(
        description="Audit retail lumber species against database species tables"
    )
    parser.add_argument(
        "--csv",
        type=Path,
        required=True,
        help="Path to retail prices CSV",
    )
    parser.add_argument(
        "--output",
        "-o",
        type=Path,
        help="Output JSON report path",
    )
    parser.add_argument(
        "--confidence",
        type=float,
        default=0.85,
        help="Confidence threshold for 'good' match (default: 0.85)",
    )
    parser.add_argument(
        "--verbose",
        "-v",
        action="store_true",
        help="Show all matched species",
    )

    args = parser.parse_args()

    # Validate input file
    if not args.csv.exists():
        print(f"Error: CSV file not found: {args.csv}")
        sys.exit(1)

    settings = get_settings()
    print(f"Connecting to: {settings.database_url[:50]}...")

    engine = create_engine(settings.database_url)

    # Test connection
    try:
        with engine.connect() as conn:
            result = conn.execute(text("SELECT COUNT(*) FROM fsmd.species_alias"))
            count = result.scalar()
            print(f"Species aliases in database: {count}")
    except Exception as e:
        print(f"ERROR: Could not connect to database: {e}")
        sys.exit(1)

    # Extract species from CSV
    print(f"Extracting species from {args.csv}...")
    species_set, species_counts = extract_species_from_csv(args.csv)
    print(f"Found {len(species_set)} unique species")

    # Run audit
    print("Running species audit...")
    result = audit_species(
        engine,
        species_set,
        species_counts,
        confidence_threshold=args.confidence,
    )

    # Print report
    print_report(result, verbose=args.verbose)

    # Save JSON output if requested
    if args.output:
        output_data = {
            "total_unique_species": result.total_unique_species,
            "matched_count": result.matched_count,
            "unmatched_count": result.unmatched_count,
            "low_confidence_count": result.low_confidence_count,
            "matched": result.matched,
            "unmatched": result.unmatched,
            "low_confidence": result.low_confidence,
            "compound_species": result.compound_species,
        }
        with open(args.output, "w") as f:
            json.dump(output_data, f, indent=2)
        print(f"\nJSON report saved to: {args.output}")

    # Exit with error if there are unmatched species
    if result.unmatched:
        sys.exit(1)


if __name__ == "__main__":
    main()
