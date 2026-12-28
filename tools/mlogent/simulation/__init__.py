"""Simulator infrastructure independent of world construction."""

# Shared by schema discovery and validation without loading the simulator.
POWER_PROFILE_MAX_POINTS = 64
POWER_PROFILE_MAX_PER_SECOND = 600_000  # default native power-source output per second
