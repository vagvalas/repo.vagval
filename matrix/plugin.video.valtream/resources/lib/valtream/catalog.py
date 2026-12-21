# -*- coding: utf-8 -*-
"""Category filter, adult detection and search. Pure Python."""
import re
import unicodedata

_ADULT = re.compile(
    r"(?:\b(?:adults?|xxx|porn\w*|sex\w*|erotic\w*|ερωτικ\w*|ενηλικ\w*)\b"
    r"|(?:^|[^\w])\+?18\+|(?:^|[^\w])\+18\b)",
    re.UNICODE)


def fold(text):
    """Lower-case and strip accents, so 'Ελληνικά' matches 'ελληνικα'."""
    text = unicodedata.normalize("NFD", text or "").casefold()
    return "".join(ch for ch in text if not unicodedata.combining(ch))


def parse_filter(text):
    """'GR, Greek' -> ['gr', 'greek']."""
    return [fold(w).strip() for w in (text or "").split(",") if w.strip()]


def is_adult(name):
    return bool(_ADULT.search(fold(name)))


def _matches(folded_name, word):
    return re.search(r"(?:^|[^\w])" + re.escape(word), folded_name, re.UNICODE) is not None


def keep_category(name, words, hide_adult):
    """Keep a category if it starts a word with any filter word (or there is no filter)."""
    if hide_adult and is_adult(name):
        return False
    if not words:
        return True
    folded = fold(name)
    return any(_matches(folded, w) for w in words)


def visible_categories(categories, words, hide_adult):
    return [c for c in categories if keep_category(c.get("name", ""), words, hide_adult)]


def visible_items(items, visible_cats):
    """Items whose category survived the filter (used for search and the guide)."""
    ids = set(c["id"] for c in visible_cats)
    return [i for i in items if i.get("category_id") in ids]


def search(items, query, limit=500):
    q = fold(query).strip()
    if not q:
        return []
    out = []
    for item in items:
        if q in fold(item.get("name", "")):
            out.append(item)
            if len(out) >= limit:
                break
    return out
