"""AQUAOPS P1: real-time cooling-water monitoring on top of the P0 physics engine.

This package is a MONITORING and DECISION-SUPPORT layer. Nothing in it sends
commands to cooling equipment, valves, pumps or fans; every recommendation it
produces is advisory and requires human review. All telemetry it processes in
this repository is simulated (``synthetic=true``).
"""

__version__ = "0.2.0"
