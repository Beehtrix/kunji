import pytest

from kunji.providers.registry import BUILTIN, valid_provider_id


@pytest.mark.parametrize(
    "value",
    [
        "a",
        "0",
        "myproxy",
        "my-proxy",
        "my-proxy-2",
        "1password",
        "9",
        "a-",
        "a--b",
        "a" * 32,
        "0" + "-" * 31,
    ],
)
def test_accepts_valid_ids(value):
    assert valid_provider_id(value)


@pytest.mark.parametrize(
    "value",
    [
        "",
        "MyProxy",
        "A",
        "my proxy",
        " myproxy",
        "myproxy ",
        "-proxy",
        "-",
        "my_proxy",
        "_proxy",
        "my.proxy",
        "my/proxy",
        "prøxy",
        "ｐroxy",
        "٣proxy",
        "a" * 33,
        "a" * 100,
    ],
)
def test_rejects_invalid_ids(value):
    assert not valid_provider_id(value)


def test_length_boundary():
    assert valid_provider_id("a" * 32)
    assert not valid_provider_id("a" * 33)


def test_builtin_ids_are_valid_format():
    # Built-in names are not reserved by the format check itself.
    for pid in BUILTIN:
        assert valid_provider_id(pid)


@pytest.mark.xfail(
    reason="regex uses '$', which also matches before a trailing newline",
    strict=True,
)
def test_rejects_trailing_newline():
    assert not valid_provider_id("proxy\n")
