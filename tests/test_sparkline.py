from app.extensions.controller_health.sparkline import sparkline


def test_sparkline_scales_and_skips_none():
    # x by position in the series (gaps stay gaps), y flipped: max at the top
    assert sparkline([0, None, 10]) == "0.0,32.0 160.0,0.0"
    assert sparkline([5, 10, 0], width=100, height=10) == "0.0,5.0 50.0,0.0 100.0,10.0"


def test_sparkline_needs_two_values():
    assert sparkline([]) == ""
    assert sparkline([3]) == ""
    assert sparkline([None, 3, None]) == ""


def test_flat_series_draws_a_middle_line():
    assert sparkline([4, 4]) == "0.0,16.0 160.0,16.0"
