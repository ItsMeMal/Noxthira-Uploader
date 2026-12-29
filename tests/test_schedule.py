import pytest

from noxthira_uploader.youtube import normalize_publish_at


def test_publish_at_normalizes_timezone_to_utc():
    assert normalize_publish_at("2027-01-05T19:00:00+07:00") == "2027-01-05T12:00:00Z"


def test_publish_at_accepts_utc_z_suffix():
    assert normalize_publish_at("2030-01-05T12:30:00Z") == "2030-01-05T12:30:00Z"


def test_publish_at_rejects_naive_datetime():
    with pytest.raises(ValueError, match="include a timezone"):
        normalize_publish_at("2030-01-05T12:30:00")


def test_publish_at_rejects_invalid_datetime():
    with pytest.raises(ValueError, match="ISO 8601"):
        normalize_publish_at("not-a-date")


def test_publish_at_rejects_past_datetime():
    with pytest.raises(ValueError, match="in the future"):
        normalize_publish_at("2000-01-05T12:30:00Z")


def test_publish_at_none_is_none():
    assert normalize_publish_at(None) is None
