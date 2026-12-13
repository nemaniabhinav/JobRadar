"""Fail-closed policy for external job-board integrations.

Do not scrape LinkedIn or depend on undocumented Unstop endpoints. Enable a
connector only after a supported API/feed and the required rights are confirmed.
"""
from copy import deepcopy


_SOURCE_POLICIES = {
    "linkedin": {
        "status": "blocked_pending_authorized_api",
        "collection_enabled": False,
        "method": "official_api_only",
        "reason": (
            "LinkedIn terms prohibit scraping/crawling content outside its APIs; "
            "job-data API access requires the applicable approved program."
        ),
    },
    "unstop": {
        "status": "blocked_pending_documented_api_or_permission",
        "collection_enabled": False,
        "method": "documented_public_api_or_permission_only",
        "reason": (
            "No documented public developer API has been verified. "
            "Undocumented site endpoints are not treated as an approved integration."
        ),
    },
}


def integration_status():
    """Return a copy so callers cannot mutate the policy registry."""
    return deepcopy(_SOURCE_POLICIES)


def require_enabled(source):
    """Fail closed rather than silently attempting an unsupported connector."""
    policy = _SOURCE_POLICIES.get(source)
    if policy is None:
        raise ValueError("Unknown external source")
    if not policy["collection_enabled"]:
        raise RuntimeError(
            f"{source} integration is disabled: {policy['status']}"
        )
    return deepcopy(policy)
