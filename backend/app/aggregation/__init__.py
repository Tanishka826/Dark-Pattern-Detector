"""Aggregation of classifier and rule-engine outputs into one provisional finding report."""
from app.aggregation.aggregator import Aggregator
from app.aggregation.config import AggregationConfig
from app.aggregation.inputs import AggregationInputError, ElementPrediction, classify_elements
from app.aggregation.models import (
    AGGREGATOR_VERSION,
    INTERPRETATION_NOTICE,
    AggregatedReport,
    Finding,
    FindingSource,
)

__all__ = [
    "AGGREGATOR_VERSION", "INTERPRETATION_NOTICE", "AggregatedReport", "AggregationConfig",
    "AggregationInputError", "Aggregator", "ElementPrediction", "Finding", "FindingSource", "classify_elements",
]
