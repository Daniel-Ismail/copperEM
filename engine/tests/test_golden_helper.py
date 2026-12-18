import pytest
from golden import assert_same_numbers


def test_cross_platform_differences_pass():
    """The two differences GitHub's runners showed against the golden captured here."""
    assert_same_numbers({"f": [149623.5656094433, 1]}, {"f": [149623.56560944326, 1]})
    assert_same_numbers([0.032316163562708194], [0.03231616356266576])
    vias = [{"current_a": 1.2, "limit_a": 1.8}, {"current_a": 0.0, "limit_a": 1.8}]
    got = [{"current_a": 1.2, "limit_a": 1.8}, {"current_a": 1.967717010702459e-15, "limit_a": 1.8}]
    assert_same_numbers(got, vias)


def test_small_field_not_hidden_by_a_large_one():
    """The absolute floor comes from the same field only: a 1 % change of a pH-sized value still fails."""
    want = {"f": [1e9], "esl_h": [3.0e-10]}
    with pytest.raises(AssertionError):
        assert_same_numbers({"f": [1e9], "esl_h": [3.03e-10]}, want)
    with pytest.raises(AssertionError):  # a via current that really changed from 0 A
        assert_same_numbers([{"current_a": 1.2}, {"current_a": 1e-6}], [{"current_a": 1.2}, {"current_a": 0.0}])


@pytest.mark.parametrize("got,want", [
    (1.0000001, 1.0), (0.03231619, 0.03231616), ([1.0], [1.0, 2.0]), ({"a": 1}, {"a": 1, "b": 2}), ("x", "y"), (1, 1.5), (None, 0.0),
    (True, 1.0), (float("nan"), 1.0),
])
def test_real_differences_fail(got, want):
    with pytest.raises(AssertionError):
        assert_same_numbers(got, want)
