from datetime import UTC, datetime, timedelta, timezone

import pytest

from presales.domain.run_id import (
    InvalidRunIdError,
    encode_ulid,
    is_run_id,
    new_run_id,
    run_date,
)

NOW = datetime(2026, 12, 1, 9, 30, tzinfo=UTC)
ZEROS = bytes(10)


def test_new_run_id_has_prefix_date_and_ulid():
    run_id = new_run_id(NOW, ZEROS)
    assert run_id.startswith("RUN-20261201-")
    assert len(run_id) == len("RUN-20261201-") + 26
    assert is_run_id(run_id)


def test_same_input_gives_same_id():
    assert new_run_id(NOW, ZEROS) == new_run_id(NOW, ZEROS)


def test_ids_sort_by_time():
    earlier = new_run_id(NOW, b"\xff" * 10)
    later = new_run_id(NOW + timedelta(milliseconds=1), ZEROS)
    assert earlier < later


def test_date_uses_utc():
    beijing = timezone(timedelta(hours=8))
    early_morning = datetime(2026, 12, 2, 1, 0, tzinfo=beijing)  # UTC 仍是 12 月 1 日
    assert run_date(new_run_id(early_morning, ZEROS)) == "20261201"


def test_naive_datetime_is_rejected():
    with pytest.raises(ValueError, match="时区"):
        new_run_id(datetime(2026, 12, 1), ZEROS)  # noqa: DTZ001


def test_known_ulid_encoding():
    assert encode_ulid(0, ZEROS) == "0" * 26
    assert encode_ulid(2**48 - 1, b"\xff" * 10) == "7" + "Z" * 25


@pytest.mark.parametrize(
    "bad", ["", "RUN-2026-ABC", "run-20261201-" + "0" * 26, "RUN-20261201-" + "I" * 26]
)
def test_invalid_ids(bad):
    assert not is_run_id(bad)
    with pytest.raises(InvalidRunIdError):
        run_date(bad)
