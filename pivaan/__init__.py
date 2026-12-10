"""Pi Vaani v2: a resolution and compliance layer for stuck UPI-style payments.

Pi Vaani never holds or moves money. It detects stuck payments, tracks the
regulatory reversal clock, decides (deterministically) whether a recommended
action may be sent to the payment partner, and keeps a tamper-evident audit trail.
"""

__version__ = "2.2.0-alpha"
