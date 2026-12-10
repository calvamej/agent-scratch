import asyncio

import pytest

from clients import customers
from clients.customers import CustomerDirectory


class Counter:
    """Un fetch falso que cuenta las llamadas y puede fallar."""

    def __init__(self, error=None):
        self.calls, self.error = [], error

    async def __call__(self, customer_id):
        self.calls.append(customer_id)
        if self.error:
            raise self.error
        return {"customer_id": customer_id, "score_band": "A", "max_loan_amount": 80000.0, "active_loans": 1, "debt_to_income": 0.27}


def test_the_profile_joins_the_sample_card_and_the_live_credit_profile():
    profiles = asyncio.run(CustomerDirectory(Counter()).profiles({"CUS-1002"}))
    profile = profiles["CUS-1002"]
    assert profile["credit"]["score_band"] == "A" and profile["credit_error"] is None
    assert profile["ficha"]["full_name"] == "Mateo Huamán Torres" and profile["ficha_source"] == "ejemplo"


def test_an_unknown_customer_has_no_sample_card_but_still_gets_the_live_profile():
    profile = asyncio.run(CustomerDirectory(Counter()).profiles({"CUS-4444"}))["CUS-4444"]
    assert profile["ficha"] is None and profile["credit"] is not None


@pytest.mark.parametrize("bad", ["cus-1002", "CUS-12", "CUS-1002; drop", "../x", ""])
def test_codes_with_another_shape_are_never_sent_to_the_mcp(bad):
    fetch = Counter()
    assert asyncio.run(CustomerDirectory(fetch).profiles({bad})) == {}
    assert fetch.calls == []


def test_a_failing_mcp_is_reported_without_breaking_the_rest():
    async def flaky(customer_id):
        if customer_id == "CUS-1003":
            raise RuntimeError("503 Service Unavailable")
        return {"customer_id": customer_id, "max_loan_amount": 1.0}

    profiles = asyncio.run(CustomerDirectory(flaky).profiles({"CUS-1002", "CUS-1003"}))
    assert profiles["CUS-1002"]["credit"] is not None
    assert profiles["CUS-1003"]["credit"] is None and "503" in profiles["CUS-1003"]["credit_error"]
    assert profiles["CUS-1003"]["ficha"]["full_name"] == "Valentina Rojas Paredes"  # la ficha de ejemplo no depende del MCP


def test_results_are_cached_for_a_minute_and_failures_are_not():
    now = [0.0]
    fetch = Counter()
    directory = CustomerDirectory(fetch, clock=lambda: now[0])
    asyncio.run(directory.profiles({"CUS-1002"}))
    now[0] = 30
    asyncio.run(directory.profiles({"CUS-1002"}))
    assert fetch.calls == ["CUS-1002"]
    now[0] = 61
    asyncio.run(directory.profiles({"CUS-1002"}))
    assert fetch.calls == ["CUS-1002", "CUS-1002"]
    failing = Counter(error=RuntimeError("caído"))
    broken = CustomerDirectory(failing, clock=lambda: now[0])
    asyncio.run(broken.profiles({"CUS-1001"}))
    asyncio.run(broken.profiles({"CUS-1001"}))
    assert failing.calls == ["CUS-1001", "CUS-1001"]  # el fallo se reintenta en el siguiente refresco


def test_a_slow_mcp_gives_up_with_a_clear_message(monkeypatch):
    monkeypatch.setattr(customers, "FETCH_TIMEOUT_S", 0.05)

    async def slow(customer_id):
        await asyncio.sleep(1)

    profile = asyncio.run(CustomerDirectory(slow).profiles({"CUS-1002"}))["CUS-1002"]
    assert profile["credit"] is None and "no respondió" in profile["credit_error"]
