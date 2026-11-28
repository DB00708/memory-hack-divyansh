import pytest

from observability import redact
from observability.redact import mask_text, mask_value

# All values below are made up.


@pytest.mark.parametrize("text, hidden", [
    ("key sk-abc123DEF456ghi789 ok", "sk-abc123DEF456ghi789"),
    ("Authorization: Bearer abcdefghij123456", "abcdefghij123456"),
    ("-----BEGIN PRIVATE KEY-----\nMIIBVw\n-----END PRIVATE KEY-----", "MIIBVw"),
    ("open https://user:hunter22@host.test/x", "hunter22"),
    ("see https://host.test/x?token=abc999zz&y=1", "abc999zz"),
    ("my password is correct horse battery, ok", "horse battery"),
    ('{"password": "pa ss word"}', "pa ss word"),
    ("password Tr0ub4dor!", "Tr0ub4dor"),
    ("Your OTP is 482913.", "482913"),
    ("gate code: 4821#", "4821"),
    ("card 4111 1111 1111 1111 exp soon", "4111 1111"),
    ("aadhaar 1234 5678 9012", "5678"),
    ("PAN ABCDE1234F filed", "ABCDE1234F"),
    ("passport no. K1234567", "K1234567"),
    ("ssn 123-45-6789", "45-6789"),
    ("account number: 00123456789", "00123456789"),
    ("id number AB99812 on file", "AB99812"),
])
def test_secrets_and_numbers_are_hidden(text, hidden):
    assert hidden not in mask_text(text)


@pytest.mark.parametrize("text", [
    "Lunch with Sam on 2026-03-04T13:00:00+05:30 at the cafe",
    "2026-03-04 2026-03-05",
    "Write to sam@example.test about the offer; the rent is 45000",
    "message m012#1, event evt_123456789012, ran 5 km in 31 minutes",
    "input tokens: 1200 and the zip code changed",
    "message id m012 and event id evt12 were read",
])
def test_personal_facts_dates_and_ids_stay(text):
    assert mask_text(text) == text


def test_env_value_hidden(monkeypatch):
    monkeypatch.setenv("SOME_API_KEY", "plainvalue-without-shape")
    assert "plainvalue" not in mask_text("it is plainvalue-without-shape.")


def test_nested_values_and_secret_fields():
    out = mask_value({"args": [{"password": "zzz", "note": "OTP is 112233", "n": 4111111111111111}],
                      "prompt_tokens": 12})
    assert out == {"args": [{"password": "[SECRET]", "note": "OTP is [SECRET]", "n": "[NUMBER]"}],
                   "prompt_tokens": 12}


def test_error_drops_the_value(monkeypatch):
    def boom(_):
        raise RuntimeError
    monkeypatch.setattr(redact, "_mask", boom)
    assert mask_text("raw") == "[DROPPED]"
    assert "raw" not in str(mask_value({"k": "raw"}))
