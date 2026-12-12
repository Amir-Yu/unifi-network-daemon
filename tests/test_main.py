from app.main import build_config, build_engine


def test_build_config_parses_allowed_iphones():
    env = {"ALLOWED_IPHONES": "AA:BB, cc:dd ,,"}
    cfg = build_config(env)
    assert cfg["named_lists"]["allowed_iphones"] == ["aa:bb", "cc:dd"]


def test_build_engine_defaults_to_dry_run():
    env = {"UNIFI_TOKEN": "t", "UNIFI_URL": "https://x", "ALLOWED_IPHONES": ""}
    engine = build_engine(env)
    assert engine.dry_run is True
    # the built-in extensions are discovered and on by default
    ids = [e.id for e in engine.extensions()]
    assert ids == [
        "clients",
        "blocked",
        "rules",
        "iphone-guard",
        "web-ports",
        "controller-health",
        "uptime-kuma",
        "self-hosted",
    ]


def test_build_engine_live_when_dry_run_false():
    env = {"UNIFI_TOKEN": "t", "DRY_RUN": "false", "ALLOWED_IPHONES": ""}
    engine = build_engine(env)
    assert engine.dry_run is False


def test_build_wires_fingerprinter_signatures_and_extended_ports(tmp_path):
    from app.main import _build

    (tmp_path / "signatures.yml").write_text(
        "- name: MyApp\n  ports: [[7123, http]]\n")
    env = {"UNIFI_TOKEN": "t", "UNIFI_URL": "https://x",
           "STATE_PATH": str(tmp_path / "state.json")}
    _, _, deps = _build(env)
    assert {s.name for s in deps["signatures"]} >= {"Jellyfin", "MyApp"}
    assert deps["fingerprinter"].sigs == deps["signatures"]
    assert (7123, "http") in deps["prober"].extended_ports
    assert (80, "http") in deps["prober"].extended_ports  # basic ports kept
