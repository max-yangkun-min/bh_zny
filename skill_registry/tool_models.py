"""Legacy tool_models – kept only for backward compatibility imports.

All models have been moved to resource_models.py.  This module re-exports
utcnow_iso so that any remaining references do not break.
"""

from .utils import utcnow_iso  # noqa: F401
