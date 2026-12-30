"""Turn a document into passages. The same input always gives the same passages.

Rules for "heading-v1":
- In Markdown, each heading that starts with "#" opens a section, except inside a fenced
  code block. Underlined headings are treated as ordinary text.
- Plain text is one section with no heading.
- A section without text produces no passage. Sections are numbered in order: 1, 2, 3.
- A section longer than MAX_PASSAGE_CHARS is split into 3.1, 3.2 and so on, at the last
  paragraph, line, sentence or word break that fits. Passages do not overlap.
- A passage is an exact slice of the source: source[start:end] == text.

Changing any rule needs a new CHUNKER name. Existing versions keep their passages.
"""

import re
from dataclasses import dataclass
from typing import Literal

SourceFormat = Literal["markdown", "text"]

MAX_PASSAGE_CHARS = 1200
MAX_PASSAGES = 500
CHUNKER = f"heading-v1/max-{MAX_PASSAGE_CHARS}"

LINE = re.compile(r"[^\n]*\n|[^\n]+")
FENCE = re.compile(r" {0,3}(`{3,}|~{3,})(.*)")
HEADING = re.compile(r" {0,3}#{1,6}(?:[ \t]+(.*?))?(?:[ \t]+#+)?[ \t]*")
# Preferred places to split, best first: paragraph, line, sentence, word.
BREAKS = [re.compile(p) for p in (r"\n[ \t\r]*\n", r"\n", r"[.!?][\"')\]]*\s", r"\s")]


class IngestionFailed(Exception):
    """The file is readable, but it cannot be turned into passages."""


@dataclass(frozen=True)
class Chunk:
    section: str
    heading: str | None
    start: int
    end: int


def chunk(source: str, source_format: SourceFormat) -> list[Chunk]:
    chunks: list[Chunk] = []
    number = 0
    for heading, start, end in _sections(source, source_format):
        parts = _split(source, start, end)
        if not parts:
            continue
        number += 1
        for index, (part_start, part_end) in enumerate(parts, start=1):
            section = str(number) if len(parts) == 1 else f"{number}.{index}"
            chunks.append(Chunk(section, heading, part_start, part_end))
    if not chunks:
        raise IngestionFailed("The document has headings but no text below them.")
    if len(chunks) > MAX_PASSAGES:
        raise IngestionFailed(
            f"The document has {len(chunks)} passages. The limit is {MAX_PASSAGES}."
        )
    return chunks


def _sections(source: str, source_format: SourceFormat) -> list[tuple[str | None, int, int]]:
    if source_format == "text":
        return [(None, 0, len(source))]
    sections: list[tuple[str | None, int, int]] = []
    heading: str | None = None
    start = 0
    open_fence: str | None = None
    for match in LINE.finditer(source):
        line = match.group().rstrip("\r\n")
        fence = FENCE.fullmatch(line)
        if open_fence:
            # An unclosed fence runs to the end of the document, as in CommonMark.
            if fence and fence[1].startswith(open_fence) and not fence[2].strip():
                open_fence = None
        elif fence:
            open_fence = fence[1]
        elif found := HEADING.fullmatch(line):
            sections.append((heading, start, match.start()))
            heading, start = found[1] or None, match.end()
    sections.append((heading, start, len(source)))
    return sections


def _split(source: str, start: int, end: int) -> list[tuple[int, int]]:
    parts: list[tuple[int, int]] = []
    while True:
        while start < end and source[start].isspace():
            start += 1
        while end > start and source[end - 1].isspace():
            end -= 1
        if start == end:
            return parts
        if end - start <= MAX_PASSAGE_CHARS:
            return [*parts, (start, end)]
        cut = start + _break_point(source[start : start + MAX_PASSAGE_CHARS])
        part_end = cut
        while source[part_end - 1].isspace():
            part_end -= 1
        parts.append((start, part_end))
        start = cut


def _break_point(window: str) -> int:
    # Ignore breaks in the first quarter, so that splitting does not leave tiny passages.
    for pattern in BREAKS:
        ends = [m.end() for m in pattern.finditer(window) if m.end() > len(window) // 4]
        if ends:
            return ends[-1]
    return len(window)
