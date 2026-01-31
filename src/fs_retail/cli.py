"""Command-line interface for ForestSource Retail Import.

Usage:
    fs-retail import --csv prices.csv --validate-only
    fs-retail import --csv prices.csv --dry-run
    fs-retail import --csv prices.csv
"""

import json
import sys
from pathlib import Path

import click
from loguru import logger

from fs_retail.config import get_settings
from fs_retail.importer import RetailCSVImporter
from fs_retail.models import create_session


def setup_logging(log_level: str) -> None:
    """Configure loguru logging."""
    logger.remove()
    logger.add(
        sys.stderr,
        level=log_level.upper(),
        format="<level>{level: <8}</level> | <cyan>{name}</cyan>:<cyan>{function}</cyan> - <level>{message}</level>",
    )


@click.group()
@click.option("--log-level", default=None, help="Logging level (DEBUG, INFO, WARNING, ERROR)")
@click.pass_context
def main(ctx: click.Context, log_level: str | None) -> None:
    """ForestSource Retail Lumber Import CLI."""
    ctx.ensure_object(dict)

    settings = get_settings()
    effective_log_level = log_level or settings.log_level
    setup_logging(effective_log_level)

    ctx.obj["settings"] = settings


@main.command()
@click.option(
    "--csv",
    "csv_path",
    type=click.Path(exists=True, path_type=Path),
    required=True,
    help="Path to the CSV file to import",
)
@click.option(
    "--validate-only",
    is_flag=True,
    default=False,
    help="Only validate species mapping (no database writes)",
)
@click.option(
    "--dry-run",
    is_flag=True,
    default=False,
    help="Show what would be imported without writing to database",
)
@click.option(
    "--output-json",
    type=click.Path(path_type=Path),
    help="Output results to JSON file",
)
@click.pass_context
def import_csv(
    ctx: click.Context,
    csv_path: Path,
    validate_only: bool,
    dry_run: bool,
    output_json: Path | None,
) -> None:
    """Import retail lumber pricing from CSV file.

    The CSV file should have these columns:
    - Source: Name of the retail seller
    - Species (from Source): Raw species name from seller
    - Species: Cleaned/normalized species name (optional)
    - Thickness: Lumber thickness (e.g., "4/4", "8/4", "1 inch")
    - Grade: Lumber grade (e.g., "FAS", "Select", "#1 Common")
    - Price: Price per board foot (e.g., "$12.50")
    - Created: Date of the price observation

    Examples:
        # Validate species only (no database changes)
        fs-retail import --csv prices.csv --validate-only

        # Preview what would be imported
        fs-retail import --csv prices.csv --dry-run

        # Full import
        fs-retail import --csv prices.csv

        # Export results to JSON
        fs-retail import --csv prices.csv --output-json results.json
    """
    settings = ctx.obj["settings"]

    click.echo(f"Database: {settings.database_url[:50]}...")
    click.echo(f"CSV file: {csv_path}")
    click.echo("")

    if validate_only:
        click.echo("Mode: VALIDATE ONLY (no database writes)")
    elif dry_run:
        click.echo("Mode: DRY RUN (no database writes)")
    else:
        click.echo("Mode: FULL IMPORT")

    click.echo("")

    # Create session and importer
    try:
        session = create_session()
    except Exception as e:
        click.echo(f"Error connecting to database: {e}", err=True)
        sys.exit(1)

    importer = RetailCSVImporter(session)

    # Run import
    try:
        result = importer.import_csv(
            csv_path=csv_path,
            dry_run=dry_run,
            validate_only=validate_only,
        )
    except Exception as e:
        click.echo(f"Error during import: {e}", err=True)
        sys.exit(1)
    finally:
        session.close()

    # Print summary
    click.echo("")
    click.echo("=" * 50)
    click.echo("IMPORT SUMMARY")
    click.echo("=" * 50)
    click.echo(f"Total rows:    {result.total_rows}")
    click.echo(f"Imported:      {result.imported}")
    click.echo(f"Rejected:      {result.rejected}")
    click.echo(f"Skipped:       {result.skipped}")
    click.echo(f"Success rate:  {result.success_rate:.1f}%")

    if result.errors:
        click.echo("")
        click.echo(f"Errors ({len(result.errors)}):")
        for error in result.errors[:10]:  # Show first 10
            click.echo(f"  - {error}")
        if len(result.errors) > 10:
            click.echo(f"  ... and {len(result.errors) - 10} more")

    # Save JSON output if requested
    if output_json:
        output_data = {
            "total_rows": result.total_rows,
            "imported": result.imported,
            "rejected": result.rejected,
            "skipped": result.skipped,
            "success_rate": result.success_rate,
            "errors": result.errors,
            "rejection_log": result.rejection_log,
        }
        with open(output_json, "w") as f:
            json.dump(output_data, f, indent=2, default=str)
        click.echo(f"\nResults saved to: {output_json}")

    # Exit with error if there were rejections
    if result.rejected > 0:
        click.echo("\nNote: Some records were rejected due to unmapped species.")
        click.echo("Add species aliases to enable importing these records.")
        sys.exit(1)


@main.command()
@click.pass_context
def check_connection(ctx: click.Context) -> None:
    """Test database connection."""
    settings = ctx.obj["settings"]

    click.echo(f"Testing connection to: {settings.database_url[:50]}...")

    try:
        session = create_session()
        from sqlalchemy import text

        result = session.execute(text("SELECT COUNT(*) FROM fsmd.species_alias"))
        count = result.scalar()
        click.echo(f"Connection successful!")
        click.echo(f"Species aliases in database: {count}")
        session.close()
    except Exception as e:
        click.echo(f"Connection failed: {e}", err=True)
        sys.exit(1)


@main.command()
@click.option(
    "--csv",
    "csv_path",
    type=click.Path(exists=True, path_type=Path),
    required=True,
    help="Path to the CSV file to analyze",
)
@click.pass_context
def list_species(ctx: click.Context, csv_path: Path) -> None:
    """List unique species from a CSV file."""
    import csv

    species_counts: dict[str, int] = {}

    with open(csv_path, "r", encoding="utf-8-sig") as f:
        reader = csv.DictReader(f)
        for row in reader:
            species = row.get("Species", "").strip()
            if species:
                species_counts[species] = species_counts.get(species, 0) + 1

    click.echo(f"Unique species in {csv_path.name}: {len(species_counts)}")
    click.echo("")
    click.echo("Species (count):")
    click.echo("-" * 40)

    for species, count in sorted(species_counts.items(), key=lambda x: -x[1]):
        click.echo(f"  {species}: {count}")


if __name__ == "__main__":
    main()
