"""SQLAlchemy models for retail lumber import pipeline.

These models represent the database schema required for species linking
and pricing observation storage.
"""

from uuid import uuid4

from sqlalchemy import (
    UUID,
    Boolean,
    CheckConstraint,
    Column,
    DateTime,
    ForeignKey,
    Index,
    Numeric,
    String,
    Text,
    create_engine,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Session, declarative_base, relationship, sessionmaker
from sqlalchemy.schema import UniqueConstraint
from sqlalchemy.sql import func

from fs_retail.config import get_settings

# Base class for all models
Base = declarative_base()


class SpeciesNode(Base):
    """Species taxonomy nodes in the species graph."""

    __tablename__ = "species_node"
    __table_args__ = (
        Index("idx_species_node_common", "common_name"),
        Index("idx_species_node_forestsource", "forestsource_species_id"),
        {"schema": "fsmd"},
    )

    species_id = Column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid4,
        nullable=False,
    )

    scientific_name = Column(String(255))
    common_name = Column(String(255), nullable=False)
    genus = Column(String(100))
    family = Column(String(100))

    # Link to ForestSource canonical species
    forestsource_species_id = Column(UUID(as_uuid=True))
    forestsource_link_confidence = Column(String(20))

    # Market categorization
    wood_type = Column(String(20))

    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
    )

    # Relationships
    aliases = relationship("SpeciesAlias", back_populates="species_node")

    def __repr__(self) -> str:
        return f"<SpeciesNode(id={self.species_id}, common='{self.common_name}')>"


class SpeciesAlias(Base):
    """Species aliases, synonyms, and regional names."""

    __tablename__ = "species_alias"
    __table_args__ = (
        Index("idx_species_alias_normalized", "alias_normalized"),
        {"schema": "fsmd"},
    )

    alias_id = Column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid4,
        nullable=False,
    )

    alias = Column(String(255), nullable=False)

    # Normalized version for matching (generated in DB or set manually)
    alias_normalized = Column(
        String(255),
        nullable=False,
        unique=True,
    )

    species_id = Column(
        UUID(as_uuid=True),
        ForeignKey("fsmd.species_node.species_id"),
        nullable=False,
    )

    confidence = Column(Numeric(3, 2), default=1.0)
    source_hint = Column(String(100))  # Which source uses this alias

    created_at = Column(DateTime(timezone=True), server_default=func.now())

    # Relationships
    species_node = relationship("SpeciesNode", back_populates="aliases")

    def __repr__(self) -> str:
        return f"<SpeciesAlias(alias='{self.alias}', species_id={self.species_id})>"


class SpeciesGroup(Base):
    """Species groupings (white oak group, SPF, etc.)."""

    __tablename__ = "species_group"
    __table_args__ = {"schema": "fsmd"}

    group_id = Column(String(50), primary_key=True)
    name = Column(String(255), nullable=False)
    description = Column(Text)
    wood_type = Column(String(20))

    created_at = Column(DateTime(timezone=True), server_default=func.now())

    def __repr__(self) -> str:
        return f"<SpeciesGroup(id='{self.group_id}', name='{self.name}')>"


class SpeciesGroupAlias(Base):
    """Aliases for species groups."""

    __tablename__ = "species_group_alias"
    __table_args__ = (
        Index("idx_species_group_alias_normalized", "alias_normalized"),
        {"schema": "fsmd"},
    )

    alias_id = Column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid4,
        nullable=False,
    )

    alias = Column(String(255), nullable=False)

    # Normalized version for matching
    alias_normalized = Column(
        String(255),
        nullable=False,
    )

    group_id = Column(
        String(50),
        ForeignKey("fsmd.species_group.group_id"),
        nullable=False,
    )

    confidence = Column(Numeric(3, 2), default=0.8)

    created_at = Column(DateTime(timezone=True), server_default=func.now())

    def __repr__(self) -> str:
        return f"<SpeciesGroupAlias(alias='{self.alias}', group_id={self.group_id})>"


class Source(Base):
    """Data source registry."""

    __tablename__ = "sources"
    __table_args__ = {"schema": "fsmd"}

    source_id = Column(String(100), primary_key=True)
    name = Column(String(255), nullable=False)
    type = Column(String(50), nullable=False)
    homepage_url = Column(Text)
    cadence = Column(String(20))
    access = Column(String(20))
    enabled = Column(Boolean, default=True)
    parser = Column(String(100), nullable=False)
    license_notes = Column(Text)

    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
    )

    def __repr__(self) -> str:
        return f"<Source(id='{self.source_id}', name='{self.name}')>"


class PricingObservation(Base):
    """Core pricing data observations."""

    __tablename__ = "pricing_observations"
    __table_args__ = (
        Index("idx_pricing_effective_date", "effective_date"),
        Index("idx_pricing_species", "species_id"),
        Index("idx_pricing_forestsource_species", "forestsource_species_id"),
        Index("idx_pricing_geo_state", "geo_state"),
        Index("idx_pricing_market_level", "market_level"),
        Index("idx_pricing_product_form", "product_form"),
        # Composite index for common query pattern
        Index(
            "idx_pricing_query",
            "forestsource_species_id",
            "geo_state",
            "market_level",
            "effective_date",
        ),
        # Prevent exact duplicates
        UniqueConstraint(
            "source_id",
            "effective_date",
            "geo_state",
            "market_level",
            "product_form",
            "product_grade",
            "species_raw",
            name="idx_pricing_dedup",
            postgresql_nulls_not_distinct=False,
        ),
        # Check constraints
        CheckConstraint(
            "market_level IN ('stumpage', 'delivered_log', 'green_lumber', "
            "'kiln_dried', 'wholesale', 'retail', 'export_cif', 'futures', 'index')",
            name="ck_pricing_market_level",
        ),
        CheckConstraint(
            "product_form IN ('log', 'lumber', 'veneer', 'pulpwood', 'chip', "
            "'pellet', 'panel', 'pallet', 'tie', 'pole', 'biomass', "
            "'standing_timber', 'index')",
            name="ck_pricing_product_form",
        ),
        CheckConstraint(
            "price_unit IN ('USD_per_MBF', 'USD_per_ton', 'USD_per_cord', "
            "'USD_per_m3', 'USD_per_bdft', 'index_points')",
            name="ck_pricing_price_unit",
        ),
        CheckConstraint(
            "mapping_quality IN ('exact', 'approximate', 'inferred')",
            name="ck_pricing_mapping_quality",
        ),
        {"schema": "fsmd"},
    )

    obs_id = Column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid4,
        nullable=False,
    )

    # Provenance
    source_id = Column(
        String(100),
        ForeignKey("fsmd.sources.source_id"),
        nullable=False,
    )
    report_id = Column(UUID(as_uuid=True))

    # Temporal
    published_date = Column(DateTime)
    effective_date = Column(DateTime, nullable=False)
    effective_period = Column(String(50))  # 'Q1 2025', 'Jan 2025', etc.

    # Geographic
    geo_state = Column(String(2))
    geo_region = Column(String(50))
    geo_country = Column(String(2), default="US")

    # Market context
    market_level = Column(String(20), nullable=False)

    # Product
    product_form = Column(String(20), nullable=False)
    product_grade = Column(String(50))
    product_dimension = Column(String(100))

    # Species linkage
    species_raw = Column(String(255))  # Original text from source
    species_id = Column(
        UUID(as_uuid=True),
        ForeignKey("fsmd.species_node.species_id"),
    )
    species_group = Column(String(100))

    # Link to ForestSource canonical species
    forestsource_species_id = Column(UUID(as_uuid=True))

    # Price data
    price_low = Column(Numeric(12, 2))
    price_avg = Column(Numeric(12, 2))
    price_high = Column(Numeric(12, 2))
    price_unit = Column(String(20), nullable=False)
    currency = Column(String(3), default="USD")

    # Quality metadata
    confidence = Column(Numeric(3, 2))
    mapping_quality = Column(String(20))

    # Raw reference for debugging
    raw_ref = Column(JSONB)  # {page: 2, table: 1, row: 5}

    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
    )

    # Relationships
    source = relationship("Source")
    species_node = relationship("SpeciesNode")

    def __repr__(self) -> str:
        return f"<PricingObservation(id={self.obs_id}, price_avg={self.price_avg})>"


def create_session() -> Session:
    """Create a database session using settings from environment.

    Returns:
        SQLAlchemy Session connected to the configured database.
    """
    settings = get_settings()
    engine = create_engine(settings.database_url)
    SessionLocal = sessionmaker(bind=engine)
    return SessionLocal()
