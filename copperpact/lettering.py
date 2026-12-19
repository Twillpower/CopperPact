"""Deterministic spacing estimates for default-size schematic text."""
from unicodedata import category


# Tenths of a drawing unit. Rounded character classes approximate advances
# in native default-size exports. No host font files or device names are used.
_WIDTHS = {ch:width for width,chars in (
    (22, " .,:;!|iIl'\x60"),
    (28, "-/\\()[]{}frt"),
    (36, "Jsvxyz"),
    (40, "0123456789abcdeghknopqu_Lµμ"),
    (44, "FTZ"),
    (47, "ABEKPSVXY"),
    (51, "CDHNRU"),
    (55, "GOQΩ"),
    (61, "Mmw"),
    (70, "W@%"),
) for ch in chars}


def advance(value):
    """Estimate one text run before rounding to a placement or routing grid."""
    total = 0
    for ch in value:
        if ch in _WIDTHS:
            total += _WIDTHS[ch]
        elif category(ch) not in ("Mn", "Me"):
            total += 50 if ch.isascii() else 90
    return total / 10
