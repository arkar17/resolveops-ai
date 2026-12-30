"""Scripted answers for tests and demonstrations. No AI model is involved.

It knows a few fixed questions and refuses all others, so that nobody mistakes it for a model.
Its answers still pass through the real search, the real checks and the real storage.
"""

import json
from typing import Any

from resolveops_api.generation import Generation, GenerationUnavailable, Prompt


def _claim(text: str, quote: str) -> dict[str, str]:
    return {"text": text, "quote": quote}


def _missing(kind: str, question_part: str) -> dict[str, str]:
    return {"kind": kind, "question_part": question_part}


THRESHOLD = _claim(
    "An order is eligible for a carrier-delay investigation when its payment is captured, it has "
    "been handed to a carrier, it has no delivered event, and at least 3 complete business days "
    "have passed since the promised delivery date.",
    "An order is eligible for a carrier-delay investigation when its payment is captured, it has "
    "been handed to a carrier, it has no delivered event, and at least 3 complete business days "
    "have passed since the promised delivery date.",
)
SCRIPT: dict[str, dict[str, Any]] = {
    "When can I open a delay investigation?": {
        "outcome": "answered",
        "claims": [
            THRESHOLD,
            _claim(
                "Only complete business days after the promised delivery date count.",
                "Count only complete business days after the promised delivery date.",
            ),
            _claim(
                "The promised date and the day of the investigation do not count.",
                "Do not count the promised date or the day of the investigation.",
            ),
        ],
        "missing": [],
    },
    "Is order NS-1001 ready for a delay investigation?": {
        "outcome": "partially_answered",
        "claims": [THRESHOLD],
        "missing": [_missing("business_record", "order NS-1001 ready for a delay investigation")],
    },
    "office parking permit": {
        "outcome": "insufficient_evidence",
        "claims": [],
        "missing": [_missing("policy", "office parking permit")],
    },
    # Needs the two sample policies in evaluations/answers/corpus.
    "How long do customers have to report a damaged lamp?": {
        "outcome": "conflicting_evidence",
        "claims": [
            _claim(
                "One policy gives customers 7 days after delivery.",
                "A customer must report a damaged lamp within 7 days after delivery.",
            ),
            _claim(
                "Another policy gives customers 14 days after delivery.",
                "A customer must report a damaged lamp within 14 days after delivery.",
            ),
        ],
        "missing": [],
    },
    "Demo: invented citation": {
        "outcome": "answered",
        "claims": [_claim("Every order may be refunded.", "Every order may be refunded.")],
        "missing": [],
    },
}
UNAVAILABLE = "Demo: model unavailable"
QUESTIONS = [*SCRIPT, UNAVAILABLE]


def _cite(prompt: Prompt, quote: str) -> dict[str, str]:
    found = (p.passage_id for p in prompt.passages if quote in p.text)
    return {"passage_id": next(found, "POL-INVENTED@1#1"), "quote": quote}


class DemoGenerator:
    provider = "demo"
    model = "scripted-answers/v1"

    def generate(self, prompt: Prompt) -> Generation:
        if prompt.question == UNAVAILABLE:
            raise GenerationUnavailable("timeout")
        script = SCRIPT.get(prompt.question)
        if script is None:
            raise GenerationUnavailable("not_a_demo_question")

        output = {
            "outcome": script["outcome"],
            "claims": [
                {"text": c["text"], "citations": [_cite(prompt, c["quote"])]}
                for c in script["claims"]
            ],
            "direct_answer": "not_applicable",
            "missing_information": script["missing"],
        }
        return Generation(output=json.dumps(output), model=self.model)


# From a fixed question of explanations.py to its yes or no, and the rule as the policy states it.
# Each sentence is its own quotation, so nothing here needs a model's judgement.
EXPLAINED: dict[str, tuple[str, list[str]]] = {
    "When is an order eligible for a carrier-delay investigation?": (
        "not_applicable",
        [THRESHOLD["quote"]],
    ),
    "When does the policy allow a record-conflict investigation?": (
        "not_applicable",
        [
            "Records conflict when a delivered event is followed by a later movement event, or "
            "when there is a delivered event but the order status is not delivered.",
            "This policy allows a record-conflict investigation for these two conflicts only, "
            "without waiting for the delay threshold.",
        ],
    ),
    "May a ticket be proposed when the order status is delivered but there is no delivered "
    "event?": (
        "no",
        [
            "When the order status is delivered but there is no delivered event, the result is "
            "undetermined. No ticket may then be proposed."
        ],
    ),
    "May a carrier-delay ticket be created for an order that is on hold?": (
        "no",
        [
            "An order on hold is not a delivery delay, and a carrier-delay ticket must not be "
            "created for it."
        ],
    ),
    "What confirms that a carrier has the parcel?": (
        "not_applicable",
        [
            "A carrier has the parcel only when a delivery event confirms it: a confirmed "
            "handover, a confirmed pickup, or acceptance by the carrier."
        ],
    ),
    "May an order have two open investigation tickets of the same type?": (
        "no",
        ["An order may have only one open investigation ticket of each type."],
    ),
}


class DemoExplainer:
    """Repeats sentences of the policy. It shows the page, and says nothing about a model."""

    provider = "demo"
    model = "scripted-explanations/v1"

    def generate(self, prompt: Prompt) -> Generation:
        if prompt.question not in EXPLAINED:
            raise GenerationUnavailable("not_a_demo_question")
        direct, sentences = EXPLAINED[prompt.question]
        output = {
            "outcome": "answered",
            "direct_answer": direct,
            "claims": [{"text": s, "citations": [_cite(prompt, s)]} for s in sentences],
            "missing_information": [],
        }
        return Generation(output=json.dumps(output), model=self.model)
