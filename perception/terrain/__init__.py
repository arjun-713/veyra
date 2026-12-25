"""Local geometric terrain evidence extraction."""

from .features import TerrainAnalyzer, TerrainEvidence
from .obstacles import CLEARANCE_ENVELOPE_M, mark_obstacles

__all__ = [
    "CLEARANCE_ENVELOPE_M",
    "TerrainAnalyzer",
    "TerrainEvidence",
    "mark_obstacles",
]
