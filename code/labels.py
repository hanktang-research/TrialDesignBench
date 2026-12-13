"""Method vocabulary, method-name normalisation, and the method -> class map (paper Appendix A)."""
import re, unicodedata

METHODS = ['BOIN', 'iBOIN', 'gBOIN', 'MT-BOIN', 'BOIN12', 'TITE-BOIN', 'TITE-BOIN12', 'BOIN Comb', 'BOIN-ET', 'U-BOIN',
 'Keyboard', 'iKeyboard', 'TITE-Keyboard', 'Keyboard Comb', 'TPI', 'mTPI', 'mTPI-2', 'TEQR', 'CRM', 'iCRM', 'TITE-CRM',
 'MC-CRM', 'BMA-CRM', '3+3', 'Rolling-6', 'Storer two-stage', 'accelerated titration', 'EWOC', 'BLRM', 'EffTox',
 'STEIN', 'Waterfall', 'OUT_OF_SCOPE', 'OTHER']

# Classes 1-10 are the leaves of the decision tree. Class 11 methods (TPI, mTPI, mTPI-2, TEQR, Rolling-6,
# Storer two-stage, accelerated titration) are off-tree and are not in this map.
CLASS_OF = {'BOIN': 1,
 'Keyboard': 1,
 '3+3': 1,
 'CRM': 1,
 'BMA-CRM': 1,
 'EWOC': 1,
 'BLRM': 1,
 'TITE-BOIN': 2,
 'TITE-Keyboard': 2,
 'TITE-CRM': 2,
 'MT-BOIN': 3,
 'gBOIN': 3,
 'MC-CRM': 3,
 'iBOIN': 4,
 'iKeyboard': 4,
 'iCRM': 4,
 'BOIN Comb': 5,
 'Keyboard Comb': 5,
 'Waterfall': 6,
 'TITE-BOIN12': 7,
 'BOIN-ET': 8,
 'STEIN': 8,
 'BOIN12': 9,
 'EffTox': 9,
 'U-BOIN': 10}


def _clean(s):
    s = unicodedata.normalize('NFKC', s)
    s = s.replace('\u200b', '').replace('\u200c', '').replace('\u200d', '')
    s = re.sub('[\u2010\u2011\u2012\u2013\u2014\u2212]', '-', s)
    return re.sub(r'\s+', ' ', s).strip()


_LOOKUP = {_clean(m).lower(): m for m in METHODS}


def normalize_label(raw):
    """Map a model's method string to its canonical name; unknown strings are returned cleaned."""
    if not raw:
        return raw
    s = _clean(raw)
    key = s.lower()
    if key in _LOOKUP:
        return _LOOKUP[key]
    if key.replace('-', ' ') in _LOOKUP:
        return _LOOKUP[key.replace('-', ' ')]
    for k, m in _LOOKUP.items():
        if key.startswith(k + ' ') or key.startswith(k + '('):
            return m
    return s
