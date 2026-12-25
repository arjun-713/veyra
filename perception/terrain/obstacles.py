"""Drivability evidence for returns that stand on, or drop below, the ground.

The terrain analyzer scores ground returns only, so on its own a wall, a parked
car or a pedestrian reads as ``unknown`` rather than ``non_drivable``. This step
adds the missing verdict from geometry alone: a non-ground return whose height
above the fitted ground lies between the step the vehicle can climb and the
clearance it needs is something it would strike. No semantic class is consulted,
so unlabelled obstacles are covered too.
"""

from __future__ import annotations

from dataclasses import replace

import numpy as np

from perception.terrain.features import TerrainEvidence

# Matches MapConfig::clearance_envelope_m, where the map starts filing returns
# as overhead structure instead of obstacles.
CLEARANCE_ENVELOPE_M = 2.0


def mark_obstacles(
    terrain: TerrainEvidence,
    ground_mask: np.ndarray,
    height_above_ground: np.ndarray,
    *,
    max_step: float,
    moving: np.ndarray | None = None,
    clearance_m: float = CLEARANCE_ENVELOPE_M,
) -> TerrainEvidence:
    """Return ``terrain`` with struck obstacles and drops marked non-drivable.

    Overhead returns, returns within ``max_step`` of the ground and returns with
    no ground model nearby keep their existing verdict. ``moving`` returns also
    keep theirs: the object will leave, and terrain evidence accumulates in the
    map, so marking them would paint a hazard trail over drivable road.
    """
    hag = np.asarray(height_above_ground, dtype=np.float32).reshape(-1)
    ground = np.asarray(ground_mask, dtype=bool).reshape(-1)
    count = terrain.drivable.shape[0]
    if hag.shape[0] != count or ground.shape[0] != count:
        raise ValueError("obstacle inputs must align with terrain evidence")
    if not np.isfinite(max_step) or not 0.0 <= max_step < clearance_m:
        raise ValueError("max_step must be within [0, clearance_m)")
    with np.errstate(invalid="ignore"):
        struck = ~ground & (np.abs(hag) > max_step) & (hag < clearance_m)
    if moving is not None:
        transient = np.asarray(moving, dtype=bool).reshape(-1)
        if transient.shape[0] != count:
            raise ValueError("obstacle inputs must align with terrain evidence")
        struck &= ~transient
    if not struck.any():
        return terrain
    drivable = terrain.drivable.copy()
    confidence = terrain.confidence.copy()
    drivable[struck] = "non_drivable"
    # Half confidence at the step limit, full at twice it: a return barely above
    # the limit may still be ground the segmentation missed.
    excess = np.abs(hag[struck]) / max(max_step, 1e-6) - 1.0
    confidence[struck] = 0.5 + 0.5 * np.clip(excess, 0.0, 1.0)
    return replace(terrain, drivable=drivable, confidence=confidence)


__all__ = ["CLEARANCE_ENVELOPE_M", "mark_obstacles"]
