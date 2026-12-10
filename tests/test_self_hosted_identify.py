from app.extensions.self_hosted.identify import UNKNOWN, Signals, identify
from app.extensions.self_hosted.signatures import Signature

SIGS = [
    Signature("Jellyfin", ports=((8096, "http"),), title="jellyfin", hostname="jellyfin"),
    Signature("Grafana", ports=((3000, "http"),), title="grafana"),
    Signature("Portainer", ports=((9000, "http"),), title="portainer"),
]


def ident(sig, **kw):
    return identify("10.0.0.5", sig, SIGS, **kw)


def test_label_wins():
    s = ident(Signals(8096, "http", title="Jellyfin"), label="Kitchen NAS")
    assert (s.name, s.confidence, s.why) == ("Kitchen NAS", "certain", "set by you")
    assert s.label == "Kitchen NAS"


def test_endpoint_hit_is_certain_with_version():
    s = ident(Signals(1234, "http", endpoint_hits=("Jellyfin",), version="10.8"))
    assert (s.name, s.confidence, s.version) == ("Jellyfin", "certain", "10.8")
    assert "endpoint" in s.why


def test_title_alone_is_likely_and_two_signals_raise_it():
    sig = Signals(1234, "http", title="Jellyfin - Home")
    assert ident(sig).confidence == "likely"
    sig = Signals(8096, "http", title="Jellyfin - Home")
    assert ident(sig, hostname="jellyfin-01").confidence == "certain"


def test_hostname_or_port_alone_do_not_name_a_service():
    # a device named "jellyfin-01" runs other things on other ports
    s = ident(Signals(1234, "http"), hostname="jellyfin-01")
    assert s.name == UNKNOWN
    # a port alone is only a hint, shown in the "why"
    s = ident(Signals(3000, "http"))
    assert s.name == UNKNOWN and "Grafana" in s.why and s.confidence == "guess"


def test_hostname_with_its_default_port_is_likely():
    s = ident(Signals(8096, "http"), hostname="jellyfin-01")
    assert (s.name, s.confidence) == ("Jellyfin", "likely")


def test_conflict_stronger_signal_wins():
    s = ident(Signals(9000, "http", title="Grafana", endpoint_hits=("Portainer",)))
    assert s.name == "Portainer" and "Grafana" in s.conflict


def test_untitled_unmatched_service_is_unknown():
    s = ident(Signals(7777, "http", title=""))
    assert (s.name, s.confidence) == ("n/a", "guess")


def test_unmatched_title_is_kept_as_raw_title():
    s = ident(Signals(7777, "http", title="Mystery Box"))
    assert (s.name, s.confidence, s.raw_title) == ("Mystery Box", "guess", "Mystery Box")


def test_url_omits_default_ports():
    assert ident(Signals(80, "http")).url == "http://10.0.0.5"
    assert ident(Signals(443, "https")).url == "https://10.0.0.5"
    assert ident(Signals(8096, "http")).url == "http://10.0.0.5:8096"


def test_shared_or_generic_port_is_not_a_signal():
    sigs = [Signature("A", ports=((80, "http"), (3000, "http"), (7000, "http"))),
            Signature("B", ports=((80, "http"), (3000, "http"))),
            Signature("C", ports=((443, "https"),))]
    for port, scheme in ((80, "http"), (3000, "http"), (443, "https")):
        assert identify("10.0.0.5", Signals(port, scheme), sigs).name == UNKNOWN
    # a port only one app claims is a hint in the "why", never a name
    s = identify("10.0.0.5", Signals(7000, "http"), sigs)
    assert s.name == UNKNOWN and "A" in s.why


def test_unmatched_page_title_becomes_a_guess_named_after_it():
    from app.extensions.self_hosted.identify import Signals, identify
    s = identify("10.0.0.5", Signals(port=5002, scheme="http", title="Xiaomi Token Server"), [])
    assert (s.name, s.confidence) == ("Xiaomi Token Server", "guess")


def test_generic_titles_stay_unknown():
    from app.extensions.self_hosted.identify import UNKNOWN, Signals, identify
    for t in ("Welcome to nginx!", "Index of /", "Login", "404 Not Found", ""):
        assert identify("10.0.0.5", Signals(port=5002, scheme="http", title=t), []).name == UNKNOWN


def test_table_scheme_is_a_hint_only_plex_on_https_is_still_plex():
    from app.extensions.self_hosted.identify import Signals, identify
    from app.extensions.self_hosted.signatures import Signature
    plex = Signature(name="Plex", ports=((32400, "http"),), title="plex")
    s = identify("10.0.0.5", Signals(32400, "https", title="Plex"), [plex])
    assert s.name == "Plex" and s.confidence == "certain"
