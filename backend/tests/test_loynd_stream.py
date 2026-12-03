"""Reading Løynd's streamed frames, including the ones that are not answers.

Every frame here arrives over the network from another process, so the parser's
job is as much about what it refuses as what it reads: a frame it cannot
understand must cost nothing, and a frame that says the generation failed must
not be mistaken for content.
"""

from __future__ import annotations

import pytest

from myntos.integrations.loynd import (
    LoyndUnavailableError,
    StreamChunk,
    _delta,
    _delta_events,
    _ThinkTagFilter,
)


def test_a_content_delta_is_the_text_in_it() -> None:
    line = 'data: {"choices":[{"index":0,"delta":{"content":"Kjøp av"}}]}'
    assert _delta(line) == ["Kjøp av"]


@pytest.mark.parametrize(
    "line",
    [
        "",
        ":ping",
        "event: message",
        "data: [DONE]",
        "data: ",
        # The opening frame, which carries a role and no text.
        'data: {"choices":[{"index":0,"delta":{"role":"assistant"}}]}',
        # The closing one, which carries a finish reason and no text.
        'data: {"choices":[{"index":0,"delta":{},"finish_reason":"stop"}]}',
        # The usage frame, which has no choices at all.
        'data: {"choices":[],"usage":{"total_tokens":76}}',
        # Not JSON. A frame we cannot read is not a reason to abandon the rest.
        "data: {this is not json",
        # JSON, but not an object.
        "data: [1, 2, 3]",
        # An empty string is not a piece of an answer.
        'data: {"choices":[{"delta":{"content":""}}]}',
    ],
)
def test_everything_that_is_not_content_is_nothing(line: str) -> None:
    assert _delta(line) == []


def test_a_models_monologue_is_not_its_answer() -> None:
    """`reasoning_content` has its own channel, and it is not the description.

    Streaming it into the field would type a model's thinking into the text
    that goes in the ledger.
    """
    line = 'data: {"choices":[{"delta":{"reasoning_content":"Let me think"}}]}'
    assert _delta(line) == []


def test_a_failure_after_the_first_byte_is_raised() -> None:
    """The status line is already spent by then, so the error arrives as a frame.

    Raising is what lets the caller keep the pieces that did arrive and stop
    asking for more — see extraction.extract_streaming.
    """
    with pytest.raises(LoyndUnavailableError):
        _delta('data: {"error":{"message":"capacity","type":"overloaded_error"}}')


def test_delta_events_separates_reasoning_formats_from_content() -> None:
    assert _delta_events('data: {"choices":[{"delta":{"reasoning_content":"Steg 1"}}]}') == [
        StreamChunk("reasoning", "Steg 1")
    ]
    assert _delta_events('data: {"choices":[{"delta":{"reasoning":"Alternativt felt"}}]}') == [
        StreamChunk("reasoning", "Alternativt felt")
    ]
    vertex_thought = (
        'data: {"choices":[{"delta":{"content":"Vurderer fristen",'
        '"extra_content":{"google":{"thought":true}}}}]}'
    )
    assert _delta_events(vertex_thought) == [StreamChunk("reasoning", "Vurderer fristen")]
    assert _delta(vertex_thought) == []

    mixed = 'data: {"choices":[{"delta":{"reasoning_content":"Tenker...","content":"Svar."}}]}'
    assert _delta_events(mixed) == [
        StreamChunk("reasoning", "Tenker..."),
        StreamChunk("content", "Svar."),
    ]
    assert _delta(mixed) == ["Svar."]


def test_think_tag_filter_splits_leading_think_block_across_chunks() -> None:
    filt = _ThinkTagFilter()
    out: list[StreamChunk] = []
    for piece in ["<thi", "nk>Sjekker ", "RF-1086</th", "ink>\n\nFristen er 31. januar."]:
        out.extend(filt.feed(StreamChunk("content", piece)))
    out.extend(filt.finish())
    reasoning = "".join(c.text for c in out if c.kind == "reasoning")
    content = "".join(c.text for c in out if c.kind == "content")
    assert reasoning == "Sjekker RF-1086"
    assert content == "Fristen er 31. januar."


def test_think_tag_filter_also_splits_google_thought_tags_across_chunks() -> None:
    filt = _ThinkTagFilter()
    out: list[StreamChunk] = []
    for piece in ["<thou", "ght>Vurderer ", "RF-1086</thou", "ght>\nFristen er 31. januar."]:
        out.extend(filt.feed(StreamChunk("content", piece)))
    out.extend(filt.finish())
    reasoning = "".join(c.text for c in out if c.kind == "reasoning")
    content = "".join(c.text for c in out if c.kind == "content")
    assert reasoning == "Vurderer RF-1086"
    assert content == "Fristen er 31. januar."
