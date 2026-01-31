#!/usr/bin/env python3
"""Add missing species aliases for retail lumber imports.

This script adds aliases to fsmd.species_alias table to enable mapping
of retail lumber species names.

Usage:
    python scripts/add_species_aliases.py --dry-run
    python scripts/add_species_aliases.py
"""

import argparse
import re
import sys
from uuid import uuid4

from sqlalchemy import create_engine, text

# Try to import from installed package first, fall back to environment
try:
    from fs_retail.config import get_settings
except ImportError:
    # Allow running without package installed if FS_RETAIL_DATABASE_URL is set
    import os
    class Settings:
        database_url = os.environ.get(
            "FS_RETAIL_DATABASE_URL",
            "postgresql://postgres:postgres@localhost:5432/postgres"
        )
    def get_settings():
        return Settings()


# Species alias mappings
# Format: (alias, species_id, confidence, source_hint)
# species_id is the UUID from fsmd.species_node table
ALIASES_TO_ADD = [
    # Example mappings - customize for your database
    # These should be populated from data/species_aliases.json
    #
    # ("Brazilian Hickory", "8d71ed94-6e51-4324-8c04-444f0a37c074", 0.95, "retail_csv"),
    # ("Myrtle", "d4dcef79-38ee-4693-b136-e1aee181f234", 0.95, "retail_csv"),
    # ("Yellow Poplar", "9b50c765-a1f0-4238-9842-293a57c3abfd", 0.98, "retail_csv"),
]


def normalize_for_lookup(name: str) -> str:
    """Normalize alias for lookup (alphanumeric only, lowercase)."""
    name = name.lower().strip()
    return re.sub(r"[^a-zA-Z0-9]", "", name)


def load_aliases_from_json(json_path: str) -> list[tuple]:
    """Load aliases from JSON file.

    Expected format:
    [
        {"alias": "Brazilian Hickory", "species_id": "uuid...", "confidence": 0.95},
        ...
    ]
    """
    import json
    from pathlib import Path

    path = Path(json_path)
    if not path.exists():
        print(f"Warning: Aliases file not found: {json_path}")
        return []

    with open(path) as f:
        data = json.load(f)

    aliases = []
    for entry in data:
        aliases.append((
            entry["alias"],
            entry["species_id"],
            entry.get("confidence", 0.95),
            entry.get("source_hint", "retail_csv"),
        ))

    return aliases


def add_species_aliases(engine, aliases: list[tuple], dry_run: bool = False) -> dict:
    """Add species aliases to database.

    Args:
        engine: SQLAlchemy engine
        aliases: List of (alias, species_id, confidence, source_hint)
        dry_run: If True, don't actually insert

    Returns:
        Dict with counts of added, skipped, errors
    """
    stats = {"added": 0, "skipped": 0, "errors": 0}

    with engine.connect() as conn:
        for alias, species_id, confidence, source_hint in aliases:
            normalized = normalize_for_lookup(alias)

            # Check if alias already exists (using same normalization as DB)
            result = conn.execute(
                text(
                    """
                SELECT alias_id FROM fsmd.species_alias
                WHERE lower(regexp_replace(alias, '[^a-zA-Z0-9]', '', 'g')) = :normalized
                OR alias_normalized = :normalized
                """
                ),
                {"normalized": normalized},
            )

            if result.fetchone():
                print(f"  SKIP (exists): {alias!r}")
                stats["skipped"] += 1
                continue

            # Check if species_id is valid
            result = conn.execute(
                text(
                    """
                SELECT species_id, common_name FROM fsmd.species_node
                WHERE species_id = :species_id
                """
                ),
                {"species_id": species_id},
            )
            row = result.fetchone()
            if not row:
                print(f"  ERROR (invalid species_id): {alias!r} -> {species_id}")
                stats["errors"] += 1
                continue

            common_name = row[1]

            if dry_run:
                print(f"  WOULD ADD: {alias!r} -> {common_name!r}")
                stats["added"] += 1
            else:
                try:
                    # Note: If alias_normalized is a GENERATED ALWAYS column,
                    # don't include it in the INSERT
                    conn.execute(
                        text(
                            """
                        INSERT INTO fsmd.species_alias
                            (alias_id, alias, alias_normalized, species_id, confidence, source_hint)
                        VALUES
                            (:alias_id, :alias, :alias_normalized, :species_id, :confidence, :source_hint)
                        """
                        ),
                        {
                            "alias_id": str(uuid4()),
                            "alias": alias,
                            "alias_normalized": normalized,
                            "species_id": species_id,
                            "confidence": confidence,
                            "source_hint": source_hint,
                        },
                    )
                    conn.commit()
                    print(f"  ADDED: {alias!r} -> {common_name!r}")
                    stats["added"] += 1
                except Exception as e:
                    print(f"  ERROR: {alias!r} - {e}")
                    stats["errors"] += 1
                    conn.rollback()

    return stats


def main():
    parser = argparse.ArgumentParser(
        description="Add missing species aliases for retail lumber imports"
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Show what would be added without making changes",
    )
    parser.add_argument(
        "--aliases-json",
        type=str,
        default="data/species_aliases.json",
        help="Path to JSON file with aliases to add",
    )

    args = parser.parse_args()

    settings = get_settings()
    print(f"Connecting to: {settings.database_url[:50]}...")

    engine = create_engine(settings.database_url)

    # Test connection
    try:
        with engine.connect() as conn:
            result = conn.execute(text("SELECT COUNT(*) FROM fsmd.species_alias"))
            count = result.scalar()
            print(f"Current alias count: {count}")
    except Exception as e:
        print(f"ERROR: Could not connect to database: {e}")
        sys.exit(1)

    # Load aliases from JSON or use hardcoded list
    aliases = load_aliases_from_json(args.aliases_json) or ALIASES_TO_ADD

    if not aliases:
        print("\nNo aliases to add. Either:")
        print("  1. Add aliases to ALIASES_TO_ADD in this script")
        print("  2. Create data/species_aliases.json with alias definitions")
        sys.exit(0)

    print("\n" + "=" * 60)
    print("Adding species aliases...")
    print("=" * 60)

    if args.dry_run:
        print("(DRY RUN - no changes will be made)")

    stats = add_species_aliases(engine, aliases, dry_run=args.dry_run)

    print("\n" + "-" * 60)
    print(f"Results: {stats['added']} added, {stats['skipped']} skipped, {stats['errors']} errors")


if __name__ == "__main__":
    main()
