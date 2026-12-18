from __future__ import annotations

from transoverlay.textproc import clean_captured_text, strip_reasoning_stream


def _run(chunks):
    return "".join(strip_reasoning_stream(chunks))


def test_clean_captured_text():
    assert clean_captured_text(None) == ""
    assert clean_captured_text("  hello world\r\n") == "hello world"
    assert clean_captured_text("\ufeff\u200b你好\x00\r\n") == "你好"
    assert clean_captured_text("  first\n\n  second  ") == "first\n\n  second"
    assert clean_captured_text(" \n\t ") == ""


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
