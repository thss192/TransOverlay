from __future__ import annotations

from transoverlay.ocr import OcrBlock, OcrLine, group_lines_into_blocks


def line(text, x, y, w, h, confidence=0.99):
    return OcrLine(text=text, rect=(x, y, w, h), confidence=confidence)


def test_wrapped_lines_join_into_one_paragraph_block():
    lines = [
        line("First line", 0.10, 0.100, 0.50, 0.04),
        line("continues here", 0.10, 0.150, 0.45, 0.04),
        line("Second paragraph", 0.10, 0.280, 0.50, 0.04),
    ]
    blocks = group_lines_into_blocks(lines)
    assert len(blocks) == 2
    assert blocks[0].text == "First line\ncontinues here"
    assert blocks[0].rect == (0.10, 0.10, 0.50, 0.09)
    assert blocks[0].confidence == 0.99
    assert blocks[0].line_rects == (lines[0].rect, lines[1].rect)
    assert blocks[0].line_texts == ("First line", "continues here")
    assert blocks[1].text == "Second paragraph"
    assert blocks[1].rect == (0.10, 0.28, 0.50, 0.04)


def test_two_side_by_side_columns_stay_separate():
    lines = [
        line("Left one", 0.05, 0.10, 0.40, 0.04),
        line("Right one", 0.55, 0.10, 0.40, 0.04),
        line("Left two", 0.05, 0.15, 0.36, 0.04),
        line("Right two", 0.55, 0.15, 0.38, 0.04),
    ]
    blocks = group_lines_into_blocks(lines)
    assert len(blocks) == 2
    texts = {block.text for block in blocks}
    assert texts == {"Left one\nLeft two", "Right one\nRight two"}


def test_heading_with_extra_vertical_gap_is_its_own_block():
    lines = [
        line("A Heading", 0.10, 0.100, 0.35, 0.06),
        line("Body text comes here.", 0.10, 0.200, 0.55, 0.04),
        line("And continues here.", 0.10, 0.250, 0.50, 0.04),
    ]
    blocks = group_lines_into_blocks(lines)
    assert [block.text for block in blocks] == [
        "A Heading",
        "Body text comes here.\nAnd continues here.",
    ]


def test_low_confidence_and_blank_lines_are_filtered():
    lines = [
        line("noise", 0.1, 0.1, 0.2, 0.04, confidence=0.2),
        line("   ", 0.1, 0.2, 0.2, 0.04),
        line("valid", 0.1, 0.3, 0.2, 0.04, confidence=0.5),
    ]
    blocks = group_lines_into_blocks(lines)
    assert len(blocks) == 1
    assert blocks[0].text == "valid"
    assert all(isinstance(block, OcrBlock) for block in blocks)


def test_blocks_are_returned_in_reading_order():
    lines = [
        line("bottom", 0.1, 0.80, 0.3, 0.04),
        line("top right", 0.55, 0.10, 0.3, 0.04),
        line("top left", 0.05, 0.10, 0.3, 0.04),
    ]
    blocks = group_lines_into_blocks(lines)
    assert [block.text for block in blocks] == ["top left", "top right", "bottom"]


def test_invalid_rects_are_ignored_and_rects_are_clamped():
    lines = [
        line("bad", 0.5, 0.5, 0.0, 0.04),
        line("overflow", 0.9, 0.9, 0.5, 0.5),
    ]
    blocks = group_lines_into_blocks(lines)
    assert len(blocks) == 1
    assert blocks[0].text == "overflow"
    x, y, w, h = blocks[0].rect
    assert x == 0.9 and y == 0.9
    assert x + w <= 1.000001 and y + h <= 1.000001


def test_empty_input_returns_no_blocks():
    assert group_lines_into_blocks([]) == []


def test_bullet_and_indented_paragraph_start_new_blocks():
    lines = [
        line("Intro ends here:", 0.05, 0.100, 0.80, 0.04),
        line("· First bullet starts here", 0.08, 0.150, 0.80, 0.04),
        line("and continues here.", 0.10, 0.200, 0.80, 0.04),
        line("Final paragraph begins and continues", 0.07, 0.250, 0.80, 0.04),
        line("more of final.", 0.05, 0.300, 0.80, 0.04),
    ]
    blocks = group_lines_into_blocks(lines)
    assert [block.text for block in blocks] == [
        "Intro ends here:",
        "· First bullet starts here\nand continues here.",
        "Final paragraph begins and continues\nmore of final.",
    ]


def test_small_citation_fragment_on_same_row_is_attached_to_sentence():
    lines = [
        line("In the static setting, temporal composability reduces to lexical scoping (e.g., RAII", 0.05, 0.10, 0.80, 0.04),
        line("[4],", 0.86, 0.10, 0.04, 0.04),
        line("In the dynamic setting, both dimensions become harder.", 0.05, 0.25, 0.80, 0.04),
    ]
    blocks = group_lines_into_blocks(lines)
    assert len(blocks) == 2
    assert blocks[0].text.endswith("RAII [4],")
    assert len(blocks[0].line_rects) == 1


def test_suspicious_gap_detection_distinguishes_missing_line_from_tight_paragraph():
    from transoverlay.ocr import _has_suspicious_gap

    def entry(y, height=30.0):
        return {"x0": 50.0, "x1": 850.0, "y0": y, "y1": y + height, "conf": 0.99, "text": "x"}

    tight = [entry(100), entry(133), entry(166)]
    gapped = [entry(100), entry(133), entry(204), entry(237)]
    one_line_missing_in_dense_text = [entry(100), entry(150), entry(177)]
    assert _has_suspicious_gap(tight, 660) is False
    assert _has_suspicious_gap(gapped, 660) is True
    # At high DPI a missing dense line leaves a gap smaller than 2% of the
    # page height (the old threshold missed this case).
    assert _has_suspicious_gap(one_line_missing_in_dense_text, 1066) is True


def test_suspicious_gap_ignores_completed_sentence_and_short_heading():
    from transoverlay.ocr import _has_suspicious_gap

    def entry(y, text, width=800.0, height=30.0):
        return {"x0": 50.0, "x1": 50.0 + width, "y0": y, "y1": y + height, "conf": 0.99, "text": text}

    completed = [entry(100, "First sentence."), entry(204, "Second sentence."), entry(237, "tail")]
    heading = [entry(100, "1.1 Heading", width=200.0), entry(204, "Body text"), entry(237, "tail")]
    missing = [entry(100, "A line ending with a comma,"), entry(204, "continues here"), entry(237, "tail")]
    assert _has_suspicious_gap(completed, 660) is False
    assert _has_suspicious_gap(heading, 660) is False
    assert _has_suspicious_gap(missing, 660) is True


def test_numbered_table_of_contents_lines_split_even_without_spaces():
    lines = [
        line("1.1.Dimensions of Composability", 0.11, 0.10, 0.30, 0.02),
        line("1.2.MotivatingExamples", 0.11, 0.125, 0.22, 0.02),
        line("1.2.1. Plugin Systems", 0.14, 0.15, 0.20, 0.02),
        line("1.2.2. Self-Evolving Agent Harnesses", 0.14, 0.175, 0.34, 0.02),
    ]
    blocks = group_lines_into_blocks(lines)
    assert len(blocks) == 4
    assert [block.line_texts for block in blocks] == [(line_item.text,) for line_item in lines]


def test_short_numbered_heading_is_not_merged_into_its_paragraph():
    lines = [
        line("1.1.Dimensions of Composability", 0.09, 0.10, 0.31, 0.02),
        line("To characterize the requirements of dynamic composition, we identify two dimensions.", 0.09, 0.125, 0.80, 0.02),
    ]
    blocks = group_lines_into_blocks(lines)
    assert [block.text for block in blocks] == [
        "1.1.Dimensions of Composability",
        "To characterize the requirements of dynamic composition, we identify two dimensions.",
    ]
