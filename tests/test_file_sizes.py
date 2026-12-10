from pathlib import Path


def test_no_source_file_over_300_lines():
    root = Path(__file__).parent.parent / "app"
    too_big = [
        (p, n)
        for p in root.rglob("*")
        if p.suffix in (".py", ".html")
        for n in [len(p.read_text().splitlines())]
        if n > 300
    ]
    assert too_big == []
