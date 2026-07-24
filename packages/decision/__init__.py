"""Decision core — pure, deterministic, dependency-free (architecture §8).

No I/O, no clock, no randomness. Given the same inputs it always produces
the same outputs, which makes every negotiation replayable for audit.
"""
