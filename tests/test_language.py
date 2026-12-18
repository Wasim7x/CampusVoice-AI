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
