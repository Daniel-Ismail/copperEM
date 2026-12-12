import pytest

from emsolver.io.sexpr import QStr, find, find_all, parse_sexpr


def test_nested_and_quoted():
    t = parse_sexpr('(kicad_pcb (version 20240108) (net 1 "+0V85_CORE") (gr_text "a \\"b\\""))')
    assert t[0] == "kicad_pcb"
    assert find(t, "version")[1] == "20240108"
    net = find(t, "net")
    assert isinstance(net[2], QStr) and net[2] == "+0V85_CORE"
    assert find(t, "gr_text")[1] == 'a "b"'


def test_find_all_and_missing():
    t = parse_sexpr("(a (b 1) (b 2) (c))")
    assert [n[1] for n in find_all(t, "b")] == ["1", "2"]
    assert find(t, "zz") is None


def test_unbalanced_raises():
    with pytest.raises(ValueError, match="unbalanced"):
        parse_sexpr("(a (b 1)")


def test_deep_nesting_does_not_recurse():
    depth = 5000
    t = parse_sexpr("(" * depth + "x" + ")" * depth)
    for _ in range(depth - 1):
        t = t[0]
    assert t == ["x"]
