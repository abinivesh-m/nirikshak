"""NIRIKSHAK — evidence-locked AI review engine for NHAI DPRs.

Design principle: the LLM never decides. Every observation is produced by a
deterministic check over extracted facts, and every fact carries a locator
(document, page, section, table row, bounding box) that a reviewing officer can
open and verify.
"""

__version__ = "0.1.0"
__product__ = "NIRIKSHAK"
