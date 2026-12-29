Needs `adb`, `sops`, `parm` and a key of the recipe (mise's `SOPS_AGE_KEY_FILE`). On a fresh
LineageOS: finish its setup, connect to Wi-Fi, enable USB debugging and **Rooted debugging**,
plug the RP6 in, accept its key, then `./devices/rp6/install.py` (`RP6=<serial>` when several
devices are connected).

## Commands

| `install.py …`                 | What it does                                                                                                                      |
| ------------------------------ | --------------------------------------------------------------------------------------------------------------------------------- |
| `install`                      | Everything (default); skips what's done, so it can run again                                                                      |
| `apps`                         | Obtainium + ES-DE, Obtainium's list, first install of the missing apps                                                            |
| `settings`                     | `settings.yml`: Android settings, permissions, folder grants (Android's UI restarts when they change), `removed`, ES-DE as Home   |
| `diff [TARGET]`                | What a sync would change                                                                                                          |
| `sync [TARGET] [-- PARM ARGS]` | Sync a tree (`sync device --take recipe`); after `device`, the logins                                                             |
| `adopt TARGET PATH…`           | Print a package placing the device's files at PATH, to paste into the recipe                                                      |
| `lock`                         | Add the recipe's new GitHub sources to `parmentier.lock` (no device needed)                                                       |

- **Saves** (and ES-DE's scrape): `./devices/rp6/backup.py backup DIR` / `restore DIR`, to/from DIR
  (`/Volumes/Crucial_500/Games/RP6`); restore once after a reset's `install.py`.
- **A setting changed in an app** (mapping, driver…): `adopt device <its config file>`, paste
  the package into the recipe.
- **A new app**: its Obtainium JSON in the recipe, its permissions in `settings.yml`, then
  `install.py apps`. RetroArch and Winlator (SDK 28) ask before each update: open Obtainium.
- **Games**: `mise run games:rp6-pick LIBRARY [DIR]`, over adb, or to DIR (the microSD's `ROMs` in
  a card reader, much faster). Arcade sets (FBNeo's romsets; 0.78 for MAME 2003-Plus) are listed
  in the library's arcade folders (`SNK - NeoGeo`, `Capcom - CPS1`…, `GAMES_ARCADE`), the other
  `.zip` being patches. Not listed: 3DS CIAs, `.cue`/`.bin` (convert to
  CHD). Switch updates and DLC go to `switch-addons/`, which Eden reads without installing them:
  pick one update per game (Eden's per-game Add-ons turn one off); Peanuts picks them on a game's page.
- **Another microSD**: its UUID (`adb shell ls /storage`) in `settings.yml`'s `games`, then
  `install.py settings`.
- **GPU driver** (Banners-Turnip everywhere, purple-turnip beside it): Eden and Azahar, their
  driver manager; ARMSX2, Vita3K and PPSSPP, `purple` in their graphics settings; Dolphin, Flycast
  and aPS3e, install `/sdcard/Drivers/turnip-purple.zip` from their driver settings.
- **Secrets** (logins, Obtainium's GitHub token, Switch keys, ES-DE's link): never `sops edit` (it rewrites the whole file).
  Write the value in clear (or `inline_xz: !file PATH`), then `mise run sops-seal
devices/rp6/recipe.parmentier.yml`.
- **ES-DE update** (Renovate's PR): the new link from the release email in clear over its `url`,
  its `sha256` (`curl -sL <url> | shasum -a 256`), then seal.

## By hand after `install`

- **ES-DE**: on first start it finds no games: **Create** its system folders. Then Main menu ›
  Scraper › Start: it fills only what a game lacks, so it keeps the names the recipe's gamelists
  give the files of one game ScreenScraper names alike (regions, versions, builds). To refresh what
  games have, turn on Scraper › Other settings › Overwrite files and data for one scrape: those
  names then go back to ScreenScraper's (a sync keeps ES-DE's changes). What ScreenScraper
  lacks or gets wrong: `devices/rp6/screenscraper/` (local). And
  Utilities › Game importer › Android Apps, select all (again for apps installed later).
- **ARMSX2**: log in to RetroAchievements in it (the others get the recipe's login). It starts past
  its setup (BIOS, Turnip, 2x seeded) and offers its own driver build once per version: Not now
  keeps Turnip.
- **Firmware**, from `/sdcard/Firmware`: aPS3e › Install firmware › `PS3UPDAT.PUP`; Vita3K ›
  Install firmware › `PSP2UPDAT.PUP`, then `PSP2UPDAT-fonts.PUP`. The Switch's comes from
  `devices/rp6/tegraexplorer/` (dumped with TegraExplorer, not tracked; the build fails without).
- **Winlator Cmod** and the PC games: [PC-GAMES.md](PC-GAMES.md).
- **DroidDeck**: on Wi-Fi with 10 GB free, let it fetch its runtime, sign in to Steam. Games ›
  Frontend files (sync button), folder `<games>/windows`: ES-DE's PC system (Steam games and
  the PC games of [PC-GAMES.md](PC-GAMES.md)).
- **GameNative**: sign in (Steam's app scans its QR code). For a Steam game it has: Edit this
  game's metadata › Alternative emulator: GameNative.
- **Peanuts Native** starts past its setup (keys, firmware, games folder, kit downloads seeded; it
  asks once how its in-game menus look). Settings › Library › Add folder › Frontend: `<games>/switch`, where
  each game it builds gets a `.nutshell` entry beside the dumps. ES-DE lists those in "Nintendo
  Switch (Peanuts Native)", a system of its own over the same folder, started in Peanuts (the
  Switch list keeps the dumps, in Eden).
- **Fast-forward** is the right extra button (BUTTON_Z): held in RetroArch, Azahar and ARMSX2, a
  toggle in melonDS and Dolphin (its speed limit off), all seeded. By hand, as they write their
  mapping only once used: PPSSPP (Settings › Controls › Control mapping › Fast-forward) and Flycast
  (Settings › Controls › Map › Fast-forward). Eden, aPS3e, Vita3K and Peanuts Native have none.
- **The in-game menu** is the left extra button (BUTTON_C), seeded in RetroArch (Down + Select does
  too), Dolphin, melonDS (beside the Guide button), ARMSX2 and Peanuts Native. By hand, for the
  same reason as fast-forward: PPSSPP (Control mapping › Pause) and Flycast (Map › Menu, on Select
  by default). Azahar, Eden, aPS3e and Vita3K only open theirs with Back.
- **Another game of the same system**: quit the one running first (its menu), not Home. RetroArch
  ignores a game sent while it runs one (ES-DE comes back; the second try starts it), and can't be
  restarted in place (a black screen). Dolphin brings the running game back, and cleared instead
  (ES-DE's `%ACTIVITY_CLEAR_TASK%`) it ignores every game until force-stopped, as it drops launches
  while its emulation thread lives.
- **3DS CIAs**: copy anywhere on the device, install from Azahar's menu.
- **AYN** (Settings › Gamepad): triggers, remapping, calibration, RGB (only the layout is seeded).

## Not working

- **Zelda's Birthday** (N64): crashes leaving Link's tree (white screen, a red line top left), in
  ParaLLEl N64 whatever its renderer (parallel-RDP, angrylion) and RSP. Not the ROM: the patch was
  made against the very base it's built on (2027-01-01). Shelved.
- **Mupen64Plus-Next** (RetroArch, N64): gets no pad input, so the N64 system starts ParaLLEl N64
  (its gamelist's alternative emulator).
- **Pokémon Infinite Fusion** and **Infinite Fusion 2** (Winlator): far too slow to play.
  **Pokémon Xenoverse** (Winlator): no OpenGL context. Both in [PC-GAMES.md](PC-GAMES.md).
