"""The yes / no / unclear check that gates ticket creation."""

import pytest

from app.services.confirmation import classify_confirmation


@pytest.mark.parametrize("text", [
    "Yes, create the ticket", "yes please", "ok", "Okay, go ahead.", "sure, that's correct", "Create it",
    "YES", "yes, all details are correct",
    "haan bana do", "haan ji", "theek hai, kar do", "ha", "sahi hai, bana do",
    "हाँ, बना दो", "हाँ।", "जी हाँ", "ठीक है",
    # Spoken to Mira in voice mode
    "Yes Mira, create it", "yes Mira", "Yes, I confirm", "okay Mira go ahead",
])
def test_clear_yes(text):
    assert classify_confirmation(text) == "yes"


@pytest.mark.parametrize("text", [
    "No, cancel the ticket", "no", "nope", "cancel", "don't create it", "not now", "yes no",
    "nahi", "mat banao", "rehne do", "nahi chahiye",
    "नहीं", "मत बनाओ", "रहने दो",
])
def test_clear_no(text):
    assert classify_confirmation(text) == "no"


@pytest.mark.parametrize("text", [
    "", "   ", "wait", "what is the category?", "yes but change my email",
    "Yes. Also, what about internships for 2027?", "my email is wrong", "hmm",
    "yes " * 13,  # too long to be a plain confirmation
    "yes Mira but I want to change my email",  # a name doesn't make a change request a yes
    "Mira",
])
def test_anything_else_is_unclear(text):
    assert classify_confirmation(text) == "unclear"
