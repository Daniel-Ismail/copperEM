import pytest
from golden import assert_same_numbers


def test_cross_platform_differences_pass():
    """The two differences GitHub's runners showed against the golden captured here."""
    assert_same_numbers({"f": [149623.5656094433, 1]}, {"f": [149623.56560944326, 1]})
    assert_same_numbers([0.032316163562708194], [0.03231616356266576])


@pytest.mark.parametrize("got,want", [
    (1.0000001, 1.0), (0.03231619, 0.03231616), ([1.0], [1.0, 2.0]), ({"a": 1}, {"a": 1, "b": 2}), ("x", "y"), (1, 1.5), (None, 0.0),
    (True, 1.0), (float("nan"), 1.0),
])
def test_real_differences_fail(got, want):
    with pytest.raises(AssertionError):
        assert_same_numbers(got, want)
