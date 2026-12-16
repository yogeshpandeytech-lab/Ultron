"""
Unit tests for get_client_ip verifying spoof-resistant right-to-left traversal
of X-Forwarded-For headers when behind trusted proxies.
"""

from unittest.mock import MagicMock
import pytest
from app.config import settings
from app.core.ratelimit import get_client_ip


def make_request(peer_ip: str, forwarded_for: str | None = None) -> MagicMock:
    req = MagicMock()
    req.client.host = peer_ip
    headers = {}
    if forwarded_for is not None:
        headers["X-Forwarded-For"] = forwarded_for
    req.headers = headers
    return req


def test_get_client_ip_direct_connection(monkeypatch):
    """Direct connection without trusted proxy returns raw socket peer."""
    monkeypatch.setattr(settings, "TRUST_PROXY_HEADERS", False)
    req = make_request("198.51.100.10", "1.1.1.1")
    assert get_client_ip(req) == "198.51.100.10"


def test_get_client_ip_untrusted_peer_cannot_spoof(monkeypatch):
    """Untrusted peer attempting to supply X-Forwarded-For is ignored."""
    monkeypatch.setattr(settings, "TRUST_PROXY_HEADERS", True)
    monkeypatch.setattr(settings, "TRUSTED_PROXY_CIDRS", ["10.0.0.0/8"])
    # 203.0.113.5 is not in 10.0.0.0/8
    req = make_request("203.0.113.5", "1.1.1.1")
    assert get_client_ip(req) == "203.0.113.5"


def test_get_client_ip_takes_rightmost_untrusted_entry(monkeypatch):
    """When behind a trusted proxy, takes the right-most untrusted entry, not the spoofed leftmost entry."""
    monkeypatch.setattr(settings, "TRUST_PROXY_HEADERS", True)
    monkeypatch.setattr(settings, "TRUSTED_PROXY_CIDRS", ["10.0.0.0/8", "127.0.0.0/8"])
    
    # Client at 203.0.113.195 connected to proxy at 10.0.0.2, which passed to proxy at 10.0.0.1.
    # Attacker injected "1.1.1.1" on the far left.
    req = make_request("10.0.0.1", "1.1.1.1, 203.0.113.195, 10.0.0.2")
    assert get_client_ip(req) == "203.0.113.195"


def test_get_client_ip_single_hop_trusted_proxy(monkeypatch):
    """Standard single-hop reverse proxy returns genuine client IP."""
    monkeypatch.setattr(settings, "TRUST_PROXY_HEADERS", True)
    monkeypatch.setattr(settings, "TRUSTED_PROXY_CIDRS", ["127.0.0.0/8"])
    
    req = make_request("127.0.0.1", "198.51.100.44")
    assert get_client_ip(req) == "198.51.100.44"
