#!/usr/bin/env bash
#
# Regenerate the Android.bp files with meson2hermetic. Soong does not run
# meson, so they are generated here and committed.
#
#   bash gaokun3/gen-android-bp.sh [--tree ROOT] [--generator DIR] [--log FILE]
#
#   --tree ROOT      Also check, in the whole source tree at ROOT, that every
#                    module the generated files refer to is defined and that
#                    nothing outside external/mesa3d uses a module that is
#                    no longer generated (takes a few minutes).
#   --generator DIR  Use this meson2hermetic checkout instead of the pinned
#                    commit, which is fetched into ~/.cache/gaokun-mesa.
#   --log FILE       Write the generator log here.
#
# Run it on a clean worktree after a change that affects the build
# (meson.build files, the configuration in gaokun3/, a new base) and commit
# the result separately. Do not edit the generated Android.bp files by hand.
#
# Steps:
#   1. Check the prerequisites: VERSION is 26.1.*, python3 >= 3.11 (the
#      generator uses tomllib), and the worktree is clean.
#   2. Fetch the generator, the meson2hermetic branch of
#      gurchetansingh/mesonbuild, at a pinned commit (the branch is
#      force-pushed).
#   3. Check that the handwritten gfxstream block at the end of the root
#      Android.bp matches gaokun3/gfxstream_workaround.txt. The generator
#      pastes that file back, so an upstream change to the block that is
#      not copied there would be reverted silently.
#   4. Delete the generated Android.bp files (those with "The Magma GPU
#      Project" in their header) and run meson convert with the
#      configuration in gaokun3/.
#   5. gaokun3/postprocess.py: limit vulkan.freedreno to 64-bit.
#   6. Parse every Android.bp with bpfmt, if one is found ($BPFMT, or
#      prebuilts/build-tools in the source tree).
#   7. gaokun3/check-output.py: Turnip is built for msm and not for KGSL,
#      its shared libraries can be loaded by an SP-HAL, module references
#      resolve, and no genrule command contains an absolute path.
#
# Exit status: 0 on success, 1 if a step failed, 2 on a usage or
# environment error. Once step 4 has started, the worktree is no longer
# clean: after a failure, restore it (git checkout . && git clean -fd)
# before running again.

set -euo pipefail

M2H_URL=https://github.com/gurchetansingh/mesonbuild.git
M2H_BRANCH=meson2hermetic
# Head of the branch on 2026-10-08 ("Consolidate custom default select
# instances per value"). Before moving the pin, regenerate and review the
# diff and the check-output.py result.
M2H_SHA=1217e6125d76e87912c71b15d517473c46d7b13f

HERE=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
MESA=$(cd "$HERE/.." && pwd -P)

die() { echo "error: $*" >&2; exit 1; }
usage() { sed -n '6,15p' "$0" >&2; exit 2; }

GEN= TREE= LOG=
while [ $# -gt 0 ]; do
	case "$1" in
	--generator) GEN=$2; shift 2 ;;
	--tree) TREE=$2; shift 2 ;;
	--log) LOG=$2; shift 2 ;;
	-h|--help) usage ;;
	*) echo "unknown argument: $1" >&2; usage ;;
	esac
done
LOG=${LOG:-${TMPDIR:-/tmp}/mesa-gen-android-bp.$$.log}

# 1. Prerequisites
ver=$(cat "$MESA/VERSION" 2>/dev/null || true)
case "$ver" in
26.1.*) ;;
*) echo "error: VERSION is '$ver'; this configuration is only verified with Mesa 26.1" >&2; exit 2 ;;
esac
python3 -c 'import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)' ||
	{ echo "error: python3 >= 3.11 is required (the generator uses tomllib)" >&2; exit 2; }
for f in aosp_mesa3d.toml platforms.toml dependencies.toml gfxstream_workaround.txt; do
	[ -f "$HERE/$f" ] || { echo "error: gaokun3/$f not found" >&2; exit 2; }
done
st=$(git -C "$MESA" status --porcelain) ||
	{ echo "error: cannot read the git status of $MESA" >&2; exit 2; }
[ -z "$st" ] || { echo "error: the worktree has uncommitted changes" >&2; exit 2; }
echo "Mesa $ver in $MESA"

# 2. Generator
if [ -z "$GEN" ]; then
	GEN=${XDG_CACHE_HOME:-$HOME/.cache}/gaokun-mesa/mesonbuild-$M2H_SHA
	if [ ! -f "$GEN/meson.py" ]; then
		echo "Fetching meson2hermetic $M2H_SHA into $GEN"
		rm -rf "$GEN.tmp"
		mkdir -p "$GEN.tmp"
		git -C "$GEN.tmp" init -q
		git -C "$GEN.tmp" remote add origin "$M2H_URL"
		# GitHub serves a commit by its SHA; otherwise fall back to the
		# branch (the checkout below fails if the commit is gone from it).
		git -C "$GEN.tmp" fetch -q --depth 1 origin "$M2H_SHA" ||
			git -C "$GEN.tmp" fetch -q --depth 200 origin "$M2H_BRANCH"
		git -C "$GEN.tmp" checkout -q "$M2H_SHA" ||
			die "cannot check out generator commit $M2H_SHA (was the branch force-pushed?)"
		mv "$GEN.tmp" "$GEN"
	fi
fi
[ -f "$GEN/meson.py" ] || die "$GEN/meson.py not found"
gsha=$(git -C "$GEN" rev-parse HEAD 2>/dev/null || echo unknown)
[ "$gsha" = "$M2H_SHA" ] || echo "warning: the generator is at $gsha, not at the pinned $M2H_SHA"
echo "Generator: $GEN ($gsha)"

# 3. Handwritten gfxstream block: from the comment that starts with "This is
# a special handwritten template" to the end of the root Android.bp. Once
# generated, it is the copy pasted back, so this also holds on a rerun.
if ! python3 - "$MESA/Android.bp" "$HERE/gfxstream_workaround.txt" <<'EOF'
import sys
bp, want = (open(p).read() for p in sys.argv[1:])
i = bp.find('/*\n * This is a special handwritten template')
sys.exit(0 if i >= 0 and bp[i:].rstrip('\n') == want.rstrip('\n') else 1)
EOF
then
	echo "error: the handwritten gfxstream block at the end of Android.bp differs from" >&2
	echo "  gaokun3/gfxstream_workaround.txt. If upstream changed it, copy the block" >&2
	echo "  (from '/*' and 'This is a special handwritten template' to the end of" >&2
	echo "  the file) to gfxstream_workaround.txt, review the change and run again." >&2
	exit 1
fi
echo "Handwritten gfxstream block: unchanged"

# 4. Regenerate
before=$(mktemp)
trap 'rm -f "$before"' EXIT
python3 "$HERE/check-output.py" "$MESA" --dump-names > "$before"
old_bps=$(grep -rl --include=Android.bp 'The Magma GPU Project' "$MESA" | grep -v '/\.git/' || true)
echo "Deleting $(printf '%s\n' "$old_bps" | grep -c . || true) generated Android.bp files"
printf '%s\n' "$old_bps" | while read -r f; do [ -n "$f" ] && rm -f "$f"; done

echo "Running meson convert (log: $LOG)"
if ! python3 "$GEN/meson.py" convert \
	--config="$HERE/aosp_mesa3d.toml" \
	--platforms="$HERE/platforms.toml" \
	--dependencies="$HERE/dependencies.toml" \
	--project-dir="$MESA" > "$LOG" 2>&1; then
	tail -20 "$LOG" >&2
	die "meson convert failed (the old Android.bp files are deleted: restore the worktree with git checkout . && git clean -fd before running again)"
fi
! grep -E 'ERROR|Traceback' "$LOG" || die "the generator log contains ERROR or Traceback"
grep 'WARNING' "$LOG" | sort | uniq -c | sed 's/^/  /' || true
new_bps=$(grep -rl --include=Android.bp 'The Magma GPU Project' "$MESA" | grep -v '/\.git/' || true)
gone=$(comm -23 <(printf '%s\n' "$old_bps" | sort) <(printf '%s\n' "$new_bps" | sort) | grep . || true)
added=$(comm -13 <(printf '%s\n' "$old_bps" | sort) <(printf '%s\n' "$new_bps" | sort) | grep . || true)
echo "Generated $(printf '%s\n' "$new_bps" | grep -c .) Android.bp files" \
	"($(printf '%s' "$added" | grep -c . || true) new, $(printf '%s' "$gone" | grep -c . || true) gone)"
[ -z "$gone" ] || printf '  gone: %s\n' $gone

# 5-7. Post-processing and checks
python3 "$HERE/postprocess.py" "$MESA"
# bpfmt only parses (-l lists the files whose formatting differs, without
# changing them).
BPFMT=${BPFMT:-}
for c in "${TREE:+$TREE/prebuilts/build-tools/linux-x86/bin/bpfmt}" \
	"$MESA/../../prebuilts/build-tools/linux-x86/bin/bpfmt"; do
	[ -z "$BPFMT" ] && [ -n "$c" ] && [ -x "$c" ] && BPFMT=$c
done
if [ -n "$BPFMT" ]; then
	bperr=0
	while read -r f; do
		out=$("$BPFMT" -l "$f" 2>&1) || { echo "  error: $out" >&2; bperr=1; continue; }
		[ -z "$out" ] || echo "  note: bpfmt would format $out differently (harmless)"
	done < <(find "$MESA" -name Android.bp -not -path '*/.git/*')
	[ $bperr = 0 ] || die "bpfmt cannot parse some Android.bp files (see above)"
	echo "bpfmt: every Android.bp parses"
else
	echo "warning: bpfmt not found (set BPFMT or pass --tree), skipping the syntax check"
fi
python3 "$HERE/check-output.py" "$MESA" --before-names "$before" ${TREE:+--tree "$TREE"} ||
	die "check-output.py failed"
echo "Done. Review the diff and commit the Android.bp files."
