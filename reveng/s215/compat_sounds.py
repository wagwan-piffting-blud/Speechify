"""Sound compatibility tables shared by target_probe.py and tom_chain.py.

Speechify 2.1.5 and 3.0.5 swap reduced vowels (ix / ih / ax, e.g. 'lowest': 3.0.5 writes
'l ow ix s t', 2.1.5 plays 'ih') and alveolar flaps (dx / d / t, e.g. 'sturdy': 3.0.5 writes
's t er d iy', 2.1.5 plays 'dx'). Keeping one small table here ensures target training,
selector training, golden export, and C packing agree identically.
"""
import numpy as np

# Allowed sound trades inside contiguous runs, extents, lookahead, and gold labels (same half h)
COMPAT_PHONES = {
    "ix": ("ih", "ax"),
    "ih": ("ix", "ax"),
    "ax": ("ix", "ih"),
    "d": ("dx",),
    "t": ("dx",),
    "dx": ("d", "t"),
}

# Allowed freestanding shortlist additions (top K_ALT per listed class, same half h)
SHORT_ALT_PHONES = {
    "ix": ("ih", "ax"),
    "ax": ("ix",),
    "ih": ("ix",),
    "d": ("dx",),
    "dx": ("d", "t"),
}

K_ALT_DEFAULT = 80
K_PROP_DEFAULT = 0


def build_compat(labels, cls):
    """Return (compat, short_alt) for unit class array `cls` and phone `labels`.
    compat:    uint8 (n_classes, n_classes), compat[target_cls, unit_cls] in {0, 1}
    short_alt: int32 (n_classes, 4), -1 padded alternative classes for shortlist()
    """
    n_classes = int(cls.max()) + 1
    id_of = {nm: i for i, nm in enumerate(labels) if nm}
    has_units = set(int(c) for c in np.unique(cls[cls >= 0]))
    compat = np.zeros((n_classes, n_classes), np.uint8)
    short_alt = np.full((n_classes, 4), -1, np.int32)
    for c in range(n_classes):
        compat[c, c] = 1
        p_idx, h = c // 2, c & 1
        p_nm = labels[p_idx] if 0 <= p_idx < len(labels) else ""
        for alt_nm in COMPAT_PHONES.get(p_nm, ()):
            if alt_nm in id_of:
                ca = id_of[alt_nm] * 2 + h
                if 0 <= ca < n_classes:
                    compat[c, ca] = 1
        w = 0
        for alt_nm in SHORT_ALT_PHONES.get(p_nm, ()):
            if alt_nm in id_of and w < 4:
                ca = id_of[alt_nm] * 2 + h
                if 0 <= ca < n_classes and ca in has_units:
                    short_alt[c, w] = ca
                    w += 1
    return compat, short_alt
