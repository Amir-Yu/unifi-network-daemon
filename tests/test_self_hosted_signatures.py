import logging
from pathlib import Path

import app.extensions.self_hosted as pkg
from app.extensions.self_hosted.signatures import (
    Signature,
    extended_ports,
    load_signatures,
)

BUILTIN = Path(pkg.__file__).parent / "signatures.yml"


def by_name(sigs):
    return {s.name: s for s in sigs}


def test_builtin_table_loads():
    sigs = load_signatures(BUILTIN)
    names = [s.name for s in sigs]
    assert len(sigs) >= 30 and len(names) == len(set(names))
    assert (8096, "http") in by_name(sigs)["Jellyfin"].ports


def test_override_replaces_same_name_and_adds_new(tmp_path):
    f = tmp_path / "o.yml"
    f.write_text(
        "- name: Jellyfin\n  ports: [[9999, http]]\n- name: MyApp\n  ports: [[7000, https]]\n"
    )
    got = by_name(load_signatures(BUILTIN, f))
    assert got["Jellyfin"].ports == ((9999, "http"),)
    assert got["MyApp"].ports == ((7000, "https"),)
    assert "Plex" in got


def test_bad_entry_skipped_with_log(tmp_path, caplog):
    f = tmp_path / "o.yml"
    f.write_text("- name: A\n  ports: nope\n- ports: [[1, http]]\n- name: Good\n")
    with caplog.at_level(logging.WARNING):
        got = by_name(load_signatures(BUILTIN, f))
    assert "Good" in got and "A" not in got
    assert any("entry 0" in r.message for r in caplog.records)
    assert any("entry 1" in r.message for r in caplog.records)


def test_bad_override_file_ignored(tmp_path, caplog):
    f = tmp_path / "o.yml"
    f.write_text(": : :\n  - [")
    with caplog.at_level(logging.ERROR):
        got = load_signatures(BUILTIN, f)
    assert len(got) >= 30
    assert len([r for r in caplog.records if r.levelno == logging.ERROR]) == 1


def test_missing_override_is_fine(tmp_path):
    base = load_signatures(BUILTIN)
    assert load_signatures(BUILTIN, None) == base
    assert load_signatures(BUILTIN, tmp_path / "nope.yml") == base


def test_invalid_regex_entry_skipped(tmp_path):
    f = tmp_path / "o.yml"
    f.write_text('- name: Bad\n  title: "("\n- name: Ok\n  title: "ok"\n')
    got = by_name(load_signatures(BUILTIN, f))
    assert "Bad" not in got and "Ok" in got


def test_extended_ports_are_unique_and_sorted():
    sigs = [
        Signature("a", ports=((9000, "http"), (80, "http"))),
        Signature("b", ports=((80, "http"),)),
    ]
    assert extended_ports(sigs) == [(80, "http"), (9000, "http")]
