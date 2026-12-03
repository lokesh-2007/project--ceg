"""Partner adapters. Each implements the PSPAdapter protocol in pivaan/psp.py.

  http_partner.HttpPSPAdapter   client for a partner's HTTP API (stdlib only)
  stub_partner.StubPartner      local HTTP stub that behaves like the partner contract,
                                with controllable timeouts, lost replies and outages
"""
