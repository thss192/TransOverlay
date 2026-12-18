from __future__ import annotations

from transoverlay.textproc import prepare_translation_source, strip_reasoning_stream


def _run(chunks):
    return "".join(strip_reasoning_stream(chunks))


def test_plain_text_passes_through_unchanged():
    assert _run(["Hello", " world", "! 你好"]) == "Hello world! 你好"
    assert _run(["  leading spaces"]) == "  leading spaces"
    assert _run(["<div>hi</div>"]) == "<div>hi</div>"


def test_think_block_split_across_chunks_is_removed():
    result = _run(["<thi", "nk>secret</thi", "nk>你好", "，世界"])
    assert result == "你好，世界"
    assert "secret" not in result


def test_think_block_with_leading_whitespace_is_removed():
    result = _run(["  <think>\nreasoning\n</think>\n\nFinal answer"])
    assert result == "\n\nFinal answer"


def test_unclosed_think_block_is_discarded():
    assert _run(["<think>never closes", " more"]) == ""
    assert _run(["<think>"]) == ""


def test_only_leading_think_block_is_filtered():
    assert _run(["A <think>literal</think> B"]) == "A <think>literal</think> B"


def test_partial_think_prefix_at_eof_is_not_lost():
    assert _run(["<thi"]) == "<thi"


def test_think_only_with_empty_answer_yields_nothing():
    assert _run(["<think>something</think>"]) == ""
    assert _run(["</think>answer"]) == "</think>answer"


def test_prepare_translation_source_joins_wrapped_lines_and_dehyphenates():
    source = prepare_translation_source(
        [
            "To characterize the requirements of dynamic composition, we identify two orthogonal dimen-",
            "sions beyond the well-studied algebraic aspects of composition:",
        ]
    )
    assert source == (
        "To characterize the requirements of dynamic composition, we identify two orthogonal "
        "dimensions beyond the well-studied algebraic aspects of composition:"
    )


def test_prepare_translation_source_keeps_bullet_and_joins_component():
    source = prepare_translation_source(
        [
            "· Spatial composability addresses the space dimension: components must be able to",
            "declare, discover, and resolve their dependencies in a structured and verifiable manner.",
            "This requires managing dependency topology and coordinating com-",
            "ponent lifecycles in response to dependency changes.",
        ]
    )
    assert source.startswith("• Spatial composability")
    assert "coordinating component lifecycles" in source
    assert "\n" not in source
