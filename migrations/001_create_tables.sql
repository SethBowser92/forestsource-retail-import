-- ForestSource Retail Import - Database Schema
-- Run this migration to create the required tables in PostgreSQL
--
-- Usage:
--   psql -d your_database -f migrations/001_create_tables.sql

-- Create schema if not exists
CREATE SCHEMA IF NOT EXISTS fsmd;

-- ============================================
-- Species lookup tables
-- ============================================

-- Species nodes - canonical species taxonomy
CREATE TABLE IF NOT EXISTS fsmd.species_node (
    species_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    common_name VARCHAR(255) NOT NULL,
    scientific_name VARCHAR(255),
    genus VARCHAR(100),
    family VARCHAR(100),
    forestsource_species_id UUID,
    forestsource_link_confidence VARCHAR(20),
    wood_type VARCHAR(20),
    created_at TIMESTAMP WITH TIME ZONE DEFAULT NOW(),
    updated_at TIMESTAMP WITH TIME ZONE DEFAULT NOW(),

    CONSTRAINT ck_species_node_link_confidence
        CHECK (forestsource_link_confidence IN ('high', 'medium', 'low', 'unlinked')),
    CONSTRAINT ck_species_node_wood_type
        CHECK (wood_type IN ('hardwood', 'softwood', 'mixed'))
);

CREATE INDEX IF NOT EXISTS idx_species_node_common ON fsmd.species_node(common_name);
CREATE INDEX IF NOT EXISTS idx_species_node_forestsource ON fsmd.species_node(forestsource_species_id);

-- Species aliases - synonyms and regional names
CREATE TABLE IF NOT EXISTS fsmd.species_alias (
    alias_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    alias VARCHAR(255) NOT NULL,
    alias_normalized VARCHAR(255) NOT NULL UNIQUE,
    species_id UUID NOT NULL REFERENCES fsmd.species_node(species_id),
    confidence NUMERIC(3,2) DEFAULT 1.0,
    source_hint VARCHAR(100),
    created_at TIMESTAMP WITH TIME ZONE DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_species_alias_normalized ON fsmd.species_alias(alias_normalized);

-- Species groups - commercial/natural groupings (SPF, White Oak, etc.)
CREATE TABLE IF NOT EXISTS fsmd.species_group (
    group_id VARCHAR(50) PRIMARY KEY,
    name VARCHAR(255) NOT NULL,
    description TEXT,
    wood_type VARCHAR(20),
    created_at TIMESTAMP WITH TIME ZONE DEFAULT NOW()
);

-- Species group aliases
CREATE TABLE IF NOT EXISTS fsmd.species_group_alias (
    alias_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    alias VARCHAR(255) NOT NULL,
    alias_normalized VARCHAR(255) NOT NULL,
    group_id VARCHAR(50) NOT NULL REFERENCES fsmd.species_group(group_id),
    confidence NUMERIC(3,2) DEFAULT 0.8,
    created_at TIMESTAMP WITH TIME ZONE DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_species_group_alias_normalized ON fsmd.species_group_alias(alias_normalized);

-- ============================================
-- Data source registry
-- ============================================

CREATE TABLE IF NOT EXISTS fsmd.sources (
    source_id VARCHAR(100) PRIMARY KEY,
    name VARCHAR(255) NOT NULL,
    type VARCHAR(50) NOT NULL,
    homepage_url TEXT,
    cadence VARCHAR(20),
    access VARCHAR(20),
    enabled BOOLEAN DEFAULT TRUE,
    parser VARCHAR(100) NOT NULL,
    license_notes TEXT,
    created_at TIMESTAMP WITH TIME ZONE DEFAULT NOW(),
    updated_at TIMESTAMP WITH TIME ZONE DEFAULT NOW()
);

-- ============================================
-- Pricing observations
-- ============================================

CREATE TABLE IF NOT EXISTS fsmd.pricing_observations (
    obs_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),

    -- Provenance
    source_id VARCHAR(100) NOT NULL REFERENCES fsmd.sources(source_id),
    report_id UUID,

    -- Temporal
    published_date TIMESTAMP,
    effective_date TIMESTAMP NOT NULL,
    effective_period VARCHAR(50),

    -- Geographic
    geo_state VARCHAR(2),
    geo_region VARCHAR(50),
    geo_country VARCHAR(2) DEFAULT 'US',

    -- Market context
    market_level VARCHAR(20) NOT NULL,

    -- Product
    product_form VARCHAR(20) NOT NULL,
    product_grade VARCHAR(50),
    product_dimension VARCHAR(100),

    -- Species linkage
    species_raw VARCHAR(255),
    species_id UUID REFERENCES fsmd.species_node(species_id),
    species_group VARCHAR(100),
    forestsource_species_id UUID,

    -- Price data
    price_low NUMERIC(12,2),
    price_avg NUMERIC(12,2),
    price_high NUMERIC(12,2),
    price_unit VARCHAR(20) NOT NULL,
    currency VARCHAR(3) DEFAULT 'USD',

    -- Quality metadata
    confidence NUMERIC(3,2),
    mapping_quality VARCHAR(20),
    raw_ref JSONB,

    created_at TIMESTAMP WITH TIME ZONE DEFAULT NOW(),
    updated_at TIMESTAMP WITH TIME ZONE DEFAULT NOW(),

    -- Constraints
    CONSTRAINT ck_pricing_market_level CHECK (
        market_level IN ('stumpage', 'delivered_log', 'green_lumber',
                        'kiln_dried', 'wholesale', 'retail', 'export_cif',
                        'futures', 'index')
    ),
    CONSTRAINT ck_pricing_product_form CHECK (
        product_form IN ('log', 'lumber', 'veneer', 'pulpwood', 'chip',
                        'pellet', 'panel', 'pallet', 'tie', 'pole',
                        'biomass', 'standing_timber', 'index')
    ),
    CONSTRAINT ck_pricing_price_unit CHECK (
        price_unit IN ('USD_per_MBF', 'USD_per_ton', 'USD_per_cord',
                      'USD_per_m3', 'USD_per_bdft', 'index_points')
    ),
    CONSTRAINT ck_pricing_mapping_quality CHECK (
        mapping_quality IN ('exact', 'approximate', 'inferred')
    )
);

-- Indexes for common queries
CREATE INDEX IF NOT EXISTS idx_pricing_effective_date ON fsmd.pricing_observations(effective_date);
CREATE INDEX IF NOT EXISTS idx_pricing_species ON fsmd.pricing_observations(species_id);
CREATE INDEX IF NOT EXISTS idx_pricing_forestsource_species ON fsmd.pricing_observations(forestsource_species_id);
CREATE INDEX IF NOT EXISTS idx_pricing_geo_state ON fsmd.pricing_observations(geo_state);
CREATE INDEX IF NOT EXISTS idx_pricing_market_level ON fsmd.pricing_observations(market_level);
CREATE INDEX IF NOT EXISTS idx_pricing_product_form ON fsmd.pricing_observations(product_form);

-- Composite index for common query pattern
CREATE INDEX IF NOT EXISTS idx_pricing_query ON fsmd.pricing_observations(
    forestsource_species_id,
    geo_state,
    market_level,
    effective_date
);

-- Prevent exact duplicates
CREATE UNIQUE INDEX IF NOT EXISTS idx_pricing_dedup ON fsmd.pricing_observations(
    source_id,
    effective_date,
    geo_state,
    market_level,
    product_form,
    product_grade,
    species_raw
) NULLS NOT DISTINCT;

-- ============================================
-- Helper functions
-- ============================================

-- Function to update updated_at timestamp
CREATE OR REPLACE FUNCTION fsmd.update_updated_at_column()
RETURNS TRIGGER AS $$
BEGIN
    NEW.updated_at = NOW();
    RETURN NEW;
END;
$$ language 'plpgsql';

-- Triggers for updated_at
DROP TRIGGER IF EXISTS update_species_node_updated_at ON fsmd.species_node;
CREATE TRIGGER update_species_node_updated_at
    BEFORE UPDATE ON fsmd.species_node
    FOR EACH ROW
    EXECUTE FUNCTION fsmd.update_updated_at_column();

DROP TRIGGER IF EXISTS update_sources_updated_at ON fsmd.sources;
CREATE TRIGGER update_sources_updated_at
    BEFORE UPDATE ON fsmd.sources
    FOR EACH ROW
    EXECUTE FUNCTION fsmd.update_updated_at_column();

DROP TRIGGER IF EXISTS update_pricing_observations_updated_at ON fsmd.pricing_observations;
CREATE TRIGGER update_pricing_observations_updated_at
    BEFORE UPDATE ON fsmd.pricing_observations
    FOR EACH ROW
    EXECUTE FUNCTION fsmd.update_updated_at_column();

-- ============================================
-- Grant permissions (adjust as needed)
-- ============================================

-- GRANT USAGE ON SCHEMA fsmd TO your_app_user;
-- GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA fsmd TO your_app_user;
-- GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA fsmd TO your_app_user;
