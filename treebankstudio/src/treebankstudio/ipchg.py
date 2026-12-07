"""Text attributes from sentence IDs that carry them, as in the Indiana Parsed
Corpus of Historical High German: year, short title, genre and region
(1376_RotesBuch_Law_Swabia.,12). Read text by text, for texts.tsv: what does
not have this form is left empty. The dialect area follows the regions listed at
https://ipchg.iu.edu/corpus/corpus_structure.html#dialects (empty where the
label does not fit one area)."""
from __future__ import annotations

import collections
import re
from pathlib import Path

GENRE_FIX = {                       # case and spelling variants in the IDs
    "Rel-Sermon": "Rel-sermon", "Rel-Narrative": "Rel-narrative",
    "Lit-Drama": "Lit-drama", "Chronik": "Chronicle",
    "Rel-devotional": "Rel-devotion",   # the site's genre list has Rel-devotion
}
REGION_FIX = {"EFranconia": "EFranc", "Rhine": "Moselfrk"}   # Fierrabras: file name moselfr
SWAPPED = {"1375_buchnatur_bavaria": ("Nature", "Bavaria")}   # ID 1375_BuchNatur_Bavaria_Nature

AREA = {                            # the IPCHG's dialect regions
    "Cologne": "Ripuarian",
    "Hesse": "Hessian/Rhine Franconian/Moselle Franconian",
    "Moselfrk": "Hessian/Rhine Franconian/Moselle Franconian",
    "Rheinfrk": "Hessian/Rhine Franconian/Moselle Franconian",
    "SRhFrk": "Hessian/Rhine Franconian/Moselle Franconian",
    "Hess-Rhfrk": "Hessian/Rhine Franconian/Moselle Franconian",
    "Thuringia": "Thuringian", "Hess-Thur": "Thuringian",
    "Saxony": "Upper Saxon",
    "Alsace": "Alsatian/Badisch", "Baden": "Alsatian/Badisch",
    "Swabia": "Swabian", "Augsburg": "Swabian",
    "Switzerland": "Swiss",
    "EFranc": "East Franconian", "Nuremberg": "East Franconian",
    "Bavaria": "Bavarian",
    "Austria": "Austrian",
    # no single area: Alemannic (MHG; Alsatian/Badisch or Swiss), ThurSax,
    # Silesia, Ruhr
}
FORM = re.compile(r"^\d{4}_[^_,]+(?:_[^_,]+)+\.,\d")
PERIOD = re.compile(r"(?:^|[-_ ])(MHG|ENHG|NHG)$")          # the folders texts-MHG, texts-ENHG, texts-NHG


def attributes(f: Path, textid: str) -> dict[str, str]:
    """period, title, genre, genre_type, region, dialect_area, id_year of a
    text, or {} if most of its sentence IDs do not have the form."""
    ids = re.findall(r"\(ID ([^)\s]*)\)", f.read_text(encoding="utf-8", errors="replace"))
    if sum(bool(FORM.match(i)) for i in ids) <= len(ids) / 2:
        return {}
    prefixes = collections.Counter(re.sub(r"\.?,[^,]*$", "", i) for i in ids)
    parts = prefixes.most_common(1)[0][0].split("_")
    genre, region = SWAPPED.get(textid, (parts[-2], parts[-1]) if len(parts) > 2 else ("", ""))
    genre = GENRE_FIX.get(genre, genre)
    region = REGION_FIX.get(region, region)
    gtype = ("" if not genre else "religious" if genre.startswith("Rel-") else
             "literary" if genre.startswith("Lit-") else "other")
    period = next((m for d in list(f.parents)[:3] if (m := PERIOD.search(d.name))), None)
    return {"period": period.group(1) if period else "", "title": "_".join(parts[1:-2]), "genre": genre,
            "genre_type": gtype, "region": region, "dialect_area": AREA.get(region, ""), "id_year": parts[0]}
