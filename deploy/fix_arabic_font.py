"""Add Arabic presentation-form code points to a font that only shapes through OpenType.

reportlab draws text already shaped by arabic_reshaper, i.e. with presentation-form
characters (U+FB50–U+FDFF, U+FE70–U+FEFF). Tajawal maps only some of them, so the
missing ones are taken from the font's own GSUB init/medi/fina/rlig rules.

    python deploy/fix_arabic_font.py core/static/core/fonts/Tajawal-Regular.ttf ...
"""
import sys
import unicodedata

from fontTools.ttLib import TTFont

FORMS = {"<initial>": "init", "<medial>": "medi", "<final>": "fina", "<isolated>": None}


def single_maps(font, tag):
    gsub = font["GSUB"].table
    idx = {i for fr in gsub.FeatureList.FeatureRecord if fr.FeatureTag == tag for i in fr.Feature.LookupListIndex}
    out = {}
    for i in idx:
        lk = gsub.LookupList.Lookup[i]
        for st in lk.SubTable:
            st = getattr(st, "ExtSubTable", st)
            if hasattr(st, "mapping"):
                out.update(st.mapping)
    return out


def ligatures(font, tag):
    gsub = font["GSUB"].table
    idx = {i for fr in gsub.FeatureList.FeatureRecord if fr.FeatureTag == tag for i in fr.Feature.LookupListIndex}
    out = {}
    for i in idx:
        for st in gsub.LookupList.Lookup[i].SubTable:
            st = getattr(st, "ExtSubTable", st)
            for first, ligs in getattr(st, "ligatures", {}).items():
                for lig in ligs:
                    out[tuple([first] + list(lig.Component))] = lig.LigGlyph
    return out


def fix(path):
    font = TTFont(path)
    cmap = font.getBestCmap()
    maps = {t: single_maps(font, t) for t in ("init", "medi", "fina")}
    ligs = {**ligatures(font, "rlig"), **ligatures(font, "liga")}
    added = {}
    for cp in list(range(0xFB50, 0xFE00)) + list(range(0xFE70, 0xFF00)):
        if cp in cmap:
            continue
        try:
            dec = unicodedata.decomposition(chr(cp)).split()
        except ValueError:
            continue
        if not dec or dec[0] not in FORMS:
            continue
        form, bases = FORMS[dec[0]], [int(x, 16) for x in dec[1:]]
        if any(b not in cmap for b in bases):
            continue
        if len(bases) == 1:
            g = cmap[bases[0]]
            glyph = maps[form].get(g) if form else g
        else:  # lam-alef style ligature: try the shaped forms of the components
            glyph = None
            first_forms = [cmap[bases[0]]] + [maps[t].get(cmap[bases[0]]) for t in ("init", "medi")]
            last_forms = [cmap[bases[-1]]] + [maps["fina"].get(cmap[bases[-1]])]
            for a in filter(None, first_forms):
                for b in filter(None, last_forms):
                    if (a, b) in ligs:
                        glyph = ligs[(a, b)]
                        break
                if glyph:
                    break
        if glyph:
            added[cp] = glyph
    for table in font["cmap"].tables:
        if table.isUnicode() and table.format in (4, 12):
            table.cmap.update(added)
    font.save(path)
    return len(added)


if __name__ == "__main__":
    for p in sys.argv[1:]:
        print(p, "+", fix(p), "presentation forms")
