"""Pure age helpers for the ASL (age/sex/location) verification flow."""
from __future__ import annotations

import datetime


def age_matches_history(record: tuple | None, claimed_age: str) -> bool:
    """Check the claimed age against a ``(age_at_join, join_date)`` history row.

    A member's age grows with the calendar, so the expected current age is the
    stored age plus the number of years since the stored join date.
    """
    if not record:
        return True
    try:
        stored_age = int(record[0])
        joined = datetime.datetime.strptime(str(record[1]), "%Y-%m-%d")
        today = datetime.date.today()
        expected = (today.year - joined.year) + stored_age
        return expected == int(claimed_age)
    except (TypeError, ValueError, IndexError):
        return False


def current_age(record: tuple) -> int | None:
    """Return the recorded age grown to today's year, or ``None`` if malformed."""
    try:
        stored_age = int(record[0])
        joined = datetime.datetime.strptime(str(record[1]), "%Y-%m-%d")
    except (TypeError, ValueError, IndexError):
        return None
    return (datetime.date.today().year - joined.year) + stored_age


def describe_age(usia: int) -> list[str]:
    """Return the clue sentences ``/lupaUmur`` can answer with."""
    umur = list(str(usia))
    if len(umur) == 1:
        umur = list("0" + str(usia))
    if 17 <= usia <= 25:
        kategori = "remaja aktif"
    elif 26 <= usia <= 35:
        kategori = "dewasa awal"
    elif 36 <= usia <= 45:
        kategori = "dewasa akhir"
    elif 46 <= usia <= 55:
        kategori = "lansia awal"
    else:
        kategori = "apa ya?"
    if 17 <= usia <= 25:
        generasi = "Gen Z"
    elif 26 <= usia <= 40:
        generasi = "kaum milenial"
    elif 41 <= usia <= 55:
        generasi = "Gen X"
    elif 56 <= usia <= 76:
        generasi = "Baby Boomers"
    else:
        generasi = "apa ya?"
    return [
        "cluenya adalah : angka pertama %s, angka terakhir %s" % (umur[0], umur[1]),
        "anda pernah ngaku kalo umurnya %s tahun" % usia,
        "umur %s termasuk kategori %s" % (usia, kategori),
        "umur %s masuk generasi %s" % (usia, generasi),
        "umur anda %s tahun, meskipun diragukan kebenarannya" % usia,
    ]
