"""Money formatting regression: minor units must never read as major.

Gerald screenshot 2027-01-02: collected_minor 1000000 HUF was presented
as 1,000,000 HUF (x100). Correct: 10,000 HUF.
"""
import os, tempfile
os.environ.setdefault("DATABASE_URL",
                      "sqlite:///" + tempfile.mktemp(suffix=".db"))
os.environ.setdefault("SECRET_KEY", "test-secret-key-at-least-32-characters-long")

from app.chat_service import friendly_tool_name, summarize_tool_output
from app.money_format import annotate_money, format_money


def test_format_money():
    assert format_money(1000000, "HUF") == "10,000 HUF"
    assert format_money(1200000, "HUF") == "12,000 HUF"
    assert format_money(-200000, "HUF") == "-2,000 HUF"
    assert format_money(0, "EUR") == "0 EUR"
    assert format_money(123456, "EUR") == "1,234.56 EUR"
    assert format_money(100, "EUR") == "1 EUR"
    assert format_money(5, "USD") == "0.05 USD"
    assert format_money(-5, "USD") == "-0.05 USD"


def test_annotate_sibling_currency():
    out = annotate_money({"currency": "HUF", "collected_minor": 1000000,
                          "expenses_minor": 1200000,
                          "profit_minor": -200000})
    assert out["collected_formatted"] == "10,000 HUF"
    assert out["expenses_formatted"] == "12,000 HUF"
    assert out["profit_formatted"] == "-2,000 HUF"
    assert out["collected_minor"] == 1000000  # raw kept for machines


def test_annotate_nested_currency_buckets():
    out = annotate_money({"currencies": {
        "HUF": {"collected_minor": 1000000},
        "EUR": {"mrr_minor": 4000, "items": [
            {"amount_minor": 9900, "currency": "EUR"}]}}})
    assert out["currencies"]["HUF"]["collected_formatted"] == "10,000 HUF"
    assert out["currencies"]["EUR"]["mrr_formatted"] == "40 EUR"
    assert out["currencies"]["EUR"]["items"][0][
        "amount_formatted"] == "99 EUR"


def test_annotate_ignores_non_money():
    out = annotate_money({"count": 5, "minor": 7, "x_minor": "9",
                          "flag_minor": True})
    assert "count_formatted" not in out
    assert "x_formatted" not in out
    assert "flag_formatted" not in out


def test_tool_summary_uses_formatted_money():
    summary = summarize_tool_output(annotate_money(
        {"currency": "HUF", "collected_minor": 1000000,
         "profit_minor": -200000}))
    assert summary == "collected: 10,000 HUF · profit: -2,000 HUF"
    assert friendly_tool_name("crm_finance_summary") == "Finance summary"
