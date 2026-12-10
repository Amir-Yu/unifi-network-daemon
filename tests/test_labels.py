import pytest

from app.web.labels import duration, verb_label

TABLE = [
    ("block", "Blocked by Rules"),
    ("unblock", "Unblocked by Rules"),
    ("kick", "Kicked by Rules"),
    ("report", "Reported by Rules"),
    ("notify", "Notified by Rules"),
    ("would_block", "Would block (dry run)"),
    ("would_unblock", "Would unblock (dry run)"),
    ("would_kick", "Would kick (dry run)"),
    ("block_failed", "Block failed"),
    ("unblock_failed", "Unblock failed"),
    ("kick_failed", "Kick failed"),
    ("connected", "Joined the network"),
    ("disconnected", "Left the network"),
    ("expire_unblock", "Block expired"),
    ("expire_unblock_failed", "Block expiry failed"),
    ("manual_block", "Blocked manually"),
    ("manual_unblock", "Unblocked manually"),
    ("manual_kick", "Kicked manually"),
    ("released", "Released manually in UniFi"),
    ("released_cleared", "Release cleared"),
    ("health_changed", "Controller health changed"),
    ("some_new_verb", "Some new verb"),
]


@pytest.mark.parametrize("verb,label", TABLE)
def test_verb_labels(verb, label):
    assert verb_label(verb, "Rules") == label


def test_by_label_without_an_extension_drops_the_suffix():
    assert verb_label("block", "") == "Blocked"


@pytest.mark.parametrize(
    "secs,text",
    [
        (0, "0s"),
        (30, "30s"),
        (59.9, "59s"),
        (60, "1 min"),
        (120, "2 min"),
        (300, "5 min"),
    ],
)
def test_duration(secs, text):
    assert duration(secs) == text
