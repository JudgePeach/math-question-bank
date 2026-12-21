"""Rebuild the checked-in KaTeX faces from TeX Live's STIX Two Math 2.12.

Developer-only: python -m scripts.build_math_fonts with fonttools 4.63.0 and
brotli 1.2.1. Review the upstream OFL, FONTLOG and asset inventories on updates.
"""
import hashlib
from pathlib import Path
import subprocess
import unicodedata

from fontTools import subset
from fontTools.ttLib import TTFont


SOURCE_SHA256 = "95bc2729e41faf93b0bcae9e96c4dc4da45855067fd0581e621e30734fe8d90b"
OUT = Path(__file__).resolve().parents[1] / "static/lib/fonts/stix"


def math_cmap(source, style):
    # KaTeX keeps e.g. ASCII A in the DOM and asks CSS for italic. STIX stores
    # the actual mathematical italic A at U+1D434. Keep the original outlines.
    if style == "Regular":
        return {cp: name for cp, name in source.items() if cp < 0xE000}
    ranges = {
        "Italic": [(0x1D434, 0x1D467), (0x1D6A4, 0x1D6A5), (0x1D6E2, 0x1D71B), (0x210E, 0x210E)],
        "Bold": [(0x1D400, 0x1D433), (0x1D6A8, 0x1D6E1)],
        "Bold Italic": [(0x1D468, 0x1D49B), (0x1D71C, 0x1D755)],
    }
    spans = ranges[style]
    if "Bold" in style:
        spans.append((0x1D7CE, 0x1D7D7))
    result = {}
    for start, end in spans:
        for cp in range(start, end + 1):
            if cp == 0x1D455:  # Italic h is the legacy Planck constant ℎ.
                continue
            # Single decomposition preserves variant phi, epsilon and theta.
            base = int(unicodedata.decomposition(chr(cp)).split()[1], 16)
            result[base] = source[cp]
    return result


def build(source, style):
    font = TTFont(source, recalcTimestamp=False)
    mapping = math_cmap(font.getBestCmap(), style)
    for table in font["cmap"].tables:
        if table.isUnicode():
            table.cmap = mapping.copy()
    # KaTeX owns shaping/layout for accents, stretchy delimiters and scripts.
    options = subset.Options()
    options.drop_tables.extend(["MATH", "GSUB", "GPOS", "GDEF"])
    options.name_IDs = ["*"]
    subsetter = subset.Subsetter(options)
    subsetter.populate(unicodes=mapping)
    subsetter.subset(font)

    family = "MathBank STIX Two Math"
    name = family + " " + style
    ps = "MathBankSTIXTwoMath-" + style.replace(" ", "")
    for key, value in {1: family, 2: style, 3: ps + "-2.12", 4: name, 6: ps, 16: family, 17: style}.items():
        font["name"].removeNames(nameID=key)
        font["name"].setName(value, key, 3, 1, 0x409)
    cff = font["CFF "].cff
    cff.fontNames[0] = ps
    cff.topDictIndex[0].FamilyName = family
    cff.topDictIndex[0].FullName = name
    bold, italic = "Bold" in style, "Italic" in style
    # OS/2 flags: italic, bold, regular. Preserve unrelated selection bits.
    os2 = font["OS/2"]
    os2.usWeightClass = 700 if bold else 400
    flags = (0x20 if bold else 0) | (0x01 if italic else 0)
    os2.fsSelection = (os2.fsSelection & ~0x61) | (flags or 0x40)
    font["head"].macStyle = (1 if bold else 0) | (2 if italic else 0)
    font.flavor = "woff2"
    font.save(OUT / (style.lower().replace(" ", "-") + ".woff2"))


if __name__ == "__main__":
    source = Path(subprocess.check_output(["kpsewhich", "STIXTwoMath-Regular.otf"], text=True).strip())
    if hashlib.sha256(source.read_bytes()).hexdigest() != SOURCE_SHA256:
        raise SystemExit("Review new STIX Two Math input before rebuilding.")
    OUT.mkdir(parents=True, exist_ok=True)
    for style in ("Regular", "Italic", "Bold", "Bold Italic"):
        build(source, style)
