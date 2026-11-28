"""AQUAOPS P2: AWS-native data platform around the P0 simulator and the P1 event contract.

Every module here reuses the P1 contract (``aquaops_stream.contracts.telemetry``) and the
P1 processor; nothing re-implements validation or detection. All facility data handled by
this package is SIMULATED (``synthetic = true``). Nothing here sends commands to equipment.
"""
