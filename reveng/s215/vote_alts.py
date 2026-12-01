"""Neighbouring sounds for the archive decodes. The decoder only weighs units of the sound the 3.0.5 front end writes
at a place; where 2.1.5 spoke another sound (its "lowest" has "ih" where 3.0.5 writes "ix": the user's ear, pin
row of 2026-10-01) the true unit is not even a candidate. widen() adds, per sound, the sounds it trades places with:
reduced / unreduced vowels and the low-back pair. Flaps (t / d / dx) are already traded by wb_tile.FLAP.
Only same-length trades; a word with another NUMBER of sounds ("for" = f er / f ao r) is a pronunciation variant
(VARIANTS, vote_deep.py --variants)."""

ALT = {
    "ix": ["ih", "ax"], "ih": ["ix"], "ax": ["ix", "ah"], "ah": ["ax"],
    "iy": ["ix", "ih"], "uw": ["ax", "ix", "uh"], "uh": ["ax"], "ow": ["ax"], "eh": ["ix", "ih"],
    "ao": ["aa"], "aa": ["ao"], "en": ["n"], "el": ["l"],
}

# function words 2.1.5 may have spoken full or reduced, with another number of sounds than the 3.0.5 front end writes
VARIANTS = {
    "for": ["f er", "f ao r"], "or": ["er", "ao r"], "your": ["y er", "y uh r", "y ao r"], "are": ["er", "aa r"],
    "and": ["ae n d", "ix n d", "ax n d", "ix n", "en"], "to": ["t uw", "t ax", "t ix"], "the": ["dh ax", "dh iy", "dh ix"],
    "of": ["ah v", "ax v"], "a": ["ax", "ey"], "an": ["ae n", "ax n", "ix n"], "at": ["ae t", "ix t", "ax t"],
    "from": ["f r ah m", "f r ax m"], "in": ["ih n", "ix n"], "is": ["ih z", "ix z"], "was": ["w ah z", "w ax z"],
    "will": ["w ih l", "w el", "w ax l"], "can": ["k ae n", "k ax n", "k ix n"], "have": ["hh ae v", "hh ax v"],
    "that": ["dh ae t", "dh ax t"], "with": ["w ih th", "w ix th", "w ih dh"], "as": ["ae z", "ax z", "ix z"],
}


def widen(ph, labels, labs):
    """labels: wb_dense.word_positions label sets (two per sound of ph); -> the same with the traded sounds added"""
    out = []
    for q, ls in enumerate(labels):
        extra = [x for x in ALT.get(ph[q // 2], []) if x in labs and x not in ls]
        out.append(list(ls) + extra)
    return out
