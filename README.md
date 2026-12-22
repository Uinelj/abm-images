# abm-images

Compact PSP/PS1 UMD/CD disc art index for [AdrenalineBubbleManager](https://github.com/Uinelj/AdrenalineBubbleManager), served via GitHub Pages.

- **Index URL:** `https://uinelj.github.io/abm-images/umd_discs.json`
- **Schedule:** Rebuilt daily at `09:00 UTC` via GitHub Actions (shortly after LaunchBox's daily `Metadata.zip` update).
- **Source & Attribution:** Metadata pointers are sourced from [LaunchBox Games Database](https://gamesdb.launchbox-app.com/). Disc serial-to-title mappings are joined from [romm metadata fixtures](https://github.com/rommapp/romm) and [GameDB-PSP](https://github.com/niemasd/GameDB-PSP). No images are hosted in this repository; clients download disc images directly from `https://images.launchbox-app.com/`.
- **Lookup order:** Normalized disc serial (`SLUS01324`, `ULUS10383`, …) first, with normalized title / alternate title lookup as fallback.

## Local usage

```sh
python3 tools/build_disc_index.py --out docs/umd_discs.json
```

Or pass an already-downloaded `Metadata.zip`:

```sh
python3 tools/build_disc_index.py --zip /path/to/Metadata.zip --out docs/umd_discs.json
```
