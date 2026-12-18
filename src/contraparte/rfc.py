"""RFC (Registro Federal de Contribuyentes) helpers.

An RFC has 12 characters for legal entities (persona moral) and 13 for
individuals (persona fisica): a name block of 3 or 4 letters, a date YYMMDD,
and a three character homoclave whose last character is a check digit.
"""

from __future__ import annotations

import re
from datetime import date

RFC_RE = re.compile(r"^([A-ZÑ&]{3,4})(\d{2})(\d{2})(\d{2})([A-Z\d]{2})([A\d])$")

GENERIC_RFCS = {"XAXX010101000", "XEXX010101000"}

_CHECK_ALPHABET = "0123456789ABCDEFGHIJKLMN&OPQRSTUVWXYZ Ñ"
_CHECK_VALUES = {ch: i for i, ch in enumerate(_CHECK_ALPHABET)}


def check_digit(rfc_without_digit: str) -> str:
    """Compute the SAT check digit for the first 11 or 12 characters of an RFC."""
    base = rfc_without_digit.upper()
    if len(base) == 11:
        base = " " + base
    if len(base) != 12:
        raise ValueError("expected 11 or 12 characters before the check digit")
    total = sum(_CHECK_VALUES.get(ch, 0) * (13 - i) for i, ch in enumerate(base))
    remainder = 11 - (total % 11)
    if remainder == 11:
        return "0"
    if remainder == 10:
        return "A"
    return str(remainder)


def has_valid_format(rfc: str) -> bool:
    m = RFC_RE.match(rfc or "")
    if not m:
        return False
    yy, mm, dd = int(m.group(2)), int(m.group(3)), int(m.group(4))
    for century in (2000, 1900):
        try:
            date(century + yy, mm, dd)
            return True
        except ValueError:
            continue
    return False


def has_valid_check_digit(rfc: str) -> bool:
    if rfc in GENERIC_RFCS:
        return True
    if not has_valid_format(rfc):
        return False
    return check_digit(rfc[:-1]) == rfc[-1]


def is_valid(rfc: str) -> bool:
    return has_valid_format(rfc) and has_valid_check_digit(rfc)


_TO_DIGIT = {"O": "0", "Q": "0", "D": "0", "I": "1", "L": "1", "Z": "2", "S": "5", "B": "8", "G": "6", "T": "7"}
_TO_LETTER = {v: k for k, v in {"O": "0", "I": "1", "Z": "2", "S": "5", "B": "8", "G": "6", "T": "7"}.items()}


def repair(candidate: str) -> str:
    """Fix common OCR confusions using the positional structure of the RFC.

    Letters are expected in the name block and digits in the date block, so a
    zero read where a letter must be (or an O read inside the date) can be
    corrected without guessing. The repaired value is returned only if it
    passes the format check; otherwise the input is returned unchanged.
    """
    raw = re.sub(r"[^A-Z0-9Ñ&]", "", (candidate or "").upper())
    if has_valid_format(raw):
        return fix_with_check_digit(raw)
    for name_len in (3, 4):
        if len(raw) != name_len + 9:
            continue
        chars = list(raw)
        for i in range(name_len):
            chars[i] = _TO_LETTER.get(chars[i], chars[i])
        for i in range(name_len, name_len + 6):
            chars[i] = _TO_DIGIT.get(chars[i], chars[i])
        fixed = "".join(chars)
        if has_valid_format(fixed):
            return fix_with_check_digit(fixed)
    return raw


_CONFUSABLE_GROUPS = ["O0QD", "I1TL", "S5", "B8", "G6", "Z2", "A4"]
_CONFUSABLE = {ch: [c for c in g if c != ch] for g in _CONFUSABLE_GROUPS for ch in g}


def fix_with_check_digit(rfc: str) -> str:
    """If the check digit does not match, try single character OCR confusions
    and keep the correction only when exactly one candidate validates."""
    if not has_valid_format(rfc) or has_valid_check_digit(rfc):
        return rfc
    name_len = len(rfc) - 9
    fixes = set()
    for i, ch in enumerate(rfc):
        for alt in _CONFUSABLE.get(ch, []):
            if i < name_len and not alt.isalpha():
                continue
            if name_len <= i < name_len + 6 and not alt.isdigit():
                continue
            cand = rfc[:i] + alt + rfc[i + 1:]
            if is_valid(cand):
                fixes.add(cand)
    return fixes.pop() if len(fixes) == 1 else rfc
