"""FAQ search by keyword overlap.

A question matches an FAQ when its words overlap the FAQ's question or keywords (weighted 2) or,
more weakly, its answer (weighted 1). At least one question/keyword hit is required, so a common
word in some answer cannot produce a random match. The LLM is told to search with English
keywords, which is how Hindi/Hinglish questions still find English FAQs.
"""

from typing import Any

from app.schemas.knowledge import FaqDataset
from app.services.data_source import JsonDataSource, KnowledgeUnavailableError
from app.services.text_match import token_set

FAQ_LABEL = "General guidance - not an official college rule"
VERIFIED_LABEL = "Verified from the stated official source"

_STOPWORDS = {
    "what", "how", "is", "are", "the", "a", "an", "do", "doe", "i", "my", "me", "for", "to", "of",
    "in", "on", "can", "should", "which", "need", "needed", "required", "about", "tell", "please",
    "usually", "placement", "college", "campus", "and", "or", "it", "if", "with", "s", "there",
    "any", "get", "know", "want", "be", "this", "that", "will", "would", "you",
}


class FaqService:
    def __init__(self, source: JsonDataSource[FaqDataset]) -> None:
        self.source = source

    def count(self) -> int | None:
        try:
            return len(self.source.get().faqs)
        except KnowledgeUnavailableError:
            return None

    def search(self, query: str, limit: int = 3) -> dict[str, Any]:
        dataset = self.source.get()
        terms = token_set(query) - _STOPWORDS
        scored = []
        for faq in dataset.faqs:
            head_hits = len(terms & token_set(" ".join([faq.question, *faq.keywords])))
            if not head_hits:
                continue
            score = 2 * head_hits + len(terms & token_set(faq.answer))
            scored.append((score, faq))
        scored.sort(key=lambda item: -item[0])

        result: dict[str, Any] = {
            "dataset_notice": dataset.dataset_notice,
            "matches": [
                {
                    "id": faq.id,
                    "question": faq.question,
                    "answer": faq.answer,
                    "source": faq.source,
                    "last_updated": faq.last_updated.isoformat(),
                    "verified": faq.verified,
                    "verification_label": VERIFIED_LABEL if faq.verified else FAQ_LABEL,
                }
                for _, faq in scored[:limit]
            ],
        }
        if not scored:
            result["note"] = "No FAQ matched. Say you don't have information on this; do not answer from memory."
        return result
