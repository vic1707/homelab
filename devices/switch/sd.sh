#!/usr/bin/env bash
# Compare the Switch's SD card with recipe.parmentier.yml, update it in place, or adopt its files, with parmentier.
set -euo pipefail

usage() {
	cat << EOF
Usage:
  ${0##*/} diff SD [OPTION...]           List what a sync would change on the card, file by file
  ${0##*/} sync SD [OPTION...]           Update the card, then remove macOS's ._ files from it
  ${0##*/} sync SD --eject [OPTION...]   The same, then eject the card
  ${0##*/} adopt SD PATH... [OPTION...]  Print a package placing the card's files at PATH

SD is the card's mount point, such as /Volumes/SWITCH. Other options go to
parm: --content and --untracked (diff), --dry-run, --prune, --force and
--take SIDE[:PATH] (sync), --local DIR and --name (adopt, DIR beside this
script), -v, -q, --verify, --offline, --locked. See \`parm diff --help\`,
\`parm sync --help\` and \`parm adopt --help\`.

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
	info=$(diskutil info -plist "${sd}" 2> /dev/null) ||
		die "${sd} is not a mount point: give the card's, such as /Volumes/SWITCH"
	type=$(plutil -extract FilesystemType raw - <<< "${info}")
	case ${type} in
		msdos | exfat) ;;
		*) die "${sd} is ${type}, not FAT32 or exFAT" ;;
	esac
}

case ${1:-} in
	-h | --help)
		usage
		exit 0
		;;
	diff | sync | adopt) command=$1 ;;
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
