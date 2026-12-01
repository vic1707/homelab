#!/usr/bin/env bash
# Copy the GameCube and Wii disc images and the Virtual Console WADs found under
# SOURCE, at any depth, to a loader drive (RVLoader, USB Loader GX, Nintendont),
# skipping games already on it:
#   GameCube .iso      -> DRIVE/games/<Folder>/game.iso (disc2.iso for disc 2), as is
#   Wii .iso or .wbfs  -> DRIVE/wbfs/<Folder>/<ID6>.wbfs, through wit, in 4 GB parts for FAT32
#   Wii VC .wad        -> DRIVE/vc/<Folder>/<File>.wad, as is (stock RVLoader only reads vc/ itself)
# <Folder> is the name of the folder holding the file in SOURCE: name your games
# there (USB Loader GX wants it as "Title [ID6]"). A file directly in SOURCE goes
# by its own name instead, minus the extension (a .wad keeps it, straight in vc/).
# The console and ID come from each file's header, not from its name.
set -euo pipefail

readonly GC_MAGIC=c2339f3d  # at 0x1C
readonly WII_MAGIC=5d1c9ea3 # at 0x18
# A WAD starts with its header size, 0x20, then its type (Is, ib or Bk).
readonly WAD_MAGIC='^00000020(49730000|69620000|426b0000)'
readonly GIB=1073741824 MIB=1048576

usage() {
	cat >&2 << EOF
Usage: ${0##*/} [-i] SOURCE_DIR DRIVE_DIR   (e.g. /Volumes/RVLOADER)

  -i, --interactive   Pick the games to copy in fzf, with their size on the
                      drive against its free space
EOF
	exit 2
}

die() {
	printf '%s: %s\n' "${0##*/}" "$*" >&2
	exit 1
}

human() {
	if (($1 >= GIB)); then
		printf '%d.%d GiB' $(($1 / GIB)) $(($1 % GIB * 10 / GIB))
	else
		printf '%d MiB' $((($1 + MIB - 1) / MIB))
	fi
}

# fzf's header and Enter key: the selected games' total against the drive's
# free space. fzf calls it back as `games.sh __budget MODE FREE PRESENT FILE`,
# FILE holding the selected lines (index TAB bytes TAB label).
budget() {
	local mode=$1 free=$2 present=$3 count=${FZF_SELECT_COUNT:-0} total=0 bytes
	local selected available status
	if ((count)); then
		while IFS=$'\t' read -r _ bytes _; do
			total=$((total + bytes))
		done < "$4"
	fi
	selected=$(human "${total}")
	available=$(human "${free}")
	status="${selected} selected (${count} games), ${available} free"
	if ((total > free)); then
		bytes=$(human $((total - free)))
		status+=", ${bytes} too much"
	fi
	case ${mode} in
		header)
			printf 'TAB: select   Enter: copy   Esc: cancel   (%d games already on the drive)\n%s' \
				"${present}" "${status}"
			;;
		enter)
			if ((count == 0)); then
				printf 'change-header:Select games with TAB first\n%s' "${status}"
			elif ((total > free)); then
				printf 'change-header:Too big for the drive: unselect some games\n%s' "${status}"
			else
				printf 'accept'
			fi
			;;
		*) die "unknown budget mode: ${mode}" ;;
	esac
}

if [[ ${1-} == __budget ]]; then
	shift
	budget "$@"
	exit
fi

# Print the first 32 header bytes as hex.
header() {
	od -An -tx1 -N 32 -v -- "$1" | tr -d ' \n'
}

# Print a WAD's title ID (ID4): the low half of its TMD's title ID. The TMD
# follows the header, certificates, CRL and ticket, each padded to 64 bytes,
# whose sizes the header gives at 0x00, 0x08, 0x0C and 0x10.
wad_id() {
	local offset=0 field
	for field in 0 16 24 32; do
		offset=$((offset + ((16#${2:field:8} + 63) & ~63)))
	done
	dd if="$1" bs=1 skip=$((offset + 0x190)) count=4 2> /dev/null
}

need_wit() {
	command -v wit > /dev/null || die "wit is required for Wii discs"
}

# Print the size a game takes on the drive: the scrubbed WBFS file for Wii,
# as wit computes it, the file itself otherwise.
drive_size() {
	local bytes
	if [[ $2 != wii ]]; then
		bytes=$(wc -c < "$1")
		printf '%s' "${bytes// /}"
	else
		# One line: blocks, then the ISO, .wbfs, 500g and 3t sizes, the third
		# value; skip any "B" unit, which wit's builds disagree on printing.
		bytes=$(wit ISOSIZE -ll --unit bytes --no-header -- "$1" | awk '{
			for (i = 1; i <= NF; i++) if ($i != "B" && ++n == 3) { print $i; exit }
		}')
		[[ ${bytes} =~ ^[0-9]+$ ]] || die "wit cannot size ${1}"
		printf '%s' "${bytes}"
	fi
}

cleanup() {
	[[ -z ${tmp} ]] || rm -rf -- "${tmp}"
}

# Copy disc number $1 of the scan to its place, beside it first, then moved
# in: an interrupted copy never looks like a game on the drive.
copy() {
	local src=${srcs[$1]} output=${outputs[$1]} name parts
	if [[ -e ${output} || -L ${output} ]]; then
		printf 'Skipping existing %s\n' "${output}"
		return
	fi
	printf 'Copying %s -> %s\n' "${src}" "${output}"
	name=${output##*/}
	tmp=$(mktemp -d "${drive_dir}/.partial.XXXXXX")
	if [[ ${consoles[$1]} != wii ]]; then
		cp -- "${src}" "${tmp}/${name}"
	else
		wit copy --wbfs --split -- "${src}" "${tmp}/${name}"
		[[ -s ${tmp}/${name} ]] || die "wit produced no WBFS for ${src}"
	fi
	mkdir -p -- "${output%/*}"
	parts=("${tmp}/${name%.wbfs}".wbf[0-9]*)
	# The first part goes last; the next run replaces parts an interruption left.
	[[ ! -e ${parts[0]} ]] || mv -f -- "${parts[@]}" "${output%/*}/"
	mv -n -- "${tmp}/${name}" "${output}"
	cleanup
	tmp=
}

interactive=0
case ${1-} in
	-i | --interactive)
		interactive=1
		shift
		;;
	-*) usage ;;
	*) ;;
esac
[[ $# == 2 ]] || usage
[[ -d $1 ]] || die "source directory not found: $1"
[[ -d $2 ]] || die "drive directory not found: $2"
((! interactive)) || command -v fzf > /dev/null || die "interactive mode needs fzf"
source_dir=$(realpath -- "$1")
drive_dir=$(realpath -- "$2")
[[ ! ${source_dir} -ef ${drive_dir} ]] || die "source and drive must be different directories"

tmp=
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

# Hidden entries (macOS's ._ files, .Trashes) and the drive itself are left out.
# A split WBFS is found by its first part, .wbfs; wit reads the rest.
# shellcheck disable=SC2312 # the listing's status is checked by the wait below
mapfile -d '' -t files < <(
	find "${source_dir}" -mindepth 1 \( -path "${drive_dir}" -o -name '.*' \) -prune \
		-o -type f \( -iname '*.iso' -o -iname '*.wbfs' -o -iname '*.wad' \) -print0 | sort -z
)
wait "$!" || die "cannot list ${source_dir}"

# The discs to copy: source, console, destination, and the label to pick them by.
srcs=() consoles=() outputs=() labels=()
declare -A planned=()
present=0
((! interactive)) || printf 'Scanning %d files...\n' "${#files[@]}" >&2
for file in "${files[@]}"; do
	hex=$(header "${file}")
	if [[ ${file} == *.[wW][bB][fF][sS] || ${hex:48:8} == "${WII_MAGIC}" ]]; then
		need_wit
		console=wii
		id=$(wit ID6 -- "${file}")
	elif [[ ${hex:56:8} == "${GC_MAGIC}" ]]; then
		console=gc
		id=$(head -c 6 -- "${file}")
	elif [[ ${hex} =~ ${WAD_MAGIC} ]]; then
		console=vc
		id=$(wad_id "${file}" "${hex}")
		[[ ${id} =~ ^[A-Z0-9]{4}$ ]] || die "unreadable title ID in ${file}"
	else
		printf 'Not a GameCube or Wii disc, nor a WAD, skipping: %s\n' "${file}" >&2
		continue
	fi
	[[ ${console} == vc || ${id} =~ ^[A-Z0-9]{6}$ ]] || die "unreadable game ID in ${file}"

	# Names come from SOURCE as they are: the game's folder, or the file's own name.
	base=${file##*/}
	folder=${file%/*}
	if [[ ${folder} == "${source_dir}" ]]; then
		name=${base%.*}
		folder=
	else
		folder=${folder##*/}
		name=${folder}
	fi
	label=${name}
	if [[ ${console} == wii ]]; then
		output="${drive_dir}/wbfs/${name}/${id}.wbfs"
	elif [[ ${console} == vc ]]; then
		output="${drive_dir}/vc/${folder:+${folder}/}${base}"
		label=${base%.*}
	else
		case ${hex:12:2} in
			00) output="${drive_dir}/games/${name}/game.iso" ;;
			01)
				output="${drive_dir}/games/${name}/disc2.iso"
				label+=" (disc 2)"
				;;
			*) die "unexpected disc number in ${file}" ;;
		esac
	fi
	[[ ! -L ${output%/*} ]] || die "refusing to write through a symlink: ${output%/*}"
	if [[ -e ${output} || -L ${output} ]]; then
		present=$((present + 1))
		((interactive)) || printf 'Skipping existing %s\n' "${output}"
		continue
	fi
	if [[ -n ${planned[${output}]-} ]]; then
		printf 'Skipping %s: same game as %s\n' "${file}" "${planned[${output}]}" >&2
		continue
	fi
	planned[${output}]=${file}
	srcs+=("${file}")
	consoles+=("${console}")
	outputs+=("${output}")
	labels+=("${label}")
done

if ((${#srcs[@]} == 0)); then
	printf 'Nothing to copy (%d games already on the drive)\n' "${present}"
	exit 0
fi

chosen=("${!srcs[@]}")
if ((interactive)); then
	lines=()
	for i in "${!srcs[@]}"; do
		bytes=$(drive_size "${srcs[i]}" "${consoles[i]}")
		case ${consoles[i]} in
			gc) console=GC ;;
			wii) console=Wii ;;
			*) console=VC ;;
		esac
		size=$(human "${bytes}")
		lines+=("$(printf '%s\t%s\t%9s  %-3s  %s' "${i}" "${bytes}" "${size}" "${console}" "${labels[i]}")")
	done
	free=$(df -Pk -- "${drive_dir}" | awk 'NR == 2 { print $4 * 1024 }')
	self=$(realpath -- "${BASH_SOURCE[0]}")
	budget_cmd="bash $(printf '%q' "${self}") __budget"
	set +e
	picked=$(printf '%s\n' "${lines[@]}" | fzf --multi --layout=reverse \
		--with-shell='bash -c' --delimiter='\t' --with-nth=3 --accept-nth=1 \
		--bind="start,multi:transform-header:${budget_cmd} header ${free} ${present} {+f}" \
		--bind="enter:transform:${budget_cmd} enter ${free} ${present} {+f}")
	status=$?
	set -e
	((status != 130)) || die "cancelled"
	((status == 0)) || die "fzf failed"
	# An empty pick would read as index 0: the first game.
	[[ -n ${picked} ]] || die "nothing selected"
	mapfile -t chosen <<< "${picked}"
fi

for i in "${chosen[@]}"; do
	copy "${i}"
done
