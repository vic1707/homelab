#!/usr/bin/env python3
"""Backs up what only the RP6 holds (ES-DE's scrape, every emulator's saves) as plain files in a
folder, or puts such a backup back: once after a reset's install.py. Over adb, as root, with
install.py's helpers."""

import argparse
import subprocess
from pathlib import Path

from install import ADB, ESDE, HOME_INTENT, TMP, Place, become_root, log, push, q, shell, untar

# Backup folder -> device folder.
BACKUP = {
    "ES-DE/gamelists": "/sdcard/ES-DE/gamelists",
    "ES-DE/downloaded_media": "/sdcard/ES-DE/downloaded_media",
    "RetroArch/saves": "/sdcard/RetroArch/saves",
    "RetroArch/states": "/sdcard/RetroArch/states",
    "Dolphin/GC": "/sdcard/Android/data/org.dolphinemu.dolphinemu/files/GC",
    "Dolphin/Wii": "/sdcard/Android/data/org.dolphinemu.dolphinemu/files/Wii",
    "Dolphin/StateSaves": "/sdcard/Android/data/org.dolphinemu.dolphinemu/files/StateSaves",
    "Eden/save": "/sdcard/Android/data/dev.eden.eden_emulator/files/nand/user/save",
    # Its SD card: what mods (the SMO randomizer) and homebrew write there.
    "Eden/sdmc": "/sdcard/Android/data/dev.eden.eden_emulator/files/sdmc",
    # Its user profiles: saves are kept by profile, which a new install makes anew.
    "Eden/profiles": "/sdcard/Android/data/dev.eden.eden_emulator/files/nand/system/save/8000000000000010",
    "Peanuts/saves": "/sdcard/Android/data/dev.nxnative.android.peanuts/files/saves",
    "Azahar/sdmc": "/sdcard/Azahar/sdmc",
    "Azahar/nand": "/sdcard/Azahar/nand",
    "Azahar/states": "/sdcard/Azahar/states",
    "melonDS": "/sdcard/Android/data/me.magnum.melonds/files/saves",
    "PPSSPP/SAVEDATA": "/sdcard/Android/data/org.ppsspp.ppsspp/files/PSP/SAVEDATA",
    "PPSSPP/PPSSPP_STATE": "/sdcard/Android/data/org.ppsspp.ppsspp/files/PSP/PPSSPP_STATE",
    "ARMSX2/memcards": "/sdcard/Android/data/com.armsx2/files/memcards",
    "ARMSX2/sstates": "/sdcard/Android/data/com.armsx2/files/sstates",
    "Flycast": "/sdcard/Android/data/com.flycast.emulator/files/data",
    "Vita3K": "/sdcard/Android/data/org.vita3k.emulator/files/vita/ux0/user",
    "aPS3e": "/sdcard/Android/data/aenu.aps3e/files/aps3e/config/dev_hdd0/home",
    # Ren'Py's saves and persistent data.
    "Katawa Shoujo": "/sdcard/Android/data/sh.fhs.ksre/files/saves",
    # The Windows games' saves and settings (AppData, Saved Games), in its first container.
    "Winlator": "/data/data/com.winlator.cmod/files/imagefs/home/xuser-1/.wine/drive_c/users/xuser",
    # The mkxp-z port's saves and settings (its game is rebuilt from the library: PC-GAMES.md).
    "Pokemon Uranium": "/data/data/com.mkxpz.uranium/files",
}
# Left out: Azahar's installed titles (CIAs), each a content/ folder beside its saves' data/.
BACKUP_SKIP = "*/title/*/*/content/*"


def backup(target: Path) -> None:
    """Copies BACKUP into a folder, replacing older copies, removing none."""
    assert target.parent.is_dir(), f"{target.parent} not found: is the games drive mounted?"
    total = 0
    for name, folder in BACKUP.items():
        listing = f"{TMP}/backup.list"
        script = f"cd {q(Place(folder).device)} 2>/dev/null && find . -type f ! -path {q(BACKUP_SKIP)} > {listing}"
        total += untar(f"{script} && [ -s {listing} ] && tar -cf - -T {listing}; true", target / name)
    log(f"backup: {total} file(s) in {target}")


def restore(source: Path) -> None:
    """Puts a backup back, over what the device has: for a new device."""
    assert source.is_dir(), f"{source} not found: is the games drive mounted?"
    files = {
        f"{folder}/{local.relative_to(source / name).as_posix()}": local
        for name, folder in BACKUP.items()
        for local in (source / name).rglob("*")
        if local.is_file() and not local.name.startswith(".")
    }
    log(f"restore: {len(files)} file(s) from {source}")
    push(files, stop=(ESDE,))  # ES-DE would write its gamelists back
    shell("am", "start", *HOME_INTENT)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("backup", "restore"))
    parser.add_argument("folder", type=Path, help="such as /Volumes/Crucial_500/Games/RP6")
    args = parser.parse_args()
    become_root()
    try:
        (backup if args.command == "backup" else restore)(args.folder)
    finally:
        subprocess.run([*ADB, "unroot"], capture_output=True, check=False)


if __name__ == "__main__":
    main()
