#!/usr/bin/env bash
# Build Wii NAND restore bundles with wiiform.
# Decrypted recipes and seeds only ever travel through pipes, never through files.
set -euo pipefail
shopt -s nullglob

readonly WIIFORM=ghcr.io/vic1707/wiiform:v1.0.0
readonly WII_SEED=ghcr.io/vic1707/wii-seed:v1.0.0
# wiiform's image has no shell; this one lends it one (see SPLIT_STDIN).
readonly BUSYBOX=docker.io/library/busybox:1.37.0-musl
# Directories next to this script that every Wii's recipe may reference (as ../NAME).
readonly SHARED=(.saves)

# Remote Podman (podman machine) only forwards stdin, but wiiform needs two inputs.
# The host sends `recipe NUL seed`: YAML never contains a NUL, so the recipe is
# read up to it into memory, then fed on stdin (a here-doc is an in-memory pipe
# in busybox) while the seed stays on fd 3.
# wiiform must be exec'd, not piped into: Ctrl+C reaches it only as a direct child
# of --init, since a shell defers signals until its foreground pipeline ends.
# shellcheck disable=SC2016 # expanded by the container's shell
readonly SPLIT_STDIN='
	IFS= read -r -d "" recipe && [ -n "${recipe}" ] || {
		echo "build.sh: no recipe received on stdin" >&2
		exit 1
	}
	exec /usr/local/bin/wiiform --recipe - --seed /dev/fd/3 "$@" 3<&0 << RECIPE
${recipe}
RECIPE
'

usage() {
	cat << EOF
Usage:
  ${0##*/} [-p] build [WII...]                Build each WII (default: all of them) into WII/out
  ${0##*/} [-p] build WII --from-backup DUMP  Build WII from a NAND dump, without a seed.yml
  ${0##*/} [-p] extract WII DUMP              Save WII/seed.yml, SOPS-encrypted, from a NAND dump

Options:
  -p, --pull   Pull the container images even if they are already present
  -h, --help   Show this help

A WII is a directory next to this script holding a recipe.yml and, unless built
--from-backup, a seed.yml; both may be plaintext or SOPS-encrypted. A DUMP is a
BootMii NAND backup (nand.bin) with its keys embedded.
WII/out is only replaced once its new build succeeds.
EOF
}

die() {
	printf 'build.sh: %s\n' "$*" >&2
	exit 1
}

usage_error() {
	[[ $# == 0 ]] || printf 'build.sh: %s\n' "$*" >&2
	usage >&2
	exit 2
}

# Print a file's plaintext, decrypting it if SOPS encrypted it.
reveal() {
	local status
	status=$(sops filestatus "$1")
	if [[ ${status} == '{"encrypted":true}' ]]; then
		sops decrypt "$1"
	else
		cat -- "$1"
	fi
}

ensure_images() {
	local image
	for image; do
		if [[ ${pull} == 1 ]] || ! podman image exists "${image}"; then
			printf '==> Pulling %s\n' "${image}" >&2
			podman pull "${image}" > /dev/null
		fi
	done
}

# Print the seed of a NAND dump. --log-driver=none keeps it out of Podman's logs.
dump_seed() {
	podman run --rm --init --pull=never --userns=keep-id --network=none --log-driver=none \
		-v "$1:/backup.bin:ro" "${WII_SEED}" /backup.bin
}

# Resolve a WII argument (a name, or a path to it) to its absolute directory.
resolve_wii() {
	local dir=$1
	[[ -d ${dir} ]] || dir=${root}/$1
	[[ -d ${dir} ]] || die "no such Wii: $1"
	dir=$(realpath -- "${dir}")
	[[ ${dir%/*} == "${root}" ]] || die "not a Wii directory of ${root}: $1"
	wii=${dir}
}

resolve_dump() {
	[[ -f $1 && -r $1 ]] || die "NAND dump not readable: $1"
	dump=$(realpath -- "$1")
}

# Stream `recipe NUL seed`, as SPLIT_STDIN expects.
send_inputs() {
	reveal "${wii}/recipe.yml"
	printf '\0'
	if [[ -n ${dump} ]]; then
		dump_seed "${dump}"
	else
		reveal "${wii}/seed.yml"
	fi
}

cleanup() {
	[[ -z ${stage} ]] || rm -rf -- "${stage}"
}

extract() {
	local seed=${wii}/seed.yml
	[[ ! -e ${seed} && ! -L ${seed} ]] || die "refusing to replace ${seed}"

	stage=$(mktemp "${wii}/.seed.XXXXXX")
	dump_seed "${dump}" | sops encrypt --filename-override "${seed}" > "${stage}"
	[[ -s ${stage} ]] || die "SOPS did not produce an encrypted seed"
	# A hard link publishes the seed atomically, and fails rather than replace one.
	ln -- "${stage}" "${seed}"
	printf 'Saved %s\n' "${seed}"
}

build() {
	local name=${wii##*/} dir mounts=()
	[[ -f ${wii}/recipe.yml ]] || die "no recipe: ${wii}/recipe.yml"
	[[ -n ${dump} || -f ${wii}/seed.yml ]] || die "no seed: ${wii}/seed.yml (extract one, or use --from-backup)"

	for dir in "${SHARED[@]}"; do
		[[ ! -d ${root}/${dir} ]] || mounts+=(-v "${root}/${dir}:/wiis/${dir}:ro")
	done
	mkdir -p -- "${cache}"
	stage=$(mktemp -d "${wii}/.out.XXXXXX")

	printf '==> Building %s\n' "${name}" >&2
	send_inputs | podman run --rm -i --init --pull=never --userns=keep-id --umask=0077 --log-driver=none \
		-v "${wii}:/wiis/${name}:ro" "${mounts[@]}" -w "/wiis/${name}" \
		-v "${stage}:/stage" -v "${cache}:/cache" -e WIIFORM_CACHE=/cache \
		--mount "type=image,source=${BUSYBOX},destination=/busybox" \
		--entrypoint /busybox/bin/busybox "${WIIFORM}" \
		sh -euc "${SPLIT_STDIN}" wiiform --boot-policy preserve-source --output /stage/out

	# Swap the new bundle in; the old one goes with the stage.
	[[ ! -e ${wii}/out ]] || mv -- "${wii}/out" "${stage}/previous"
	mv -- "${stage}/out" "${wii}/out"
	cleanup
	stage=
	printf 'Built %s\n' "${wii}/out"
}

pull=0
dump=
args=()
while (($#)); do
	case $1 in
		-h | --help)
			usage
			exit 0
			;;
		-p | --pull) pull=1 ;;
		--from-backup)
			(($# >= 2)) || usage_error "--from-backup needs a NAND dump"
			dump=$2
			shift
			;;
		--)
			shift
			args+=("$@")
			break
			;;
		-*) usage_error "unknown option: $1" ;;
		*) args+=("$1") ;;
	esac
	shift
done
set -- "${args[@]}"

root=$(realpath -- "${BASH_SOURCE[0]}")
root=${root%/*}
cache=${root}/.cache/wiiform
export SOPS_CONFIG=${root}/../../.config/.sops.yml
key_file=${root}/../../.age-keys/master.age
if [[ -z ${SOPS_AGE_KEY_FILE:-} && -s ${key_file} ]]; then
	export SOPS_AGE_KEY_FILE=${key_file}
fi
umask 077
stage=
trap cleanup EXIT
trap 'exit 129' HUP
trap 'exit 130' INT
trap 'exit 143' TERM

case ${1:-} in
	extract)
		[[ $# == 3 && -z ${dump} ]] || usage_error
		resolve_wii "$2"
		resolve_dump "$3"
		ensure_images "${WII_SEED}"
		extract
		;;
	build)
		shift
		wiis=()
		if (($#)); then
			for arg; do
				resolve_wii "${arg}"
				wiis+=("${wii}")
			done
		else
			for recipe in "${root}"/*/recipe.yml; do
				wiis+=("${recipe%/*}")
			done
			((${#wiis[@]})) || die "no Wii found: no */recipe.yml next to ${0##*/}"
		fi
		if [[ -n ${dump} ]]; then
			[[ ${#wiis[@]} == 1 ]] || usage_error "--from-backup builds exactly one WII"
			resolve_dump "${dump}"
			ensure_images "${WII_SEED}"
		fi
		ensure_images "${WIIFORM}" "${BUSYBOX}"
		for wii in "${wiis[@]}"; do
			build
		done
		;;
	*) usage_error ;;
esac
