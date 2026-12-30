import pytest

from resolveops_api.chunking import MAX_PASSAGE_CHARS, MAX_PASSAGES, Chunk, IngestionFailed, chunk


def texts(source: str, chunks: list[Chunk]) -> list[str]:
    return [source[c.start : c.end] for c in chunks]


def test_headings_open_sections_and_offsets_point_at_the_source() -> None:
    source = "Intro 🚚.\r\n\r\n# Title\r\n## First ##\r\nOne é.\r\n\r\n## Empty\n### Second\nTwo.\n"
    chunks = chunk(source, "markdown")
    assert [(c.section, c.heading) for c in chunks] == [
        ("1", None),
        ("2", "First"),
        ("3", "Second"),
    ]
    assert texts(source, chunks) == ["Intro 🚚.", "One é.", "Two."]


def test_only_real_headings_split_the_document() -> None:
    source = (
        "## Real\n#hashtag\n```\n## in code\n```\n~~~\n```\n## still code\n~~~\nafter\n## Next\nx"
    )
    assert [c.heading for c in chunk(source, "markdown")] == ["Real", "Next"]
    unclosed = "## A\ntext\n```\n## never closed\n"
    assert [c.heading for c in chunk(unclosed, "markdown")] == ["A"]
    assert [c.heading for c in chunk("## Not a heading\ntext", "text")] == [None]


@pytest.mark.parametrize(
    ("unit", "ending"),
    [
        ("A sentence of words here. " * 5 + "\n\n", "."),
        ("A line of words without any stop\n", "stop"),
        ("Short sentence here. ", "."),
        ("word ", "word"),
        ("x", "x"),
    ],
)
def test_oversized_sections_split_at_the_best_break_without_losing_text(
    unit: str, ending: str
) -> None:
    body = unit * (3 * MAX_PASSAGE_CHARS // len(unit))
    source = f"## Long\n{body}\n## Short\nend"
    chunks = chunk(source, "markdown")
    long = [c for c in chunks if c.heading == "Long"]
    assert [c.section for c in long] == [f"1.{i}" for i in range(1, len(long) + 1)]
    assert chunks[-1].section == "2"
    assert all(0 < c.end - c.start <= MAX_PASSAGE_CHARS for c in chunks)
    assert all(text.endswith(ending) for text in texts(source, long)[:-1])
    # Joining the passages gives back everything except the space between them.
    assert "".join("".join(texts(source, long)).split()) == "".join(body.split())
    assert all(a.end <= b.start for a, b in zip(chunks, chunks[1:], strict=False))
    assert chunk(source, "markdown") == chunks


def test_documents_that_cannot_become_passages_are_refused() -> None:
    with pytest.raises(IngestionFailed, match="no text"):
        chunk("# Only\n## Headings\n", "markdown")
    with pytest.raises(IngestionFailed, match=f"{MAX_PASSAGES + 1} passages"):
        chunk("## H\ntext\n" * (MAX_PASSAGES + 1), "markdown")
