from collections import Counter

import pytest

import json

from scripts import check_mypy_baseline
from scripts.check_mypy_baseline import compare_baseline, parse_error_counts


def test_parse_error_counts_normalizes_paths_and_groups_error_codes() -> None:
    output = "\n".join(
        (
            r"app\service.py:10: error: first [arg-type]",
            "app/service.py:20: error: second  [arg-type]",
            "tests/test_service.py:5: error: third [union-attr]",
            "stubs/service.pyi:7: error: fourth [assignment]",
            "Found 4 errors in 3 files (checked 4 source files)",
        )
    )

    assert parse_error_counts(output) == Counter(
        {
            "app/service.py::arg-type": 2,
            "tests/test_service.py::union-attr": 1,
            "stubs/service.pyi::assignment": 1,
        }
    )


def test_compare_baseline_rejects_new_or_increased_debt() -> None:
    baseline = Counter({"app/service.py::arg-type": 2})

    compare_baseline(baseline, Counter({"app/service.py::arg-type": 1}))
    with pytest.raises(ValueError, match="grew by 1"):
        compare_baseline(baseline, Counter({"app/service.py::arg-type": 3}))
    with pytest.raises(ValueError, match="new error category"):
        compare_baseline(baseline, Counter({"app/new.py::return-value": 1}))


@pytest.mark.parametrize(
    "output, message",
    [
        ("app/service.py:1: error: missing error code", "unclassified Mypy error"),
        (
            "app/service.py:1: error: bad [arg-type]\nFound 2 errors in 1 file",
            "summary reports 2 errors but parsed 1",
        ),
    ],
)
def test_parse_error_counts_fails_closed(output: str, message: str) -> None:
    with pytest.raises(ValueError, match=message):
        parse_error_counts(output)


def test_main_rejects_return_code_one_with_no_parsed_errors(
    tmp_path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    baseline = tmp_path / "baseline.json"
    baseline.write_text(json.dumps({}), encoding="utf-8")
    monkeypatch.setattr(check_mypy_baseline, "BASELINE_PATH", baseline)
    monkeypatch.setattr(check_mypy_baseline, "_run_mypy", lambda: (1, "mypy failed"))

    assert check_mypy_baseline.main([]) == 1
    assert "returned 1 without parsed errors" in capsys.readouterr().err
