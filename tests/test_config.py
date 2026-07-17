from turbinebladegen.config import load_study_config


def test_example_config_loads() -> None:
    config = load_study_config("examples/rotor67_campaign.toml")
    assert config.baseline == "rotor67"
    assert config.n_cases == 16
    assert config.seed == 6701
    assert len(config.parameters) == 18
    assert "inp" in config.formats
    assert "bdf" in config.formats
