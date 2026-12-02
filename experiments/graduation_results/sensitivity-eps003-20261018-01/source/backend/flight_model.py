"""Shared, explicitly sourced demonstration parameters for simulator and dispatch."""

import math
import os


def _battery_drain_rate() -> float:
    raw = os.getenv("MOZI_BATTERY_DRAIN_PERCENT_PER_SECOND", "0.012")
    try:
        value = float(raw)
    except ValueError as error:
        raise ValueError("MOZI_BATTERY_DRAIN_PERCENT_PER_SECOND must be numeric") from error
    if not math.isfinite(value) or not 0 < value <= 1:
        raise ValueError("MOZI_BATTERY_DRAIN_PERCENT_PER_SECOND must be in (0, 1]")
    return value


BATTERY_DRAIN_PERCENT_PER_SECOND = _battery_drain_rate()
BATTERY_DRAIN_SOURCE = os.getenv("MOZI_BATTERY_DRAIN_SOURCE", "demo_assumption")
if os.getenv("MOZI_BATTERY_DRAIN_PERCENT_PER_SECOND") and not os.getenv("MOZI_BATTERY_DRAIN_SOURCE"):
    raise ValueError("MOZI_BATTERY_DRAIN_SOURCE is required for a custom battery drain rate")
