"""Species name linking to canonical taxonomy and commercial groups."""

import re
from dataclasses import dataclass

from loguru import logger
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from fs_retail.models import SpeciesAlias, SpeciesNode


@dataclass
class LinkResult:
    """Result of species name linking."""

    species_id: str | None
    common_name: str
    scientific_name: str | None
    forestsource_species_id: str | None
    confidence: float
    match_type: str  # 'exact', 'alias', 'fuzzy', 'group', 'transform'
    # Group linkage (when linking to a commercial/natural group)
    group_id: str | None = None
    group_name: str | None = None


class SpeciesLinker:
    """Links raw species names to canonical species nodes or commercial groups.

    This class provides species name matching with multiple strategies:
    - Exact alias match
    - Name transformations (word reordering, plurals, abbreviations)
    - Group alias match (commercial/natural groups)
    - Fuzzy matching using bigram similarity

    Example:
        linker = SpeciesLinker(session)
        result = linker.link("Red Oak")
        if result:
            print(f"Matched: {result.common_name}")
    """

    def __init__(self, session: Session):
        """Initialize species linker.

        Args:
            session: SQLAlchemy database session
        """
        self.session = session
        self._alias_cache: dict[str, LinkResult] = {}
        self._group_alias_cache: dict[str, LinkResult] = {}
        self._fuzzy_threshold = 0.85
        self._load_aliases()
        self._load_group_aliases()

    def _load_aliases(self) -> None:
        """Load all species aliases into memory for fast lookup."""
        logger.info("Loading species aliases into cache")

        # Query aliases with their associated species nodes
        stmt = select(SpeciesAlias, SpeciesNode).join(
            SpeciesNode, SpeciesAlias.species_id == SpeciesNode.species_id
        )

        count = 0
        for alias, species in self.session.execute(stmt):
            self._alias_cache[alias.alias_normalized] = LinkResult(
                species_id=str(species.species_id),
                common_name=species.common_name,
                scientific_name=species.scientific_name,
                forestsource_species_id=str(species.forestsource_species_id)
                if species.forestsource_species_id
                else None,
                confidence=float(alias.confidence) if alias.confidence else 1.0,
                match_type="alias",
            )
            count += 1

        logger.info(f"Loaded {count} species aliases")

    def _load_group_aliases(self) -> None:
        """Load all group aliases into memory for fast lookup."""
        logger.info("Loading species group aliases into cache")

        # Query group aliases with their associated groups
        result = self.session.execute(
            text("""
                SELECT ga.alias_normalized, ga.confidence, g.group_id, g.name, g.wood_type
                FROM fsmd.species_group_alias ga
                JOIN fsmd.species_group g ON ga.group_id = g.group_id
            """)
        )

        count = 0
        for row in result:
            alias_normalized, confidence, group_id, group_name, wood_type = row
            self._group_alias_cache[alias_normalized] = LinkResult(
                species_id=None,  # Group links don't have a single species
                common_name=group_name,
                scientific_name=None,
                forestsource_species_id=None,
                confidence=float(confidence) if confidence else 0.8,
                match_type="group",
                group_id=group_id,
                group_name=group_name,
            )
            count += 1

        logger.info(f"Loaded {count} species group aliases")

    def link(self, raw_name: str) -> LinkResult | None:
        """Link a raw species name to canonical species or commercial group.

        Priority order:
        1. Exact species alias match
        2. Species alias transformations
        3. Group alias match (commercial/natural groups)
        4. Fuzzy species match

        Args:
            raw_name: Raw species name from source data

        Returns:
            LinkResult if match found, None otherwise
        """
        if not raw_name or not raw_name.strip():
            return None

        # Normalize input for display/logging
        normalized = self._normalize(raw_name)
        # Normalize for cache lookup (alphanumeric only, matches DB alias_normalized)
        lookup_key = self._normalize_for_lookup(raw_name)
        logger.debug(f"Linking species: '{raw_name}' -> '{normalized}' (lookup: '{lookup_key}')")

        # 1. Exact species alias match (highest priority - specific species)
        if lookup_key in self._alias_cache:
            result = self._alias_cache[lookup_key]
            logger.debug(f"Exact species alias match: {result.common_name}")
            return result

        # 2. Try common transformations for species
        for transformed in self._generate_transforms(normalized):
            transformed_key = re.sub(r"[^a-zA-Z0-9]", "", transformed.lower())
            if transformed_key in self._alias_cache:
                result = self._alias_cache[transformed_key]
                # Adjust confidence for transformed match
                result = LinkResult(
                    species_id=result.species_id,
                    common_name=result.common_name,
                    scientific_name=result.scientific_name,
                    forestsource_species_id=result.forestsource_species_id,
                    confidence=result.confidence * 0.9,
                    match_type="transform",
                )
                logger.debug(f"Transform match: {result.common_name}")
                return result

        # 3. Group alias match (commercial/natural groups like "Pine", "Southern Pine", "Oak")
        if lookup_key in self._group_alias_cache:
            result = self._group_alias_cache[lookup_key]
            logger.debug(f"Group alias match: {result.group_name} (group_id: {result.group_id})")
            return result

        # 3b. Try transformations for group aliases
        for transformed in self._generate_transforms(normalized):
            transformed_key = re.sub(r"[^a-zA-Z0-9]", "", transformed.lower())
            if transformed_key in self._group_alias_cache:
                result = self._group_alias_cache[transformed_key]
                result = LinkResult(
                    species_id=result.species_id,
                    common_name=result.common_name,
                    scientific_name=result.scientific_name,
                    forestsource_species_id=result.forestsource_species_id,
                    confidence=result.confidence * 0.9,
                    match_type="group",
                    group_id=result.group_id,
                    group_name=result.group_name,
                )
                logger.debug(f"Group transform match: {result.group_name}")
                return result

        # 4. Fuzzy matching against species (last resort)
        fuzzy_result = self._fuzzy_match(lookup_key)
        if fuzzy_result:
            logger.debug(f"Fuzzy match: {fuzzy_result.common_name}")
            return fuzzy_result

        logger.debug(f"No match found for: '{raw_name}'")
        return None

    def link_batch(self, raw_names: list[str]) -> dict[str, LinkResult | None]:
        """Link multiple species names efficiently.

        Args:
            raw_names: List of raw species names

        Returns:
            Dict mapping raw names to LinkResult or None
        """
        results = {}
        for name in raw_names:
            results[name] = self.link(name)
        return results

    def _normalize(self, name: str) -> str:
        """Normalize species name for matching.

        Returns the normalized string with spaces and some punctuation preserved
        for readability in logs. Use _normalize_for_lookup for cache key matching.
        """
        name = name.lower().strip()

        # Remove common suffixes that don't affect species identity
        suffixes_to_remove = [
            r"\s+(group|spp\.?|sp\.?|logs?|lumber|timber|wood)$",
            r"\s+(sawtimber|pulpwood|veneer|chips?)$",
            r"\s+\([^)]+\)$",  # Remove parenthetical notes
        ]

        for suffix_pattern in suffixes_to_remove:
            name = re.sub(suffix_pattern, "", name, flags=re.IGNORECASE)

        # Normalize whitespace
        name = re.sub(r"\s+", " ", name).strip()

        # Remove extra punctuation
        return re.sub(r"[,;:]", "", name)

    def _normalize_for_lookup(self, name: str) -> str:
        """Normalize species name for cache lookup (alphanumeric only)."""
        # First apply standard normalization
        normalized = self._normalize(name)
        # Then remove all non-alphanumeric for cache lookup
        return re.sub(r"[^a-zA-Z0-9]", "", normalized.lower())

    def _generate_transforms(self, name: str) -> list[str]:
        """Generate common transformations of a species name."""
        transforms = []

        # Handle "red oak" vs "oak, red" patterns
        if ", " in name:
            parts = name.split(", ")
            if len(parts) == 2:
                # "oak, red" -> "red oak"
                transforms.append(f"{parts[1]} {parts[0]}")
        elif " " in name:
            words = name.split()
            if len(words) == 2:
                # "red oak" -> "oak, red"
                transforms.append(f"{words[1]}, {words[0]}")

        # Handle plural/singular variations
        if name.endswith("s") and not name.endswith("ss"):
            transforms.append(name[:-1])  # "oaks" -> "oak"
        else:
            transforms.append(name + "s")  # "oak" -> "oaks"

        # Handle common abbreviations
        abbreviations = {
            "n pine": "northern pine",
            "s pine": "southern pine",
            "e hemlock": "eastern hemlock",
            "w hemlock": "western hemlock",
            "n oak": "northern oak",
            "s oak": "southern oak",
            "yellow pop": "yellow poplar",
        }

        for abbrev, full in abbreviations.items():
            if abbrev in name:
                transforms.append(name.replace(abbrev, full))
            elif full in name:
                transforms.append(name.replace(full, abbrev))

        # Remove duplicates while preserving order
        seen = set()
        unique_transforms = []
        for transform in transforms:
            if transform not in seen and transform != name:
                seen.add(transform)
                unique_transforms.append(transform)

        return unique_transforms

    def _fuzzy_match(
        self,
        name: str,
        threshold: float | None = None,
    ) -> LinkResult | None:
        """Perform fuzzy matching using string similarity.

        Args:
            name: Normalized species name
            threshold: Minimum similarity score (uses default if None)

        Returns:
            Best matching LinkResult or None
        """
        threshold = threshold or self._fuzzy_threshold
        best_match = None
        best_score = threshold

        # Compare against all cached aliases
        for alias_name, result in self._alias_cache.items():
            # Skip very short names to avoid false positives
            if len(alias_name) < 3 or len(name) < 3:
                continue

            similarity = self._calculate_similarity(name, alias_name)

            if similarity > best_score:
                best_score = similarity
                # Create new result with adjusted confidence
                best_match = LinkResult(
                    species_id=result.species_id,
                    common_name=result.common_name,
                    scientific_name=result.scientific_name,
                    forestsource_species_id=result.forestsource_species_id,
                    confidence=similarity * result.confidence,
                    match_type="fuzzy",
                )

        return best_match

    def _calculate_similarity(self, a: str, b: str) -> float:
        """Calculate similarity between two strings using Jaccard similarity on bigrams.

        Args:
            a: First string
            b: Second string

        Returns:
            Similarity score between 0.0 and 1.0
        """
        # Convert to character bigrams
        bigrams_a = {a[i : i + 2] for i in range(len(a) - 1)}
        bigrams_b = {b[i : i + 2] for i in range(len(b) - 1)}

        if not bigrams_a and not bigrams_b:
            return 1.0
        if not bigrams_a or not bigrams_b:
            return 0.0

        # Jaccard similarity: intersection / union
        intersection = len(bigrams_a & bigrams_b)
        union = len(bigrams_a | bigrams_b)

        return intersection / union if union > 0 else 0.0

    def get_match_statistics(self, raw_names: list[str]) -> dict[str, int]:
        """Get statistics about matching performance for a list of names.

        Args:
            raw_names: List of raw species names to analyze

        Returns:
            Dict with match statistics
        """
        results = self.link_batch(raw_names)

        stats = {
            "total": len(raw_names),
            "matched": 0,
            "exact": 0,
            "alias": 0,
            "transform": 0,
            "fuzzy": 0,
            "group": 0,
            "unmatched": 0,
        }

        for _name, result in results.items():
            if result:
                stats["matched"] += 1
                stats[result.match_type] += 1
            else:
                stats["unmatched"] += 1

        return stats

    def suggest_new_aliases(
        self,
        unmatched_names: list[str],
        min_frequency: int = 2,
    ) -> list[tuple[str, list[str]]]:
        """Suggest new aliases to add based on frequently unmatched names.

        Args:
            unmatched_names: List of names that didn't match
            min_frequency: Minimum frequency to suggest an alias

        Returns:
            List of (normalized_name, similar_existing_names) tuples
        """
        # Count frequency of unmatched names
        name_counts: dict[str, int] = {}
        for name in unmatched_names:
            normalized = self._normalize(name)
            name_counts[normalized] = name_counts.get(normalized, 0) + 1

        suggestions = []
        for name, count in name_counts.items():
            if count >= min_frequency:
                # Find similar existing aliases
                similar = []
                for alias_name, _result in self._alias_cache.items():
                    similarity = self._calculate_similarity(name, alias_name)
                    if 0.3 <= similarity < self._fuzzy_threshold:  # Somewhat similar
                        similar.append(alias_name)

                if similar:
                    suggestions.append((name, similar[:5]))  # Top 5 similar

        return suggestions

    def refresh_cache(self) -> None:
        """Reload aliases from database (call after adding new aliases)."""
        logger.info("Refreshing species and group alias caches")
        self._alias_cache.clear()
        self._group_alias_cache.clear()
        self._load_aliases()
        self._load_group_aliases()
