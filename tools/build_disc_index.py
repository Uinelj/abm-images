#!/usr/bin/env python3
"""Build a compact PSP/PS1 UMD/CD disc image index from LaunchBox Metadata.zip.

Data source: LaunchBox Games Database (https://gamesdb.launchbox-app.com/)
The generated JSON contains serial -> image filename pointers (primary lookup)
and normalized title -> image filename pointers (fallback), served directly
from https://images.launchbox-app.com/ (no images are copied).

LaunchBox's metadata has no Sony disc serials, so serial -> title data is
joined from public serial databases (romm fixtures and GameDB-PSP).
"""

import argparse
import datetime
import json
import pathlib
import re
import tempfile
import urllib.request
import xml.etree.ElementTree as ET
import zipfile

METADATA_URL = "https://gamesdb.launchbox-app.com/Metadata.zip"
IMAGE_BASE_URL = "https://images.launchbox-app.com/"
SCHEMA_VERSION = 2

# serial source: platform -> ordered list of (label, url). Earlier sources win
# when two sources disagree on the image for the same serial.
SERIAL_SOURCES = {
    "psp": [
        (
            "romm",
            "https://raw.githubusercontent.com/rommapp/romm/master/backend/handler/metadata/fixtures/psp_serial_index.json",
        ),
        (
            "GameDB-PSP",
            "https://github.com/niemasd/GameDB-PSP/releases/latest/download/PSP.titles.json",
        ),
    ],
    "ps1": [
        (
            "romm",
            "https://raw.githubusercontent.com/rommapp/romm/master/backend/handler/metadata/fixtures/ps1_serial_index.json",
        ),
    ],
}

REGION_ORDER = [
    "north america",
    "world",
    "united kingdom",
    "europe",
    "france",
    "germany",
    "spain",
    "italy",
    "japan",
]

ARABIC_TO_ROMAN = {
    "1": "i",
    "2": "ii",
    "3": "iii",
    "4": "iv",
    "5": "v",
    "6": "vi",
    "7": "vii",
    "8": "viii",
    "9": "ix",
    "10": "x",
    "11": "xi",
    "12": "xii",
}
ROMAN_TO_ARABIC = {v: k for k, v in ARABIC_TO_ROMAN.items()}


def normalize_title(s: str) -> str:
    """Normalize a game title for fast exact-key lookup on PS Vita."""
    s = (s or "").lower()
    # Strip trailing/inline parenthetical tags like "(USA)", "(En,Fr,De)", "(v1.01)"
    s = re.sub(r"\s*\([^)]*\)", "", s)
    s = re.sub(r"\s*\[[^\]]*\]", "", s)
    # Remove punctuation/spaces so minor differences ("Ac!d" vs "Acid", ":" vs "-") match
    s = re.sub(r"[^a-z0-9]+", "", s)
    return s


def normalize_serial(raw: str):
    """Normalize a disc serial to the 9-char form used by ABM (SLUS01324).

    Source databases sometimes append suffixes (SLUS-00128-0, ULUS-10160GH,
    SLES-00151#2). Keep the standard 4-letter + 5-digit base when present.
    """
    if not raw:
        return None
    key = re.sub(r"[^a-z0-9]+", "", str(raw).lower()).upper()
    if not key:
        return None
    m = re.match(r"^([A-Z]{4}\d{5})", key)
    if m:
        return m.group(1)
    if 9 <= len(key) <= 10 and re.match(r"^[A-Z0-9]+$", key):
        return key
    return None


def title_keys(s: str):
    """Ordered candidate keys used to join serial-database titles to LaunchBox."""
    if not s:
        return []
    out = []

    def add(k):
        if k and k not in out:
            out.append(k)

    variants = [s]
    if "&" in s:
        variants.append(s.replace("&", " and "))
    if re.search(r"\band\b", s, re.I):
        variants.append(re.sub(r"\band\b", "&", s, flags=re.I))
    # Publishers sometimes include / omit "Disney's" / "Walt Disney's".
    variants.append(re.sub(r"^\s*(?:walt\s+)?disney(?:'s|s)?\s+", "", s, flags=re.I))
    variants.append(re.sub(r"\bfeat\.?\b", "featuring", s, flags=re.I))
    variants.append(re.sub(r"\bfeaturing\b", "feat", s, flags=re.I))
    variants.append(re.sub(r"\bvs\.?\b", "versus", s, flags=re.I))
    variants.append(re.sub(r"\bversus\b", "vs", s, flags=re.I))

    for v in variants:
        k = normalize_title(v)
        if not k:
            continue
        add(k)
        # Leading/trailing article variants ("Legend of Zelda, The" etc.).
        if k.startswith("the") and len(k) > 3:
            add(k[3:])
            add(k[3:] + "the")
        if k.endswith("the") and len(k) > 3:
            add(k[:-3])
            add("the" + k[:-3])
        # Arabic <-> Roman numeral variants ("4" vs "IV").
        for mapping in (ARABIC_TO_ROMAN, ROMAN_TO_ARABIC):
            tokens = re.findall(r"[a-z0-9]+", v.lower())
            changed = False
            rendered = []
            for token in tokens:
                rep = mapping.get(token)
                if rep:
                    changed = True
                    rendered.append(rep)
                else:
                    rendered.append(token)
            if changed:
                add("".join(rendered))

    # Redump-style subtitle suffixes ("Game - Subtitle") not always present in LB.
    for v in variants:
        for sep in (" - ", " – ", " — "):
            if sep in v:
                add(normalize_title(v.split(sep, 1)[0]))
                add(normalize_title(v.rsplit(sep, 1)[0]))
    return out


def region_rank(region: str) -> int:
    r = (region or "").lower()
    try:
        return REGION_ORDER.index(r)
    except ValueError:
        return 99


def fetch_url(url: str, timeout: int = 120) -> bytes:
    req = urllib.request.Request(
        url,
        headers={"User-Agent": "AdrenalineBubbleManager-DiscIndex/1.0"},
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read()


def download_metadata_zip(dest: pathlib.Path) -> pathlib.Path:
    data = fetch_url(METADATA_URL)
    dest.write_bytes(data)
    return dest


def fetch_serial_source(platform: str, sources=None):
    """Return ordered (source_label, serial, title) rows from public serial DBs."""
    entries = []
    sources = sources or SERIAL_SOURCES.get(platform, ())
    for label, url in sources:
        raw = fetch_url(url, timeout=60)
        data = json.loads(raw.decode("utf-8"))
        count = 0
        for raw_serial, info in data.items():
            serial = normalize_serial(raw_serial)
            if not serial:
                continue
            if isinstance(info, dict):
                title = info.get("title") or info.get("name") or ""
            else:
                title = info
            if not title:
                continue
            entries.append((label, serial, str(title)))
            count += 1
        print(f"  serial source {platform}/{label}: {len(data)} rows, {count} usable")
    return entries


def build_index(zip_path: pathlib.Path, include_alts: bool = True, serial_data=None) -> dict:
    # Map DatabaseID -> platform key ("psp" / "ps1") and primary name
    game_plat = {}
    game_name = {}
    game_alts = {}
    best_disc = {"psp": {}, "ps1": {}}  # DatabaseID -> (score, filename)

    with zipfile.ZipFile(zip_path) as zf:
        with zf.open("Metadata.xml") as f:
            for _, elem in ET.iterparse(f, events=("end",)):
                tag = elem.tag
                if tag == "Game":
                    plat = elem.findtext("Platform")
                    if plat == "Sony PSP":
                        gid = elem.findtext("DatabaseID")
                        if gid:
                            game_plat[gid] = "psp"
                            game_name[gid] = elem.findtext("Name") or ""
                    elif plat == "Sony Playstation":
                        gid = elem.findtext("DatabaseID")
                        if gid:
                            game_plat[gid] = "ps1"
                            game_name[gid] = elem.findtext("Name") or ""
                    elem.clear()
                elif tag == "GameAlternateName":
                    gid = elem.findtext("DatabaseID")
                    if gid in game_plat:
                        alt = elem.findtext("AlternateName") or ""
                        if alt:
                            game_alts.setdefault(gid, []).append(alt)
                    elem.clear()
                elif tag == "GameImage":
                    gid = elem.findtext("DatabaseID")
                    plat_key = game_plat.get(gid)
                    if plat_key:
                        img_type = elem.findtext("Type") or ""
                        if img_type in ("Disc", "Fanart - Disc"):
                            fn = elem.findtext("FileName") or ""
                            if fn:
                                is_fanart = 0 if img_type == "Disc" else 1
                                # Prefer PNG (transparent UMD disc) over JPG when region ties
                                ext_rank = 0 if fn.lower().endswith(".png") else 1
                                r_rank = region_rank(elem.findtext("Region") or "")
                                score = (is_fanart, r_rank, ext_rank)
                                prev = best_disc[plat_key].get(gid)
                                if prev is None or score < prev[0]:
                                    best_disc[plat_key][gid] = (score, fn)

    out = {
        "schema": SCHEMA_VERSION,
        "source": "LaunchBox Games Database (https://gamesdb.launchbox-app.com/)",
        "serials_source": "romm fixtures + GameDB-PSP (see tools/build_disc_index.py)",
        "updated": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%d"),
        "base": IMAGE_BASE_URL,
        "psp": {},
        "ps1": {},
        "serials": {"psp": {}, "ps1": {}},
    }

    # Expanded title lookup used only while joining serial-database titles.
    serial_title_lookup = {"psp": {}, "ps1": {}}
    for plat_key in ("psp", "ps1"):
        table = out[plat_key]
        # Primary names first
        for gid, (_, fn) in best_disc[plat_key].items():
            key = normalize_title(game_name.get(gid, ""))
            if key and key not in table:
                table[key] = fn
            for candidate in title_keys(game_name.get(gid, "")):
                serial_title_lookup[plat_key].setdefault(candidate, fn)
        # Alternate names second (never overwrite a primary match)
        if include_alts:
            for gid, (_, fn) in best_disc[plat_key].items():
                for alt in game_alts.get(gid, ()):
                    key = normalize_title(alt)
                    if key and key not in table:
                        table[key] = fn
                    for candidate in title_keys(alt):
                        serial_title_lookup[plat_key].setdefault(candidate, fn)

    if serial_data is None:
        serial_data = {}
        for plat_key in ("psp", "ps1"):
            serial_data[plat_key] = fetch_serial_source(plat_key)

    for plat_key in ("psp", "ps1"):
        title_lookup = serial_title_lookup[plat_key]
        serial_table = out["serials"][plat_key]
        conflicts = 0
        for _label, serial, title in serial_data.get(plat_key, ()):
            hit = None
            for key in title_keys(title):
                if key in title_lookup:
                    hit = title_lookup[key]
                    break
            if not hit:
                continue
            if serial in serial_table:
                if serial_table[serial] != hit:
                    conflicts += 1
                continue
            serial_table[serial] = hit
        print(
            f"  {plat_key}: {len(serial_table)} serials mapped to "
            f"{len(set(serial_table.values()))} images"
            + (f" ({conflicts} serial conflicts ignored)" if conflicts else "")
        )

    return out


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--zip",
        type=pathlib.Path,
        default=None,
        help="Path to an already-downloaded Metadata.zip (downloads if omitted).",
    )
    parser.add_argument(
        "--out",
        type=pathlib.Path,
        default=pathlib.Path("docs/umd_discs.json"),
        help="Output JSON path (default: docs/umd_discs.json).",
    )
    parser.add_argument(
        "--no-alts",
        action="store_true",
        help="Do not include GameAlternateName aliases.",
    )
    args = parser.parse_args()

    if args.zip:
        index = build_index(args.zip, include_alts=not args.no_alts)
    else:
        with tempfile.TemporaryDirectory() as tmp:
            zip_path = pathlib.Path(tmp) / "Metadata.zip"
            print(f"Downloading {METADATA_URL} ...")
            download_metadata_zip(zip_path)
            index = build_index(zip_path, include_alts=not args.no_alts)

    args.out.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(index, separators=(",", ":"), sort_keys=True)
    args.out.write_text(payload, encoding="utf-8")
    print(
        f"Wrote {args.out}: {len(index['psp'])} PSP + {len(index['ps1'])} PS1 title entries, "
        f"{len(index['serials']['psp'])} PSP + {len(index['serials']['ps1'])} PS1 serial entries "
        f"({len(payload):,} bytes / {len(payload)/1024:.1f} KB)"
    )


if __name__ == "__main__":
    main()
