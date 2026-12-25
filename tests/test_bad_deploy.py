"""End to end: a bad commit is blamed, reverted after approval, and verified."""
from scripts.demo_bad_deploy import run


def test_bad_commit_is_blamed_and_reverted():
    out = run()
    assert out["before"] == 500
    assert out["after"] == 200
    assert set(out["statuses"]) == {"succeeded"}
