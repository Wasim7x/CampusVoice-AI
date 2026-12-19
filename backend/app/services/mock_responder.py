"""Placeholder replies for LLM_PROVIDER=mock (no API key configured).

They let the app run end to end without an AI model, including the language pipeline: a Hindi
message gets a Hindi placeholder, so the language label and the Hindi voice can be checked too.
They follow the project's honesty rules anyway: they never state placement facts and never claim
that an action happened. Mira speaks of herself in the feminine form in Hindi and Hinglish.
"""

import re

from app.services.language import Language

_TOKEN = re.compile(r"[a-z]+|[\u0900-\u097F]+")

_GREETINGS = {"hi", "hello", "hey", "namaste", "namaskar", "hii", "नमस्ते", "नमस्कार", "हेलो"}
_SUPPORT_WORDS = {
    "ticket", "issue", "problem", "complaint", "error", "help", "status", "madad", "dikkat", "samasya",
    "टिकट", "समस्या", "शिकायत", "मदद", "दिक्कत", "स्टेटस",
}
_PLACEMENT_WORDS = {
    "placement", "placements", "internship", "internships", "company", "companies",
    "cgpa", "job", "jobs", "batch", "hiring", "eligibility", "eligible", "deadline", "naukri",
    "प्लेसमेंट", "इंटर्नशिप", "कंपनी", "कंपनियां", "नौकरी", "पात्रता", "बैच", "डेडलाइन",
}

REPLIES: dict[str, dict[Language, str]] = {
    "support": {
        "en": (
            "[Mock mode] It sounds like you need support, but no AI model is configured, so I can't "
            "raise or look up tickets from chat, and no ticket has been created. You can still use the "
            "ticket API, or configure an AI model in .env."
        ),
        "hi": (
            "[Mock mode] लगता है आपको सहायता चाहिए, लेकिन कोई AI मॉडल सेट नहीं है, इसलिए मैं चैट से टिकट "
            "न बना सकती हूँ न देख सकती हूँ, और कोई टिकट नहीं बनाया गया है। आप टिकट API इस्तेमाल कर सकते हैं, "
            "या .env में AI मॉडल सेट करें।"
        ),
        "hinglish": (
            "[Mock mode] Lagta hai aapko support chahiye, lekin koi AI model set nahi hai, isliye main chat "
            "se ticket na bana sakti hoon na dekh sakti hoon, aur koi ticket nahi bana hai. Aap ticket API "
            "use kar sakte hain, ya .env mein AI model set kijiye."
        ),
    },
    "placement": {
        "en": (
            "[Mock mode] No AI model is configured, so I can't understand placement questions or "
            "search the placement records from chat, and I won't guess. Configure an AI model in "
            ".env to enable placement answers."
        ),
        "hi": (
            "[Mock mode] कोई AI मॉडल सेट नहीं है, इसलिए मैं चैट से प्लेसमेंट के सवाल नहीं समझ सकती और "
            "रिकॉर्ड नहीं खोज सकती, और मैं अंदाज़ा नहीं लगाऊँगी। प्लेसमेंट के जवाबों के लिए .env में AI मॉडल सेट करें।"
        ),
        "hinglish": (
            "[Mock mode] Koi AI model set nahi hai, isliye main chat se placement ke sawaal nahi samajh "
            "sakti aur records search nahi kar sakti, aur main guess nahi karungi. Placement answers ke "
            "liye .env mein AI model set kijiye."
        ),
    },
    "greeting": {
        "en": "[Mock mode] Hi, I'm Mira! The connection to the CampusConnect server is working.",
        "hi": "[Mock mode] नमस्ते, मैं मीरा हूँ! CampusConnect सर्वर से कनेक्शन ठीक काम कर रहा है।",
        "hinglish": "[Mock mode] Namaste, main Mira hoon! CampusConnect server se connection theek kaam kar raha hai.",
    },
    "other": {
        "en": (
            "[Mock mode] Your message reached the CampusConnect server, but no AI model is configured "
            "(LLM_PROVIDER=mock), so this is a placeholder reply."
        ),
        "hi": (
            "[Mock mode] आपका संदेश CampusConnect सर्वर तक पहुँच गया, लेकिन कोई AI मॉडल सेट नहीं है "
            "(LLM_PROVIDER=mock), इसलिए यह एक नमूना जवाब है।"
        ),
        "hinglish": (
            "[Mock mode] Aapka message CampusConnect server tak pahunch gaya, lekin koi AI model set nahi "
            "hai (LLM_PROVIDER=mock), isliye yeh ek placeholder reply hai."
        ),
    },
}


def mock_reply(message: str, language: Language = "en") -> str:
    words = set(_TOKEN.findall(message.lower()))
    if words & _SUPPORT_WORDS:
        kind = "support"
    elif words & _PLACEMENT_WORDS:
        kind = "placement"
    elif words & _GREETINGS:
        kind = "greeting"
    else:
        kind = "other"
    return REPLIES[kind][language]
