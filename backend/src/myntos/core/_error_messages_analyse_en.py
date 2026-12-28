"""English texts for what the search, topic and document routes of Analyse refuse.

The routes come with the optional KI plugin; its texts live here with every
other one, so there is a single place that says what is translated.
"""

from __future__ import annotations

import re

ANALYSE_EXACT_EN: dict[str, str] = {
    "temaet må ha et navn": "The topic needs a name.",
    "temaet må ha minst ett ord å lete etter": "The topic needs at least one word to look for.",
    "finner ikke temaet i dette selskapet": "No such topic in this company.",
}

ANALYSE_PATTERNS_EN: tuple[tuple[re.Pattern[str], str], ...] = (
    (
        re.compile(r"^det finnes allerede et tema som heter «(.+)»$"),
        r"There is already a topic called “\1”.",
    ),
    (
        re.compile(r"^selskapet kan ha høyst (\d+) temaer$"),
        r"A company can have at most \1 topics.",
    ),
    (
        re.compile(r"^finner ikke motpart (.+) i regnskapet$"),
        r"No customer or supplier \1 in these books.",
    ),
    (
        re.compile(r"^finner ikke prosjekt (.+) i regnskapet$"),
        r"No project \1 in these books.",
    ),
    (
        re.compile(r"^finner ikke dimensjon (.+) i regnskapet$"),
        r"No dimension value \1 in these books.",
    ),
    (
        re.compile(r"^finner ikke konto (.+) i regnskapet$"),
        r"No account \1 in these books.",
    ),
    (
        re.compile(r"^finner ikke kategori (.+) i regnskapet$"),
        r"No category \1 in these books.",
    ),
)

ANALYSE_BY_CODE_EN: dict[str, str] = {
    "topic_not_found": "Topic not found.",
    "duplicate_topic": "There is already a topic by that name.",
    "invalid_topic": "The topic needs a name and at least one word.",
    "document_reading_not_found": "The reading of this document was not found.",
    "invalid_search": "A filter names something that is not in these books.",
}
