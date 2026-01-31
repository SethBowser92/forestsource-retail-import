# ForestSource Retail Import

A standalone Python package for importing retail lumber pricing data into PostgreSQL with proper species validation and linking.

## Features

- **Species Validation**: All species names are validated against canonical species tables before import
- **Species Linking**: Intelligent matching using exact matches, aliases, transformations, and fuzzy matching
- **Group Support**: Support for commercial species groups (e.g., "SPF", "White Oak Group")
- **Data Quality**: Records that cannot be mapped are rejected and logged
- **CLI Interface**: Easy-to-use command-line interface
- **Flexible Configuration**: Environment variable configuration for different deployments

## Installation

```bash
# Clone the repository
git clone https://github.com/forestsource/forestsource-retail-import.git
cd forestsource-retail-import

# Install in development mode
pip install -e .

# Or install with dev dependencies
pip install -e ".[dev]"
```

## Configuration

Create a `.env` file in your project root (copy from `.env.example`):

```bash
# PostgreSQL database URL (required)
FS_RETAIL_DATABASE_URL=postgresql://user:password@host:5432/dbname

# Database schema (default: fsmd)
FS_RETAIL_DATABASE_SCHEMA=fsmd

# Logging level
FS_RETAIL_LOG_LEVEL=INFO
```

## Database Setup

Apply the migration to create the required schema:

```bash
psql -d your_database -f migrations/001_create_tables.sql
```

The schema includes:
- `fsmd.species_node` - Canonical species taxonomy
- `fsmd.species_alias` - Species aliases and synonyms
- `fsmd.species_group` - Commercial species groups
- `fsmd.species_group_alias` - Group aliases
- `fsmd.sources` - Data source registry
- `fsmd.pricing_observations` - Price data observations

## Usage

### CLI Commands

```bash
# Test database connection
fs-retail check-connection

# List unique species in a CSV file
fs-retail list-species --csv prices.csv

# Validate species only (no database writes)
fs-retail import --csv prices.csv --validate-only

# Preview what would be imported
fs-retail import --csv prices.csv --dry-run

# Full import
fs-retail import --csv prices.csv

# Export results to JSON
fs-retail import --csv prices.csv --output-json results.json
```

### CSV Format

The import expects a CSV file with these columns:

| Column | Description | Required |
|--------|-------------|----------|
| Source | Name of the retail seller | Yes |
| Species (from Source) | Raw species name from seller | Yes |
| Species | Cleaned/normalized species name | No |
| Thickness | Lumber thickness (e.g., "4/4", "8/4") | No |
| Grade | Lumber grade (e.g., "FAS", "Select") | No |
| Price | Price per board foot (e.g., "$12.50") | Yes |
| Created | Date of the price observation | No |

### Python API

```python
from pathlib import Path
from fs_retail import RetailCSVImporter, create_session

# Create database session
session = create_session()

# Create importer
importer = RetailCSVImporter(session)

# Validate only
result = importer.import_csv(Path("prices.csv"), validate_only=True)
print(f"Would import {result.imported} of {result.total_rows} records")

# Full import
result = importer.import_csv(Path("prices.csv"))
print(f"Imported {result.imported} records")
print(f"Rejected {result.rejected} records")

# Check rejection log
for rejection in result.rejection_log:
    print(f"Row {rejection['row']}: {rejection['species_raw']} - {rejection['reason']}")
```

## Scripts

### Add Species Aliases

Add missing species aliases to enable importing unmatched species:

```bash
# Preview what would be added
python scripts/add_species_aliases.py --dry-run

# Add aliases from JSON file
python scripts/add_species_aliases.py --aliases-json data/species_aliases.json

# Add aliases
python scripts/add_species_aliases.py
```

### Audit Species

Audit a CSV file to see which species can be matched:

```bash
# Run audit
python scripts/audit_species.py --csv prices.csv

# Save results to JSON
python scripts/audit_species.py --csv prices.csv --output report.json

# Show all matched species
python scripts/audit_species.py --csv prices.csv --verbose
```

## Species Aliases

The importer uses a multi-strategy approach to match species names:

1. **Exact alias match** - Direct lookup in species_alias table
2. **Name transformations** - Tries variations like "Red Oak" ↔ "Oak, Red"
3. **Group alias match** - Falls back to commercial groups
4. **Fuzzy matching** - Bigram similarity for close matches

To add new aliases, either:

1. Insert directly into `fsmd.species_alias` table
2. Use the `add_species_aliases.py` script
3. Create a `data/species_aliases.json` file:

```json
[
    {
        "alias": "Brazilian Hickory",
        "species_id": "8d71ed94-6e51-4324-8c04-444f0a37c074",
        "confidence": 0.95,
        "source_hint": "retail_csv"
    }
]
```

## Development

```bash
# Install dev dependencies
pip install -e ".[dev]"

# Run tests
pytest

# Run linting
ruff check src/ scripts/

# Run type checking
mypy src/
```

## Architecture

```
forestsource-retail-import/
├── src/fs_retail/
│   ├── __init__.py      # Package exports
│   ├── config.py        # Pydantic settings
│   ├── models.py        # SQLAlchemy models
│   ├── species_linker.py # Species matching logic
│   ├── importer.py      # CSV import logic
│   └── cli.py           # Click CLI commands
├── scripts/
│   ├── add_species_aliases.py
│   └── audit_species.py
├── migrations/
│   └── 001_create_tables.sql
└── data/
    └── species_aliases.json
```

## License

MIT
