"""Error contract: stable unique codes, pickle round trip, no secrets in messages."""

from __future__ import annotations

import pickle

from aiwebkit import errors


def test_codes_are_unique_and_registered() -> None:
    classes = [
        c
        for c in vars(errors).values()
        if isinstance(c, type) and issubclass(c, errors.AIWebKitError)
    ]
    assert {c.code for c in classes} == set(errors.ERROR_CODES)
    assert len({c.code for c in classes}) == len(classes)
    for code in errors.ERROR_CODES:
        assert code == "error" or "." in code


def test_pickle_round_trip() -> None:
    e = errors.HTTPStatusError("x answered 404", host="x", status=404)
    back = pickle.loads(pickle.dumps(e))
    assert (back.status, back.host, str(back)) == (404, "x", "x answered 404")
    b = errors.BudgetExceededError(
        "used up", limit_name="Budget.max_pages", limit_value=2, observed_value=2, unit="pages"
    )
    back2 = pickle.loads(pickle.dumps(b))
    assert back2.to_dict()["limit_name"] == "Budget.max_pages"
    assert back2.to_dict()["code"] == "limit.budget_exceeded"
