from app.adapters.base import ServiceUnavailable
from app.adapters.google_ads.real import RealGoogleAdsAdapter


class TransportError(Exception):
    pass


def test_dns_failure_is_unavailable_not_invalid_request():
    a = RealGoogleAdsAdapter.__new__(RealGoogleAdsAdapter)
    exc = TransportError("HTTPSConnectionPool(host='accounts.google.com', port=443): Max retries exceeded (Caused by NameResolutionError: Failed to resolve 'accounts.google.com')")
    err = a._map_error(exc)
    assert isinstance(err, ServiceUnavailable)
    assert "Could not reach Google" in err.message
    assert "rejected the request" not in err.message
