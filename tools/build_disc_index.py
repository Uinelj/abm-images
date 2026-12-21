#!/usr/bin/env python3
"""Build a compact PSP/PS1 UMD/CD disc image index from LaunchBox Metadata.zip.

Data source: LaunchBox Games Database (https://gamesdb.launchbox-app.com/)
The generated JSON contains only normalized title -> image filename pointers
served directly from https://images.launchbox-app.com/ (no images are copied).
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


def normalize_title(s: str) -> str:
    """Normalize a game title for fast exact-key lookup on PS Vita."""
    s = (s or "").lower()
    # Strip trailing/inline parenthetical tags like "(USA)", "(En,Fr,De)", "(v1.01)"
    s = re.sub(r"\s*\([^)]*\)", "", s)
    s = re.sub(r"\s*\[[^\]]*\]", "", s)
    # Remove punctuation/spaces so minor differences ("Ac!d" vs "Acid", ":" vs "-") match
    s = re.sub(r"[^a-z0-9]+", "", s)
    return s


def region_rank(region: str) -> int:
    r = (region or "").lower()
    try:
        return REGION_ORDER.index(r)
    except ValueError:
        return 99


def download_metadata_zip(dest: pathlib.Path) -> pathlib.Path:
    req = urllib.request.Request(
        METADATA_URL,
        headers={"User-Agent": "AdrenalineBubbleManager-DiscIndex/1.0"},
    )
    with urllib.request.urlopen(req, timeout=120) as resp, open(dest, "wb") as out:
        while True:
            chunk = resp.read(1024 * 1024)
            if not chunk:
                break
            out.write(chunk)
    return dest


def build_index(zip_path: pathlib.Path, include_alts: bool = True) -> dict:
    # Map DatabaseID -> platform key ("psp" / "ps1") and primary name
    game_plat = {}
    game_name = {}
    game_alts = {}
    best_disc = {"psp": {}, "ps1": {}}  # DatabaseID -> (rank, is_fanart, filename)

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
                elif tag == "GameAlternateName" and include_alts:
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
                    elem.clear()
                elif tag in ("GameImage", "Game", "GameAlternateName"):
                    elem.clear()

    out = {
        "source": "LaunchBox Games Database (https://gamesdb.launchbox-app.com/)",
        "updated": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%d"),
        "base": IMAGE_BASE_URL,
        "psp": {},
        "ps1": {},
    }

    for plat_key in ("psp", "ps1"):
        table = out[plat_key]
        # Primary names first
        for gid, (_, fn) in best_disc[plat_key].items():
            key = normalize_title(game_name.get(gid, ""))
            if key and key not in table:
                table[key] = fn
        # Alternate names second (never overwrite a primary match)
        if include_alts:
            for gid, (_, fn) in best_disc[plat_key].items():
                for alt in game_alts.get(gid, ()):
                    key = normalize_title(alt)
                    if key and key not in table:
                        table[key] = fn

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
        f"Wrote {args.out}: {len(index['psp'])} PSP + {len(index['ps1'])} PS1 entries "
        f"({len(payload):,} bytes / {len(payload)/1024:.1f} KB)"
    )


if __name__ == "__main__":
    main()
