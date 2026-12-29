# PC games on the RP6

By hand for now: what `install.py` would do once it copies them. ES-DE shows them in one **PC**
system (`<games>/windows`: ES-DE's Windows system, redefined in `files/sdcard/ES-DE/custom_systems/`),
next to the Steam games DroidDeck writes there. Each game starts with its own command: DroidDeck for `.steam` files
(the system's default), Winlator Cmod for `.desktop` shortcuts, Android for `.app` files (a package
name); the gamelist seeded by the recipe sets the last two per game. The recipe makes the folder, with
the two `.app` files (its `es-de-pc` package).

## Why Winlator Cmod

coffincolors' fork of brunodev85's Winlator, and ES-DE's default Windows emulator: its first command
starts a `.desktop` shortcut in it (`shortcut_path`), and each shortcut carries its settings
(`[Extra Data]`: container, fullscreen, Box64 preset, DXVK…). It ships WoW64 Proton 9 wines (32-bit
games without a 32-bit Android) and reworked controller support (v13). Upstream is the livelier one,
though: Winlator 11.3 (2026-12) against Cmod 13.1.1 (2025-08). ES-DE starts upstream too, with its
"Winlator Cmod Glibc" command (same package, `com.winlator`); untried with these games.

## The games

On the library drive in `Games/PC/<game>/`, ready to run once built; on the microSD in `PC/<folder>/`,
which Winlator's drive F: is. Shortcuts: `Games/PC/RP6 Winlator shortcuts/` → `<games>/windows/`.

| Game                    | microSD folder       | From the library drive                                                                                       |
| ----------------------- | -------------------- | ------------------------------------------------------------------------------------------------------------ |
| AM2R 1.5.5              | `PC/AM2R`            | `AM2R/AM2R_15_5/` (built: below)                                                                             |
| Cove Kid                | `PC/CoveKid`         | `CoveKid/CoveKid.zip`, extracted                                                                             |
| Pokémon Infinite Fusion | `PC/InfiniteFusion`  | `Pokemon - Infinite Fusion/InfiniteFusion.zip`, extracted (without `.git`, its updater)                      |
| Infinite Fusion 2       | `PC/InfiniteFusion2` | `Pokemon - Infinite Fusion 2/InfiniteFusion2/` (git clone, its `releases` branch: `git pull` updates it)     |
| Pokémon Insurgence      | `PC/Insurgence`      | `Pokemon - Insurgence/PokemonInsurgence-2.0.3-windows-x86_64.zip`, extracted                                 |
| Pokémon Re:Union        | `PC/ReUnion`         | `Pokemon - Project Re Union/Pokemon Reunion Trilogie 06-12-26.zip`, extracted                                |
| Pokémon Uranium         | – (app)              | warmwinter's mkxp-z port (Obtainium; below); `<games>/windows/Pokemon Uranium.app` (recipe) |
| Pokémon Xenoverse       | –                    | Not working (its mkxp-z is 32-bit: no OpenGL context under Winlator)                                         |
| Katawa Shoujo           | – (app)              | KS: Re-Engineered from F-Droid (Obtainium); `<games>/windows/Katawa Shoujo.app` (recipe)          |

Extract the zips on the Mac, not on the device: some name their files in CP437 without saying so, and
Android's `unzip` refuses them ("Invalid entry name"). Python's `zipfile` reads them; macOS's `cp`
or Finder leave `._*` files on the exFAT card, harmless (`dot_clean` removes them).

```sh
cd /Volumes/Crucial_500/Games/PC
python3 -c 'import sys, zipfile; zipfile.ZipFile(sys.argv[1]).extractall(sys.argv[2])' CoveKid/CoveKid.zip /tmp/pc/CoveKid
adb push /tmp/pc/CoveKid /storage/<microSD>/PC/
adb push 'RP6 Winlator shortcuts/.' /storage/<microSD>/ROMs/windows/
adb shell 'rm /storage/<microSD>/ROMs/windows/._*'   # macOS's, which ES-DE would list as games
```

### Pokémon Uranium

Its Windows player fails in Winlator ("No access to memory location"), so it's
[warmwinter's mkxp-z port](https://codeberg.org/warmwinter/uranium-mkxp) for Android (Obtainium:
`com.mkxpz.uranium`, its `uranium-android@` releases). The game goes in the app's folder,
`/sdcard/Android/data/com.mkxpz.uranium/files/mkxp-z/`, no archive needed (its "Load Game Archive"
does the same from a zip): the port's files (a clone of uranium-mkxp: `Data`, `Online`, `preload`,
`stdlib`, `utils`, `mkxp.json`, `Uranium.ini`, `Server.txt`), an empty `Patches` folder, and from
the 1.4.1 game (`Pokemon - Uranium/Pokemon Uranium v1.4.1 portable.zip`) `Audio`, `Fonts`,
`Graphics` (its `Uranium.rgssad` only holds the `Data` the port replaces). Its first start may
crash: start it again. Saves: `/data/data/com.mkxpz.uranium/files` (`backup.py`).

### AM2R

The community's Android port is 32-bit only (armeabi-v7a), which the RP6 can't install. So it's the
Windows build of the Community Updates in Winlator, made from the original 1.1 zip
(`AM2R/am2r-another-metroid-2-remake-1-1.zip`) and the Windows patch data of
[AM2R-Autopatcher-Windows](https://github.com/AM2R-Community-Developers/AM2R-Autopatcher-Windows)
(PatchData V29, Community Updates 1.5.5), with xdelta3 in a container:

```sh
xdelta3 -d -s 1.1/data.win  PatchData/data/data.xdelta  AM2R/data.win
xdelta3 -d -s 1.1/AM2R.exe  PatchData/data/AM2R.xdelta  AM2R/AM2R.exe
cp -r PatchData/data/files_to_copy/. AM2R/
```

## Winlator, once

After its first start (it unpacks its system files): Containers › +, its defaults, and before ✓:

- Drives › Add: F: = `<microSD>/PC` (the shortcuts say `F:\…`).
- DX Wrapper ⚙ › Framerate 60: uncapped by default, a 2D game runs at 1500 fps, the GPU flat out.
- Environment Variables: remove `DXVK_HUD` (its overlay).

It must be container 1, which the shortcuts name (`container_id=1`). Each shortcut also sets
`forceFullscreen=1` (Insurgence opens windowed otherwise).

Controls: with no profile, Winlator hands the gamepad to the game as XInput, which RPG Maker's
players ignore. So the Essentials games' shortcuts (Infinite Fusion 1 and 2, Insurgence, Re:Union)
say `controlsProfile=4`: `files/data/data/com.winlator.cmod/files/profiles/controls-4.icp`, which
the recipe places, turns the RP6's pad into keys, by its buttons' labels (A: C, B: X, X: Z, Y: D,
L1/R1: Q/W, L2/R2: A/S, Start: Enter, Select: Esc, D-pad and left stick: arrows; AYN's xbox layout
sends BUTTON_A from the button labelled B, and so on). It names the pad by its input device
descriptor (`dumpsys input`, the Xbox Wireless Controller's): another pad isn't mapped. Cove Kid and
AM2R read the gamepad themselves.

Both Infinite Fusions draw 1024×768, taller than the container's 1280×720 screen: their shortcuts
say `screenSize=1024x768`, or the text boxes fall off the bottom. Both are too slow to play
(2026-12-31, Cmod 13.1.1): music fine, a few frames a second, minutes on their title screens
(Infinite Fusion's `InfiniteFusion.exe` even exits after its intro). Not the CPU's emulation: Box64's
PERFORMANCE preset changes nothing, and the game's Ruby thread uses half a core; more likely their
OpenGL, through Zink to Vulkan.

Saves: the container's `drive_c/users/xuser` (AppData, Saved Games), which `backup.py` keeps.

Katawa Shoujo: Options › untick Disable adult content (F-Droid's build ticks it; the original has it
off).
