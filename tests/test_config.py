import pytest

from kunji.config import Config, ConfigError, validate_setting


def test_invalid_toml_produces_config_error(tmp_path, isolated):
    """Malformed TOML in the config file should raise ConfigError with a clear message."""
    # The 'isolated' fixture (autouse in conftest) sets KUNJI_HOME to tmp_path / "home"
    # so config_path() resolves to tmp_path / "home" / "config" / "config.toml"

    cfg_dir = tmp_path / "home" / "config"
    cfg_dir.mkdir(parents=True, exist_ok=True)

    malformed = cfg_dir / "config.toml"
    malformed.write_text("this is not valid toml [[[\n", encoding="utf-8")

    with pytest.raises(ConfigError) as exc_info:
        Config.load()

    err_msg = str(exc_info.value)
    assert "not valid TOML" in err_msg
    assert "config.toml" in err_msg


@pytest.mark.parametrize(
    "key", ["pricing.openai:gpt-4.1.inptu", "pricing.openai:gpt-4.1", "pricing.input"]
)
def test_validate_setting_rejects_pricing_key_without_price_field(key):
    with pytest.raises(ConfigError, match="price field"):
        validate_setting(key, 1.0)


def test_validate_setting_accepts_pricing_price_field():
    validate_setting("pricing.openai:gpt-4.1.input", 1.0)
