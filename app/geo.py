"""Offline country lookup for the attacker globe. No network access, nothing is sent anywhere.

Uses the GeoIP2Fast library and its bundled database, which is built from MaxMind GeoLite2
data. If the library is missing or fails, lookups just return None and the page shows no countries.
"""
import ipaddress
from functools import lru_cache

_database = False  # False = not loaded yet, None = unavailable


def _load():
    global _database
    if _database is False:
        try:
            from geoip2fast import GeoIP2Fast
            _database = GeoIP2Fast(verbose=False)
        except Exception:  # missing library, damaged data or an unsupported Python
            _database = None
    return _database


@lru_cache(maxsize=2048)
def country_code(address):
    """Two-letter country code for an IP address, or None if unknown or private."""
    try:
        if not ipaddress.ip_address(address).is_global:
            return None
    except ValueError:
        return None
    database = _load()
    if database is None:
        return None
    try:
        code = database.lookup(address).country_code
    except Exception:
        return None
    return code if code and len(code) == 2 and code.isalpha() else None


def annotate(security):
    """Add a country code ("cc") to each source and login in a security reading."""
    ssh = security.get("ssh") if isinstance(security, dict) else None
    if not ssh:
        return security
    for row in list(ssh.get("sources", [])) + list(ssh.get("successes", [])):
        code = country_code(str(row.get("ip", "")))
        if code:
            row["cc"] = code
    return security
