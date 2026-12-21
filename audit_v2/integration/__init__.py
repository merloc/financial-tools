"""Integration adapters bridging V2 results to existing CLI / Web GUI / Excel contracts."""
from .envelope_adapter import audit_result_to_envelope, run_docx_to_envelope

__all__ = ["audit_result_to_envelope", "run_docx_to_envelope"]
