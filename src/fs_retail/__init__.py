"""ForestSource Retail Lumber Import Pipeline.

This package provides tools to import retail lumber pricing data from CSV files
into a PostgreSQL database with proper species validation and linking.

Key components:
- RetailCSVImporter: Main importer for CSV pricing data
- SpeciesLinker: Links raw species names to canonical species
- CLI: Command-line interface for importing data

Example usage:
    from fs_retail import RetailCSVImporter, create_session

    session = create_session()
    importer = RetailCSVImporter(session)
    result = importer.import_csv(Path("prices.csv"))
"""

from fs_retail.config import Settings, get_settings
from fs_retail.importer import ImportResult, PriceRecord, RetailCSVImporter
from fs_retail.models import (
    Base,
    PricingObservation,
    Source,
    SpeciesAlias,
    SpeciesGroup,
    SpeciesGroupAlias,
    SpeciesNode,
    create_session,
)
from fs_retail.species_linker import LinkResult, SpeciesLinker

__version__ = "0.1.0"

__all__ = [
    # Config
    "Settings",
    "get_settings",
    # Importer
    "RetailCSVImporter",
    "ImportResult",
    "PriceRecord",
    # Species Linker
    "SpeciesLinker",
    "LinkResult",
    # Models
    "Base",
    "SpeciesNode",
    "SpeciesAlias",
    "SpeciesGroup",
    "SpeciesGroupAlias",
    "Source",
    "PricingObservation",
    "create_session",
]
