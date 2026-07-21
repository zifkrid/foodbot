from collections import Counter

import pytest

from scripts.check_mypy_baseline import compare_baseline, parse_error_counts


def test_parse_error_counts_normalizes_paths_and_groups_error_codes() -> None:
    output = "\n".join(
        (
            r"app\service.py:10: error: first [arg-type]",
            "app/service.py:20: error: second  [arg-type]",
            "tests/test_service.py:5: error: third [union-attr]",
            "Found 3 errors in 2 files (checked 4 source files)",
        )
    )

    assert parse_error_counts(output) == Counter(
        {
            "app/service.py::arg-type": 2,
            "tests/test_service.py::union-attr": 1,
        }
    )


def test_compare_baseline_rejects_new_or_increased_debt() -> None:
    baseline = Counter({"app/service.py::arg-type": 2})

    compare_baseline(baseline, Counter({"app/service.py::arg-type": 1}))
    with pytest.raises(ValueError, match="grew by 1"):
        compare_baseline(baseline, Counter({"app/service.py::arg-type": 3}))
    with pytest.raises(ValueError, match="new error category"):
        compare_baseline(baseline, Counter({"app/new.py::return-value": 1}))
