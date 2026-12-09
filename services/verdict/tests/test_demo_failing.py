"""Deliberately failing test for the rubric demo "GitHub Actions: a green and a failing run shown".
This pull request is never merged; it only shows that a failing test blocks the merge."""

from src.config import load_config


def test_go_threshold_is_80_on_purpose_wrong():
    # The brief sets T_go = 70; this assertion is wrong on purpose so the unit-tests check fails.
    assert load_config().thresholds["T_go"] == 80
