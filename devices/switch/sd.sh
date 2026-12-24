#!/usr/bin/env bash
# Compare the Switch's SD card with recipe.parmentier.yml, update it in place, or adopt its files, with parmentier.
# Also checks file-based emuMMCs for fragmentation.
set -euo pipefail

usage() {
	cat << EOF
Usage:
  ${0##*/} diff SD [OPTION...]           List what a sync would change on the card, file by file
  ${0##*/} sync SD [OPTION...]           Update the card, then remove macOS's ._ files from it
  ${0##*/} sync SD --eject [OPTION...]   The same, then eject the card
  ${0##*/} adopt SD PATH... [OPTION...]  Print a package placing the card's files at PATH
  ${0##*/} frag SD                       Count the fragments of the card's file-based emuMMCs (sudo)

SD is the card's mount point, such as /Volumes/SWITCH. Other options go to
parm: --content and --untracked (diff), --dry-run, --prune, --force and
--take SIDE[:PATH] (sync), --local DIR and --name (adopt, DIR beside this
script), -v, -q, --verify, --offline, --locked. See \`parm diff --help\`,
\`parm sync --help\` and \`parm adopt --help\`.

A file-based emuMMC whose files hold more than 511 fragments each does not
boot: Atmosphère stops before Horizon starts, a black screen on Mariko. Its
files are written once, so check it after creating one. FAT32 only.

PARM names parmentier's command (default: parm). Downloads are kept in
PARMENTIER_CACHE (default: .cache/parmentier, beside this script). The recipe
is decrypted with SOPS_AGE_KEY_FILE (default: homelab's .age-keys/master.age).
EOF
}

die() {
	printf 'sd.sh: %s\n' "$*" >&2
	exit 1
}

usage_error() {
	[[ $# == 0 ]] || printf 'sd.sh: %s\n' "$*" >&2
	usage >&2
	exit 2
}

# The recipe's plaintext: the console's keys are encrypted in it.
recipe() {
	SOPS_AGE_KEY_FILE=${SOPS_AGE_KEY_FILE:-${root}/../../.age-keys/master.age} \
		sops decrypt "${root}/recipe.parmentier.yml"
}

# The card must be a mounted FAT32 or exFAT volume.
check_card() {
	[[ -d ${sd} ]] || die "no such folder: ${sd}"
	sd=$(realpath -- "${sd}")
	local info type
	# diskutil knows mount points only, whatever their names hold.
	info=$(diskutil info -plist "${sd}" 2> /dev/null) \
		|| die "${sd} is not a mount point: give the card's, such as /Volumes/SWITCH"
	type=$(plutil -extract FilesystemType raw - <<< "${info}")
	case ${type} in
		msdos | exfat) ;;
		*) die "${sd} is ${type}, not FAT32 or exFAT" ;;
	esac
}

# Atmosphère's emummc maps each file's clusters in a table of 1024 entries,
# two per fragment: past 511 fragments, it stops (Fatal_FatfsMemExhaustion).
# Reads the FAT from the raw device, so needs root. Read only.
fragments() {
	local folders=() folder info device
	for folder in "${sd}"/emuMMC/*/; do
		[[ -e ${folder}file_based ]] && folders+=("${folder#"${sd}/"}eMMC")
	done
	((${#folders[@]})) || die "no file-based emuMMC in ${sd}/emuMMC"
	info=$(diskutil info -plist "${sd}")
	[[ $(plutil -extract FilesystemName raw - <<< "${info}") == "MS-DOS FAT32" ]] \
		|| die "${sd} is not FAT32: only FAT32 is checked"
	device=$(plutil -extract DeviceNode raw - <<< "${info}")
	device=${device/disk/rdisk}
	echo "Reading ${device}'s FAT as root"
	sudo python3 -I - "${device}" "${folders[@]}" << 'PY'
import os, struct, sys

LIMIT = (1024 - 1) // 2
fd = os.open(sys.argv[1], os.O_RDONLY)


def read(offset, size):
    return os.pread(fd, size, offset)


boot = read(0, 512)
bps, spc, reserved, nfats = struct.unpack_from("<HBHB", boot, 11)
fat_size, root = struct.unpack_from("<I", boot, 36)[0], struct.unpack_from("<I", boot, 44)[0]
cluster_size, data = bps * spc, (reserved + nfats * fat_size) * bps
fat = read(reserved * bps, fat_size * bps)


def chain(c):
    while 2 <= c < 0x0FFFFFF8:
        yield c
        c = struct.unpack_from("<I", fat, c * 4)[0] & 0x0FFFFFFF


def entries(first):
    for c in chain(first):
        block = read(data + (c - 2) * cluster_size, cluster_size)
        for i in range(0, cluster_size, 32):
            e = block[i : i + 32]
            if e[0] == 0:
                return
            if e[0] == 0xE5 or e[11] == 0x0F or e[11] & 0x08:
                continue
            name = e[0:8].decode("ascii", "replace").rstrip()
            ext = e[8:11].decode("ascii", "replace").rstrip()
            start = struct.unpack_from("<H", e, 20)[0] << 16 | struct.unpack_from("<H", e, 26)[0]
            yield (name + "." + ext if ext else name), start, bool(e[11] & 0x10)


failed = False
for folder in sys.argv[2:]:
    cluster = root
    for part in folder.split("/"):
        cluster = next(c for n, c, d in entries(cluster) if d and n == part.upper())
    print(folder)
    for name, start, is_dir in sorted(entries(cluster)):
        if is_dir or name.startswith("_"):  # ._ files, short-named _NAME~N
            continue
        clusters = list(chain(start))
        count = 1 + sum(b != a + 1 for a, b in zip(clusters, clusters[1:])) if clusters else 0
        failed |= count > LIMIT
        print(f"  {name:6} {count:6} fragments" + ("  more than emummc maps" if count > LIMIT else ""))
if failed:
    print(f"Past {LIMIT} fragments, this emuMMC does not boot: write it again on emptier free space.")
    sys.exit(1)
print(f"Each file is under emummc's {LIMIT} fragments.")
PY
}

case ${1:-} in
	-h | --help)
		usage
		exit 0
		;;
	diff | sync | adopt | frag) command=$1 ;;
	*) usage_error ;;
esac
(($# >= 2)) || usage_error "${command} needs the card's mount point"
sd=$2
shift 2
eject=0
dry_run=0
args=()
for arg; do
	case ${arg} in
		--eject) eject=1 ;;
		--dry-run)
			dry_run=1
			args+=("${arg}")
			;;
		*) args+=("${arg}") ;;
	esac
done
[[ ${eject} == 0 || ${command} == sync ]] || usage_error "--eject goes with sync"

root=$(realpath -- "${BASH_SOURCE[0]}")
root=${root%/*}
# CTGP-DX alone is 4 GB, and Google Drive refuses it for a day once downloaded too often: keep downloads.
export PARMENTIER_CACHE=${PARMENTIER_CACHE:-${root}/.cache/parmentier}
check_card
if [[ ${command} == frag ]]; then
	((${#args[@]} == 0)) || usage_error "frag takes no option"
	fragments
	exit
fi

# Decrypted first, so that a missing key stops here, with sops's own message.
plain=$(recipe)
"${PARM:-parm}" "${command}" - "${sd}" --base "${root}" --lock-as recipe.parmentier.yml "${args[@]}" <<< "${plain}"

if [[ ${command} == sync && ${dry_run} == 0 ]]; then
	# macOS stores extended attributes as ._ files on FAT. parmentier removes
	# those of what it writes; hbmenu lists the others as broken apps, so they
	# go too, such as those of files copied by hand, with Finder's .DS_Store.
	# macOS's own folders are left alone: they refuse to be read. Not -delete,
	# which walks them anyway: it implies -depth, which disables -prune.
	find "${sd}" \( -path "${sd}/.Spotlight-V100" -o -path "${sd}/.fseventsd" \) -prune \
		-o -type f \( -name '._*' -o -name .DS_Store \) -print -exec rm -f -- {} + | sed 's/^/removed /'
	sync
	if [[ ${eject} == 1 ]]; then
		diskutil eject "${sd}"
	fi
fi
