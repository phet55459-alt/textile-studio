"""Deterministic textile colour naming, multi-space conversion, and studio ink matching."""

import math
import re
import warnings
from dataclasses import dataclass
from functools import lru_cache

import numpy as np
import webcolors  # type: ignore[import-untyped]
from coloraide import Color
from numpy.typing import NDArray
from scipy.spatial import KDTree  # type: ignore[import-untyped]

with warnings.catch_warnings():
    warnings.simplefilter("ignore")
    import colour

# Curated textile, garment, and botanical colour names layered ahead of CSS3 standards so
# apparel prints, solids, and photography get practical print-studio colour names.
_TEXTILE_LEXICON: tuple[tuple[str, tuple[int, int, int]], ...] = (
    ("Jet Black", (16, 16, 18)),
    ("Obsidian", (28, 27, 29)),
    ("Dark Charcoal", (63, 64, 67)),
    ("Charcoal Slate", (44, 46, 52)),
    ("Graphite Grey", (72, 74, 78)),
    ("Shadow Stone", (74, 70, 58)),
    ("Medium Pewter", (169, 169, 171)),
    ("Silver Pewter", (184, 178, 174)),
    ("Ash Grey", (128, 130, 134)),
    ("Warm Pebble", (148, 144, 132)),
    ("Silver Mist", (196, 198, 194)),
    ("Cream Off-White", (234, 225, 217)),
    ("Warm Ivory", (244, 241, 232)),
    ("Pure White", (252, 252, 252)),
    ("Midnight Navy", (22, 27, 48)),
    ("Midnight Denim", (27, 39, 64)),
    ("Deep Indigo", (24, 54, 111)),
    ("Slate Indigo", (110, 115, 138)),
    ("Royal Azure", (55, 86, 147)),
    ("Cobalt Blue", (36, 86, 168)),
    ("Steel Denim", (72, 104, 142)),
    ("Sky Tint", (176, 206, 232)),
    ("Deep Forest", (24, 56, 36)),
    ("Forest Moss", (52, 62, 32)),
    ("Olive Bark", (82, 86, 48)),
    ("Sage Olive", (108, 109, 62)),
    ("Meadow Olive", (155, 162, 73)),
    ("Emerald Leaf", (46, 139, 87)),
    ("Deep Teal", (28, 118, 112)),
    ("Warm Sand", (206, 188, 152)),
    ("Antique Gold", (184, 154, 88)),
    ("Mustard Ochre", (188, 142, 48)),
    ("Espresso Bark", (54, 38, 28)),
    ("Bronze Skin", (156, 111, 81)),
    ("Chestnut Earth", (108, 68, 46)),
    ("Terracotta", (184, 92, 64)),
    ("Coral Peach", (228, 152, 128)),
    ("Soft Blush", (236, 194, 184)),
    ("Dusty Rose", (188, 124, 132)),
    ("Deep Burgundy", (96, 41, 53)),
    ("Wine Maroon", (120, 30, 52)),
    ("Crimson Red", (186, 36, 52)),
)

# Representative calibrated textile / Coated ink reference approximations (for Delta-E advisory).
_TEXTILE_INK_REFERENCES: tuple[tuple[str, str, tuple[int, int, int]], ...] = (
    ("PMS Black C", "Studio Ink Black", (26, 26, 28)),
    ("PMS 419 C", "Charcoal Black", (36, 38, 41)),
    ("PMS 432 C", "Graphite Dark", (63, 66, 70)),
    ("PMS Cool Gray 10 C", "Deep Cool Grey", (99, 102, 106)),
    ("PMS Cool Gray 7 C", "Mid Cool Grey", (151, 153, 155)),
    ("PMS Cool Gray 3 C", "Soft Mist Grey", (200, 201, 199)),
    ("TCX 11-0602", "Snow White", (245, 245, 243)),
    ("TCX 11-0105", "Whisper Ivory", (238, 232, 222)),
    ("TCX 13-1008", "Oatmeal Cream", (226, 212, 194)),
    ("TCX 15-1216", "Warm Sand", (196, 174, 148)),
    ("PMS 296 C", "Abyss Navy", (18, 28, 48)),
    ("PMS 289 C", "Midnight Indigo", (22, 40, 74)),
    ("TCX 19-3921", "Deep Indigo Navy", (24, 54, 111)),
    ("PMS 7686 C", "Royal Maritime Blue", (44, 86, 151)),
    ("PMS 286 C", "Rich Royal Blue", (0, 56, 168)),
    ("PMS 2144 C", "Bright Cobalt", (38, 102, 184)),
    ("PMS 534 C", "Muted Slate Navy", (62, 86, 122)),
    ("PMS 5415 C", "Slate Denim", (102, 122, 146)),
    ("PMS 290 C", "Pale Ice Blue", (178, 210, 232)),
    ("PMS 3155 C", "Deep Teal Blue", (0, 106, 122)),
    ("PMS 3272 C", "Tropical Teal", (0, 158, 144)),
    ("PMS 342 C", "Forest Pine", (14, 102, 68)),
    ("PMS 5535 C", "Deep Moss Green", (38, 66, 48)),
    ("PMS 5757 C", "Field Olive", (102, 108, 48)),
    ("PMS 5773 C", "Sage Olive", (134, 140, 88)),
    ("PMS 382 C", "Lime Meadow", (166, 186, 48)),
    ("PMS 347 C", "Emerald Ink", (38, 138, 86)),
    ("PMS 186 C", "Process Scarlet", (200, 16, 46)),
    ("PMS 187 C", "Garnet Crimson", (166, 25, 46)),
    ("PMS 7621 C", "Deep Burgundy", (104, 38, 52)),
    ("PMS 209 C", "Mulberry Wine", (118, 34, 62)),
    ("PMS 165 C", "Vibrant Tangerine", (242, 92, 34)),
    ("PMS 7522 C", "Terracotta Clay", (176, 94, 66)),
    ("TCX 16-1522", "Coral Peach", (226, 148, 124)),
    ("PMS 7520 C", "Soft Blush Peach", (234, 188, 174)),
    ("PMS 7606 C", "Dusty Mauve Rose", (184, 120, 128)),
    ("PMS 7557 C", "Antique Gold", (184, 154, 88)),
    ("PMS 124 C", "Mustard Ochre", (212, 162, 24)),
    ("PMS 109 C", "Canary Yellow", (248, 214, 22)),
    ("PMS 7587 C", "Sienna Bronze", (142, 96, 70)),
    ("PMS 4695 C", "Espresso Brown", (68, 44, 34)),
    ("PMS 4645 C", "Warm Tan", (178, 134, 104)),
    ("PMS 2685 C", "Royal Violet", (78, 32, 136)),
    ("PMS 258 C", "Orchid Plum", (146, 76, 152)),
    ("PMS 219 C", "Bright Magenta", (218, 34, 124)),
)

_COMPOUND_WORD_RE = re.compile(
    r"(dark|light|medium|deep|pale|dim|alice|antique|slate|sea|sky|steel|royal|midnight|"
    r"forest|olive|lawn|spring|mint|honey|lemon|peach|rosy|misty|cornflower|cadet|powder|"
    r"indian|orange|saddle|sandy|rebecca|blue|green|red|yellow|pink|brown|grey|gray|"
    r"white|black|violet|purple|cyan|magenta|teal|coral|gold|khaki|beige|ivory|linen)"
)


def _title_case_css_name(raw_name: str) -> str:
    lower = raw_name.strip().lower()
    if not lower:
        return "Custom"
    tokens = _COMPOUND_WORD_RE.findall(lower)
    joined = "".join(tokens)
    if joined == lower and len(tokens) > 1:
        words = ["Grey" if tok == "gray" else tok.capitalize() for tok in tokens]
        return " ".join(words)
    if lower == "gray":
        return "Grey"
    return lower.replace("gray", "grey").capitalize()


def rgb_to_cmyk(r: int, g: int, b: int) -> tuple[int, int, int, int]:
    """Convert 8-bit sRGB channels to device-independent C, M, Y, K percentages (0-100)."""
    rf = max(0, min(255, int(r))) / 255.0
    gf = max(0, min(255, int(g))) / 255.0
    bf = max(0, min(255, int(b))) / 255.0
    k = 1.0 - max(rf, gf, bf)
    if k >= 0.999:
        return (0, 0, 0, 100)
    denom = 1.0 - k
    c = (1.0 - rf - k) / denom
    m = (1.0 - gf - k) / denom
    y = (1.0 - bf - k) / denom
    return (
        round(c * 100.0),
        round(m * 100.0),
        round(y * 100.0),
        round(k * 100.0),
    )


@dataclass(frozen=True)
class ColourIdentification:
    """Multi-space colour identification, hue family, and closest ink reference."""

    hex_value: str
    rgb: tuple[int, int, int]
    cmyk: tuple[int, int, int, int]
    suggested_name: str
    hue_family: str
    lab_l: float
    lab_a: float
    lab_b: float
    chroma: float
    lch_h: float
    delta_e_name: float
    reference_code: str
    reference_name: str
    reference_delta_e: float


@dataclass(frozen=True)
class _LexiconIndex:
    names: tuple[str, ...]
    labs: NDArray[np.float64]
    tree: KDTree
    ref_codes: tuple[str, ...]
    ref_names: tuple[str, ...]
    ref_labs: NDArray[np.float64]
    ref_tree: KDTree


@lru_cache(maxsize=1)
def _get_lexicon_index() -> _LexiconIndex:
    seen_rgb: set[tuple[int, int, int]] = set()
    names: list[str] = []
    labs: list[list[float]] = []

    def _add(name: str, rgb: tuple[int, int, int]) -> None:
        if rgb in seen_rgb:
            return
        seen_rgb.add(rgb)
        c_lab = Color("srgb", [rgb[0] / 255.0, rgb[1] / 255.0, rgb[2] / 255.0]).convert(
            "lab-d65"
        )
        coords = c_lab.coords()
        names.append(name)
        labs.append([float(coords[0]), float(coords[1]), float(coords[2])])

    for t_name, t_rgb in _TEXTILE_LEXICON:
        _add(t_name, t_rgb)

    for css_name in webcolors.names("css3"):
        c_rgb = webcolors.name_to_rgb(css_name)
        title = _title_case_css_name(css_name)
        # CSS3 defines "darkgrey" (#A9A9A9) lighter than "grey" (#808080); prefer clear label.
        if css_name.lower() in ("darkgray", "darkgrey"):
            title = "Neutral Stone Grey"
        _add(title, (int(c_rgb.red), int(c_rgb.green), int(c_rgb.blue)))

    ref_codes: list[str] = []
    ref_names: list[str] = []
    ref_labs: list[list[float]] = []
    for r_code, r_name, r_rgb in _TEXTILE_INK_REFERENCES:
        c_lab = Color(
            "srgb", [r_rgb[0] / 255.0, r_rgb[1] / 255.0, r_rgb[2] / 255.0]
        ).convert("lab-d65")
        coords = c_lab.coords()
        ref_codes.append(r_code)
        ref_names.append(r_name)
        ref_labs.append([float(coords[0]), float(coords[1]), float(coords[2])])

    lab_arr = np.asarray(labs, dtype=np.float64)
    ref_arr = np.asarray(ref_labs, dtype=np.float64)
    return _LexiconIndex(
        names=tuple(names),
        labs=lab_arr,
        tree=KDTree(lab_arr),
        ref_codes=tuple(ref_codes),
        ref_names=tuple(ref_names),
        ref_labs=ref_arr,
        ref_tree=KDTree(ref_arr),
    )


def classify_hue_family(lab_l: float, lab_a: float, lab_b: float) -> str:
    """Classify perceptual CIE L*a*b* coordinates into a readable textile hue family."""
    chroma = math.hypot(lab_a, lab_b)
    if chroma < 9.5:
        if lab_l < 22.0:
            return "Black / Charcoal"
        if lab_l > 86.0:
            return "White / Ivory"
        return "Neutral Grey"

    hue = (math.degrees(math.atan2(lab_b, lab_a)) + 360.0) % 360.0
    if 15.0 <= hue < 75.0 and lab_l < 48.0 and chroma < 42.0:
        return "Brown / Earth"
    if hue >= 332.0 or (hue < 18.0 and lab_l >= 48.0):
        return "Magenta / Rose"
    if hue < 44.5:
        return "Red / Coral"
    if hue < 73.0:
        return "Orange / Peach"
    if hue < 96.0 or (hue < 104.5 and lab_l >= 72.0):
        return "Yellow / Gold"
    if hue < 126.0:
        return "Olive / Moss"
    if hue < 172.0:
        return "Green"
    if hue < 225.0:
        return "Teal / Cyan"
    if hue < 304.5:
        return "Blue / Navy"
    return "Violet / Purple"


def identify_colour(rgb: tuple[int, int, int]) -> ColourIdentification:
    """Identify an exact RGB triple using CIE L*a*b* D65 + SciPy KDTree + CIEDE2000."""
    r = max(0, min(255, int(rgb[0])))
    g = max(0, min(255, int(rgb[1])))
    b = max(0, min(255, int(rgb[2])))
    lab_coords = (
        Color("srgb", [r / 255.0, g / 255.0, b / 255.0]).convert("lab-d65").coords()
    )
    lab_vec = np.array(
        [float(lab_coords[0]), float(lab_coords[1]), float(lab_coords[2])]
    )

    lexicon = _get_lexicon_index()
    _, candidate_idxs = lexicon.tree.query(lab_vec, k=min(12, len(lexicon.names)))
    idxs = [int(i) for i in np.atleast_1d(candidate_idxs)]
    cand_labs = lexicon.labs[idxs]
    deltas = np.atleast_1d(
        np.asarray(
            colour.delta_E(lab_vec[None, :], cand_labs, method="CIE 2000"),
            dtype=np.float64,
        )
    )
    best_pos = int(np.argmin(deltas))
    best_name = lexicon.names[idxs[best_pos]]
    best_de = float(deltas[best_pos])

    _, ref_cands = lexicon.ref_tree.query(lab_vec, k=min(8, len(lexicon.ref_codes)))
    ref_idxs = [int(i) for i in np.atleast_1d(ref_cands)]
    ref_cand_labs = lexicon.ref_labs[ref_idxs]
    ref_deltas = np.atleast_1d(
        np.asarray(
            colour.delta_E(lab_vec[None, :], ref_cand_labs, method="CIE 2000"),
            dtype=np.float64,
        )
    )
    best_ref_pos = int(np.argmin(ref_deltas))
    best_ref_idx = ref_idxs[best_ref_pos]

    chroma = math.hypot(lab_vec[1], lab_vec[2])
    lch_h = (math.degrees(math.atan2(lab_vec[2], lab_vec[1])) + 360.0) % 360.0
    family = classify_hue_family(
        float(lab_vec[0]), float(lab_vec[1]), float(lab_vec[2])
    )
    return ColourIdentification(
        hex_value=f"#{r:02X}{g:02X}{b:02X}",
        rgb=(r, g, b),
        cmyk=rgb_to_cmyk(r, g, b),
        suggested_name=best_name,
        hue_family=family,
        lab_l=round(float(lab_vec[0]), 2),
        lab_a=round(float(lab_vec[1]), 2),
        lab_b=round(float(lab_vec[2]), 2),
        chroma=round(chroma, 2),
        lch_h=round(lch_h, 1),
        delta_e_name=round(best_de, 2),
        reference_code=lexicon.ref_codes[best_ref_idx],
        reference_name=lexicon.ref_names[best_ref_idx],
        reference_delta_e=round(float(ref_deltas[best_ref_pos]), 2),
    )


def assign_unique_swatch_names(rgbs: list[tuple[int, int, int]]) -> list[str]:
    """Assign deterministic human-readable names across a palette, avoiding duplicate labels."""
    identities = [identify_colour(rgb) for rgb in rgbs]
    counts: dict[str, int] = {}
    for ident in identities:
        counts[ident.suggested_name] = counts.get(ident.suggested_name, 0) + 1

    seen_occurrence: dict[str, int] = {}
    resolved: list[str] = []
    for ident in identities:
        base = ident.suggested_name
        if counts[base] <= 1:
            resolved.append(base)
            continue
        idx = seen_occurrence.get(base, 0) + 1
        seen_occurrence[base] = idx
        if idx == 1:
            resolved.append(base)
        elif counts[base] == 2:
            first_l = next(
                other.lab_l for other in identities if other.suggested_name == base
            )
            tone = "Light" if ident.lab_l > first_l + 4.0 else "Deep"
            resolved.append(
                f"{base} ({tone})"
                if tone == "Light" or ident.lab_l < first_l - 4.0
                else f"{base} 2"
            )
        else:
            resolved.append(f"{base} {idx}")
    return resolved
