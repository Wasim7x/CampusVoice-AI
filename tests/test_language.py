import pytest

from app.services.language import detect_language


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Are there any AI internships available for the 2027 batch?", "en"),
        ("What is the minimum CGPA required for this company?", "en"),
        ("I have an issue with my placement registration. Can you raise a ticket?", "en"),
        ("Do you know the deadline? Thanks", "en"),
        ("Mujhe placement ke liye kaunse documents chahiye?", "hinglish"),
        ("Mera ticket status kya hai?", "hinglish"),
        ("kya hai", "hinglish"),
        ("Registration page pe error aa raha hai, ticket raise kar do", "hinglish"),
        ("मुझे प्लेसमेंट के लिए कौन से दस्तावेज़ चाहिए?", "hi"),
        ("मेरा CC-7K4M2Q टिकट का स्टेटस क्या है?", "hi"),
        ("", "en"),
        ("2027", "en"),
    ],
)
def test_detect_language(text, expected):
    assert detect_language(text) == expected


# ---------- Mira: automatic language detection (scored, with requests and context) ----------

from app.services.language import analyze_language, requested_language  # noqa: E402


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        # The four scenarios from the Mira brief
        ("What are the eligibility requirements for campus placements?", "en"),
        ("मुझे कैंपस प्लेसमेंट के लिए क्या करना होगा?", "hi"),
        ("Mujhe placement registration ka process samjhao.", "hinglish"),
        ("Tell me about placement opportunities.", "en"),
        # Code-mixed: Hindi grammar wins even with English words in it
        ("Can you tell me ki eligibility kya hai?", "hinglish"),
        ("I want to know kya placement ke liye registration zaroori hai", "hinglish"),
        ("Main 2027 batch se hoon", "hinglish"),  # "main" is also English, so it isn't the evidence
        ("ppo kya hota hai", "hinglish"),
        ("मुझे TCS के लिए eligibility बताओ", "hi"),
        # English, including words that look Hindi-ish
        ("I have a backlog, can I sit for placements?", "en"),
        ("Is the bazaar open on Sunday?", "en"),
        ("Can I write the exam in Hindi?", "en"),  # about Hindi, not a request to reply in it
    ],
)
def test_detects_language_of_full_sentences(text, expected):
    assert analyze_language(text).language == expected


def test_not_only_a_keyword_list():
    # "dikhaiye" and "saal" are in no word list: the verb ending (-iye) and the letter pair "aa"
    # are what count, together with the "ke" postposition.
    decision = analyze_language("Pichle saal ke results dikhaiye")
    assert decision.language == "hinglish" and decision.reason == "words"
    # Hindi puts the verb last: the same words score higher when the clause ends in "hai".
    assert analyze_language("hai kya eligibility").hindi_score < analyze_language("eligibility kya hai").hindi_score


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Achha, ab mujhe eligibility criteria Hindi mein samjhao.", "hi"),  # from the brief
        ("Please reply in English", "en"),
        ("reply in English please", "en"),
        ("Can you explain this in English?", "en"),
        ("switch to Hindi", "hi"),
        ("हिंदी में बताइए", "hi"),
        ("Hinglish mein baat karo", "hinglish"),
        ("English please", "en"),
        ("Hindi mein nahi, English mein batao", "en"),  # two languages named: the last one is the request
        ("Can I write the exam in Hindi?", None),
        ("Is there a Hindi teacher vacancy?", None),
        ("Mujhe placement ke baare mein batao", None),
    ],
)
def test_explicit_language_requests(text, expected):
    assert requested_language(text) == expected


def test_a_request_overrides_the_language_it_is_written_in():
    decision = analyze_language("Achha, ab mujhe eligibility criteria Hindi mein samjhao.", previous="en")
    assert (decision.language, decision.reason) == ("hi", "request")


@pytest.mark.parametrize(
    ("text", "previous"),
    [
        ("ok", "hi"),
        ("yes please", "hinglish"),  # a confirmation must not flip the language mid-ticket
        ("Yes, create the ticket", "hi"),  # one grammar word ("the") is not a language switch
        ("2027", "hi"),
        ("Demo Company", "hinglish"),
        ("Rahul Sharma, rahul@example.com, registration problem", "hi"),
        ("nahi", "en"),  # a one-word answer keeps the conversation's language
        ("thanks", "hinglish"),
    ],
)
def test_short_or_neutral_messages_keep_the_conversation_language(text, previous):
    decision = analyze_language(text, previous=previous)
    assert (decision.language, decision.reason) == (previous, "context")


@pytest.mark.parametrize(
    ("text", "previous", "expected"),
    [
        ("What are the eligibility requirements for campus placements?", "hi", "en"),
        ("Mujhe placement registration ka process samjhao.", "en", "hinglish"),
        ("मुझे कैंपस प्लेसमेंट के लिए क्या करना होगा?", "en", "hi"),
        ("What about Infosys?", "hinglish", "en"),
        ("हाँ", "en", "hi"),  # Devanagari is unambiguous even when short
    ],
)
def test_the_previous_language_never_overrides_a_clear_new_one(text, previous, expected):
    assert analyze_language(text, previous=previous).language == expected


def test_no_evidence_and_no_conversation_defaults_to_english():
    assert analyze_language("Hi Mira") == analyze_language("Hi Mira", previous=None)
    assert (analyze_language("Hi Mira").language, analyze_language("Hi Mira").reason) == ("en", "default")
    assert analyze_language("   ").reason == "default"


def test_names_do_not_make_english_look_hindi():
    # "bh" / "kh" in Indian names are Hindi-looking letter pairs, but the English grammar wins.
    assert analyze_language("My name is Abhishek Khanna", previous="hinglish").language == "en"


def test_language_switching_through_a_conversation():
    """The brief's scenario 4, plus a short reply and a switch back."""
    turns = [
        ("Tell me about placement opportunities.", "en", "words"),
        ("Achha, ab mujhe eligibility criteria Hindi mein samjhao.", "hi", "request"),
        ("ok", "hi", "context"),
        ("Mujhe registration ka process bhi batao", "hinglish", "words"),
        ("What is the deadline for Demo Company?", "en", "words"),
    ]
    previous = None
    for text, language, reason in turns:
        decision = analyze_language(text, previous=previous)
        assert (decision.language, decision.reason) == (language, reason), text
        previous = decision.language
