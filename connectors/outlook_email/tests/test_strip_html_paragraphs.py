"""_strip_html keeps paragraph gaps (at most one blank line) instead of gluing everything together."""

from connectors.outlook_email.server import _strip_html


def test_paragraphs_are_separated_by_one_blank_line():
    html = "<p>Dear Sir,</p><p>My car is still at the garage.</p><p>Best wishes,</p><p>Ahmed</p>"
    assert (
        _strip_html(html) == "Dear Sir,\n\nMy car is still at the garage.\n\nBest wishes,\n\nAhmed"
    )


def test_signature_does_not_run_into_the_closing():
    html = "<div>Best wishes,</div><div><br></div><div>Ahmed Ali</div><div>Mobile: 0501234567</div>"
    assert _strip_html(html) == "Best wishes,\n\nAhmed Ali\nMobile: 0501234567"


def test_outlook_empty_paragraphs_never_stack_more_than_one_blank_line():
    html = "<p>One</p><p><o:p>&nbsp;</o:p></p><p><o:p>&nbsp;</o:p></p><p>Two</p>"
    assert _strip_html(html) == "One\n\nTwo"


def test_nested_wrapper_divs_do_not_add_blank_lines():
    html = '<div dir="ltr"><div>Line one</div></div><div>Line two</div>'
    assert _strip_html(html) == "Line one\nLine two"


def test_br_runs_keep_a_single_gap_and_text_is_trimmed():
    assert _strip_html("  Hello<br><br><br><br>World  ") == "Hello\n\nWorld"


def test_plain_text_and_entities_are_unchanged():
    assert _strip_html("Tom &amp; Jerry&nbsp;rule") == "Tom & Jerry rule"
    assert _strip_html("no markup\n\nkept as is") == "no markup\n\nkept as is"
