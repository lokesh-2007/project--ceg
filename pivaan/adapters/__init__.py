"""Partner adapters. `build_adapter` turns settings into the adapter the service should use."""
from __future__ import annotations

from typing import Any

from .http_psp import DEFAULT_STATUS_MAP, HTTPPartnerAdapter, UnmappableEvent, translate_callback


def build_adapter(settings: Any):
    """Return the configured adapter, or None when no partner is configured."""
    if not getattr(settings, "partner_url", ""):
        return None
    return HTTPPartnerAdapter(settings.partner_url, api_key=settings.partner_api_key,
                              timeout=settings.partner_timeout_seconds,
                              allow_private=getattr(settings, "partner_allow_private", False))


__all__ = ["DEFAULT_STATUS_MAP", "HTTPPartnerAdapter", "UnmappableEvent", "build_adapter",
           "translate_callback"]
