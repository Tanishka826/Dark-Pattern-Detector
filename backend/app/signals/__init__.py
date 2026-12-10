"""Mapping of Chrome-extension page signals onto the backend's rule-engine inputs."""
from app.signals.extraction import ExtractionError, ExtractionResult, parse_extraction
from app.signals.mapping import (
    MappingConfig,
    MappingResult,
    PairHint,
    classifier_inputs,
    map_extraction,
)

__all__ = [
    "ExtractionError", "ExtractionResult", "MappingConfig", "MappingResult", "PairHint",
    "classifier_inputs", "map_extraction", "parse_extraction",
]
