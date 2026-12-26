"""Give one synthetic sample a stored research dossier and virtual interview, for the e2e tests.

Neither can be produced in the e2e environment -- both call a model and a search engine -- so the
Investigate tab would only ever show its empty state. These are hand-written records about a
fictional person from `samples/`, stored through the same store methods a real run uses.
"""

from __future__ import annotations

import sys

from cvscan.interview import Exchange, Interview
from cvscan.interview.models import Coverage, Hiring, Mark
from cvscan.research import Dossier, Finding, Verdict
from cvscan.store import Store

store = Store(sys.argv[1])
who = next(one for one in store.iter_candidates() if one.display_name.startswith(sys.argv[2]))
store.remember_research(
    who.id,
    Dossier(
        candidate_id=who.id,
        researched_as=who.display_name,
        identity=Verdict.corroborated,
        confidence=0.86,
        summary=f"{who.display_name} maintains an open-source retrieval library and has spoken about "
        "search evaluation at two workshops. The employer and university on the CV agree with both.",
        adds=["Maintains an open-source retrieval library (about 1,200 stars)."],
        contradicts=["A conference page lists the PhD finishing in 2019, the CV says 2018."],
        findings=[
            Finding(
                kind="github",
                url="https://example.org/retrieval-lib",
                title="retrieval-lib on a code host",
                says="Lead maintainer since 2021; most commits are theirs.",
                verdict=Verdict.stated,
                signals=["linked from the CV"],
            ),
            Finding(
                kind="paper",
                url="https://example.org/workshop-2024",
                title="Workshop on search evaluation, 2024",
                says="Gave a talk on offline metrics for ranking.",
                verdict=Verdict.corroborated,
                signals=["employer on both", "same university"],
            ),
            Finding(
                kind="scholar",
                url="https://example.org/namesake",
                title="A namesake's profile",
                says="A chemist with the same name.",
                verdict=Verdict.unconfirmed,
                against=["a different discipline"],
            ),
        ],
        rejected=3,
    ),
)
store.remember_interview(
    who.id,
    Interview(
        candidate_id=who.id,
        interviewed_as=who.display_name,
        verdict=Hiring.hire,
        because="The record shows sustained ownership of production retrieval work, and the "
        "evaluation talk answers the hardest question directly.",
        covered="4 of 5 questions answered from the record; one it says nothing about.",
        role_label="Senior Software Engineer",
        strongest=1,
        weakest=3,
        exchanges=[
            Exchange(
                number=1,
                ask="Walk through a ranking change you shipped and how you knew it helped.",
                probes="judgement about evaluation",
                answer="I replaced a hand-tuned scorer with a learned one and gated it on an offline "
                "metric agreed with the product team first.",
                sources=["CV: experience", "workshop talk 2024"],
                covered=Coverage.from_the_record,
                mark=Mark.strong,
            ),
            Exchange(
                number=2,
                ask="How do you keep an open-source library healthy with few maintainers?",
                answer="By keeping the public surface small and releasing on a schedule.",
                sources=["code host"],
                covered=Coverage.partly,
                mark=Mark.adequate,
            ),
            Exchange(
                number=3,
                ask="Describe leading a team through an incident.",
                covered=Coverage.not_in_the_record,
                mark=Mark.unevidenced,
                withdrawn=True,
                withdrawn_text="I led the on-call rotation for two years.",
                note="Nothing in the record mentions on-call or incident work.",
            ),
        ],
    ),
)
# A conversation with an answer in the Markdown the chat agent writes: a table, lists, code.
everyone = [one.id for one in store.iter_candidates()]
chat = store.start_chat(everyone, "Who leads, by years?", owner_id=None)
store.add_chat_message(chat.id, "user", "Who leads, by years?")
store.add_chat_message(
    chat.id,
    "assistant",
    "## By years\n\n| Candidate | Net years |\n|---|---:|\n| Marcus Bell | 14.3 |\n| Daniel Okafor | 13.3 |\n\n"
    "1. **Marcus Bell** leads on years\n   - mostly *infrastructure*\n2. Daniel Okafor is next\n\n"
    'Counted with `pandas`:\n\n```python\ndf.sort_values("years")\n```\n\n'
    "See [the scoring notes](https://example.org/scoring).",
)
print(who.id)
