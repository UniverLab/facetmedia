"""``facet skill`` reflow: paragraphs and list items on one line, code kept verbatim."""

from __future__ import annotations

from facetmedia.skill_reflow import reflow

WRAPPED = """\
---
name: sample
description: A sample skill used to test the reflow of printed text.
---

# Sample

Run the tool and read the result before you trust it, so one line stays one line.

- first item that is wrapped
  onto a second line with indentation
- second item

| column | value |
|--------|-------|
| a      | 1     |

```bash
facet describe echo
this line is deliberately much longer than seventy-five columns so that reflow must not wrap it
```
"""

UNWRAPPED = """\
---
name: sample
description: A sample skill used to test the reflow of printed text.
---

# Sample

Run the tool and read the result before you trust it, so one line stays one line.

- first item that is wrapped onto a second line with indentation
- second item

| column | value |
|--------|-------|
| a      | 1     |

```bash
facet describe echo
this line is deliberately much longer than seventy-five columns so that reflow must not wrap it
```
"""


def test_wrapped_paragraph_becomes_one_line() -> None:
    out = reflow("Keep the prose\non one line\nplease.\n")
    assert out == "Keep the prose on one line please.\n"


def test_list_item_with_indented_continuation_is_one_line() -> None:
    out = reflow("- alpha beta\n  gamma delta\n- epsilon\n")
    assert out == "- alpha beta gamma delta\n- epsilon\n"


def test_fenced_block_keeps_long_lines_and_inner_blank_lines() -> None:
    fence = "```text\n" + "x" * 120 + "\n\n\n" + "tail\n```\n"
    assert reflow(fence) == fence


def test_tilde_fence_keeps_its_contents() -> None:
    fence = "~~~\nline one\n\n   indented   spacing  \n~~~\n"
    assert reflow(fence) == fence


def test_table_heading_and_front_matter_are_unchanged() -> None:
    front = "---\nname: a\ndescription: a long enough description here\n---\n"
    heading = "## Pieces\n"
    table = "| a | b |\n|---|---|\n| 1 | 2 |\n"
    quote = "> quoted line one\n> quoted line two\n"
    rule = "---\n"
    text = front + "\n" + heading + table + quote + rule
    assert reflow(text) == front + "\n" + heading + table + quote + rule


def test_front_matter_is_copied_before_the_body_reflows() -> None:
    text = "---\nname: a\ndescription: wrapped\nvalue\n---\nbody line\ncontinues\n"
    out = reflow(text)
    assert out.startswith("---\nname: a\ndescription: wrapped\nvalue\n---\n")
    assert out.endswith("body line continues\n")


def test_inline_code_split_across_lines_stays_whole() -> None:
    out = reflow("Run `facet describe <capability>\n--json` before you pull.\n")
    assert out == "Run `facet describe <capability> --json` before you pull.\n"


def test_no_word_is_lost_or_changed() -> None:
    assert reflow(WRAPPED).split() == WRAPPED.split()


def test_reflow_is_idempotent() -> None:
    once = reflow(WRAPPED)
    assert reflow(once) == once


def test_wrapped_and_unwrapped_sources_print_the_same() -> None:
    assert reflow(WRAPPED) == reflow(UNWRAPPED)


def test_two_or_more_blank_lines_become_one() -> None:
    assert reflow("one\n\n\n\ntwo\n") == "one\n\ntwo\n"


def test_leading_blank_lines_are_dropped() -> None:
    assert reflow("\n\nalpha\n") == "alpha\n"


def test_empty_text_stays_empty() -> None:
    assert reflow("") == ""


def test_list_items_are_never_merged() -> None:
    out = reflow("1. first\n2. second\n3) third\n* star\n+ plus\n")
    assert out == "1. first\n2. second\n3) third\n* star\n+ plus\n"


def test_front_matter_close_with_trailing_spaces_still_reflows_body() -> None:
    text = "---\nname: a\ndescription: long enough description here\n---  \nbody line\ncontinues\n"
    assert reflow(text).endswith("body line continues\n")
