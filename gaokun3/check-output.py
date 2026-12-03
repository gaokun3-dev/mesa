#!/usr/bin/env python3
"""Check the Android.bp files that meson2hermetic generated, without a build.

Usage:
  python3 gaokun3/check-output.py <mesa directory> [--before-names FILE] [--tree ROOT]
  python3 gaokun3/check-output.py <mesa directory> --dump-names   (list the module names)
Exit status: 0 if every check passes, 1 otherwise.

Checks:
  1. vulkan.freedreno exists, is a vendor cc_library_shared installed in
     hw/, and is built for 64-bit only.
  2. Turnip builds tu_knl_drm_msm.cc (the mainline msm kernel driver) and
     neither the KGSL nor the virtio backend: a KGSL-only Turnip cannot
     open the GPU on this device.
  3. The shared_libs of vulkan.freedreno and of its static dependencies
     are libraries an SP-HAL can load. Apps load Turnip as a
     same_process_hal_file, so its dependencies must be LLNDK or labeled
     same_process_hal_file in the device tree's sepolicy/file_contexts
     (libui, libdrm, ...). libzstd is a library that is not (see
     dependencies.toml).
  4. Module references resolve: every module the generated files refer to
     is defined in Mesa or is a known external module. With --tree, each
     external module is looked up in the whole tree (Soong fails while
     parsing on an undefined module, even if nothing builds it).
  5. Modules that are no longer generated (--before-names): with --tree,
     nothing outside external/mesa3d may still refer to them
     (device/generic/goldfish, hardware/google/gfxstream, ...).
  6. No genrule command contains an absolute path (the generator once
     wrote the build host's path to external/mesa3d into cmd).
  7. The static driconf table (driconf_static.h) is built with
     00-turnip-defaults.conf (postprocess.py).
"""
import argparse
import os
import re
import sys

REF_KEYS = {
    'defaults', 'static_libs', 'whole_static_libs', 'shared_libs', 'header_libs',
    'generated_headers', 'generated_sources', 'tools', 'libs', 'rustlibs',
    'proc_macros', 'srcs', 'export_generated_headers', 'export_header_lib_headers',
    'export_static_lib_headers', 'export_shared_lib_headers',
}
# What app processes (the SP-HAL namespace) can load: bionic and LLNDK, plus
# the vendor libraries the device tree labels same_process_hal_file in
# sepolicy/file_contexts (such as libui.so, next to vulkan.freedreno.so).
SPHAL_OK = {
    'libc', 'libm', 'libdl', 'libc++', 'liblog', 'libcutils', 'libhardware',
    'libnativewindow', 'libsync', 'libz', 'libdrm', 'libui',
}
TURNIP = 'vulkan.freedreno'

MOD_RE = re.compile(r'^([a-z_][a-z0-9_]*) \{\n(.*?)^\}\n', re.M | re.S)
NAME_RE = re.compile(r'^    name: "([^"]+)",', re.M)
PROP_RE = re.compile(r'^    ([a-z_]+): ')
STR_RE = re.compile(r'"([^"]*)"')


def parse_modules(mesa):
    """Return {name: {'type': ..., 'file': ..., 'text': ..., 'refs': {key: set(str)}}}."""
    mods = {}
    for root, dirs, files in os.walk(mesa):
        dirs[:] = [d for d in dirs if d != '.git']
        if 'Android.bp' not in files:
            continue
        path = os.path.join(root, 'Android.bp')
        text = open(path, encoding='utf-8').read()
        for m in MOD_RE.finditer(text):
            mtype, body = m.group(1), m.group(2)
            nm = NAME_RE.search(body)
            if not nm:
                continue                  # package { ... }
            refs, key = {}, None
            for line in body.split('\n'):
                pm = PROP_RE.match(line)
                if pm:
                    key = pm.group(1)
                elif line.startswith('    ') and not line.startswith('     '):
                    key = None if line.strip() in ('},', '}),', ']', '],') else key
                if key not in REF_KEYS:
                    continue
                # select() branch keys (('arm64', 'android'): [, 'android': [,
                # soong_config_variable(...)) are not module names.
                if re.search(r'"\s*\)?\s*:\s*\[', line) or 'select(' in line:
                    continue
                for s in STR_RE.findall(line.split(': ', 1)[1] if pm else line):
                    refs.setdefault(key, set()).add(s)
            mods[nm.group(1)] = {'type': mtype, 'file': os.path.relpath(path, mesa),
                                 'text': body, 'refs': refs}
    return mods


def module_refs(mod):
    """Return the modules a module refers to (":name" in srcs, tools without the //path: prefix)."""
    out = set()
    for key, vals in mod['refs'].items():
        for v in vals:
            if key == 'srcs':
                if v.startswith(':'):
                    out.add(v[1:].split('{')[0])
            elif key == 'tools' and v.startswith('//'):
                out.add(v.split(':', 1)[1])
            else:
                out.add(v)
    return out


def tree_index(root, wanted_names, wanted_refs):
    """Walk every Android.bp in the tree once: which names are defined, and
    which are referred to outside external/mesa3d."""
    defined, referenced = set(), {}
    skip = {'.repo', 'out', '.git'}
    pat_ref = re.compile(r'"(:?)(%s)"' % '|'.join(re.escape(n) for n in sorted(wanted_refs))) \
        if wanted_refs else None
    for dirpath, dirs, files in os.walk(root):
        rel = os.path.relpath(dirpath, root)
        if rel == '.':
            dirs[:] = [d for d in dirs if d not in skip]
        if 'Android.bp' not in files:
            continue
        try:
            text = open(os.path.join(dirpath, 'Android.bp'), encoding='utf-8', errors='replace').read()
        except OSError:
            continue
        for n in NAME_RE.findall(text):
            if n in wanted_names:
                defined.add(n)
        # The indentation is not always four spaces: also match name: at any indentation.
        for n in re.findall(r'^\s*name:\s*"([^"]+)"', text, re.M):
            if n in wanted_names:
                defined.add(n)
        if pat_ref and not (rel == 'external/mesa3d' or rel.startswith('external/mesa3d/')):
            for m in pat_ref.finditer(text):
                referenced.setdefault(m.group(2), set()).add(rel)
    return defined, referenced


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('mesa')
    ap.add_argument('--dump-names', action='store_true')
    ap.add_argument('--before-names')
    ap.add_argument('--tree')
    a = ap.parse_args()
    mods = parse_modules(a.mesa)
    if a.dump_names:
        print('\n'.join(sorted(mods)))
        return 0

    bad = []
    def fail(msg):
        bad.append(msg)
        print('  error: ' + msg)
    def ok(msg):
        print('  ok: ' + msg)

    print('check-output: %d modules' % len(mods))
    # 1-2. Turnip itself
    t = mods.get(TURNIP)
    if not t:
        fail('no %s module' % TURNIP)
    else:
        body = t['text']
        (ok if t['type'] == 'cc_library_shared' else fail)('%s is a %s' % (TURNIP, t['type']))
        (ok if 'vendor: true' in body else fail)('vendor: true')
        (ok if 'relative_install_path: "hw"' in body else fail)('relative_install_path: "hw"')
        (ok if 'compile_multilib: "64"' in body else fail)('compile_multilib: "64" (postprocess.py)')
        srcs = t['refs'].get('srcs', set())
        (ok if 'tu_knl_drm_msm.cc' in srcs else fail)('srcs include tu_knl_drm_msm.cc (msm)')
        for k in ('tu_knl_kgsl.cc', 'tu_knl_drm_virtio.cc'):
            (fail if k in srcs else ok)('srcs do not include %s' % k)
        (ok if 'tu_image.cc' in srcs else fail)('srcs include tu_image.cc')
        # 3. Shared libraries of Turnip and its static dependencies
        seen, stack, shared = set(), [TURNIP], {}
        while stack:
            n = stack.pop()
            if n in seen or n not in mods:
                continue
            seen.add(n)
            r = mods[n]['refs']
            for s in r.get('shared_libs', ()):
                shared.setdefault(s, set()).add(n)
            stack += list(r.get('static_libs', ())) + list(r.get('whole_static_libs', ()))
        extra = {s: v for s, v in shared.items() if s not in SPHAL_OK}
        if extra:
            for s, v in sorted(extra.items()):
                fail('shared_libs not loadable by an SP-HAL: %s (from %s)' % (s, ', '.join(sorted(v))))
        else:
            ok('shared_libs are all loadable by an SP-HAL: %s' % ', '.join(sorted(shared)))

    # 4. Module references
    allrefs = set()
    for m in mods.values():
        allrefs |= module_refs(m)
    external = sorted(r for r in allrefs if r not in mods)
    print('  %d external modules: %s' % (len(external), ' '.join(external)))

    # 5. Modules that are no longer generated
    gone = []
    if a.before_names:
        before = {l.strip() for l in open(a.before_names) if l.strip()}
        gone = sorted(before - set(mods))
        new = sorted(set(mods) - before)
        print('  compared with before: %d modules new, %d gone' % (len(new), len(gone)))
        if gone:
            print('    gone: ' + ' '.join(gone))

    if a.tree:
        print('Looking up external and gone modules in every Android.bp under %s' % a.tree)
        defined, referenced = tree_index(a.tree, set(external), set(gone))
        missing = [n for n in external if n not in defined]
        if missing:
            for n in missing:
                fail('external module not defined in the tree: %s' % n)
        else:
            ok('every external module is defined')
        for n in gone:
            if n in referenced:
                fail('module %s is gone but still used in %s' % (n, ', '.join(sorted(referenced[n])[:5])))
        if gone and not any(n in referenced for n in gone):
            ok('nothing outside external/mesa3d uses the modules that are gone')

    # 6. Absolute paths in genrule commands. Only cmd is checked: macros such as
    #    xmlconfig's -DDATADIR="/usr/local/share" are Mesa's own defaults, not
    #    paths of the build host.
    absp = []
    cmd_re = re.compile(r'^    cmd: (.*?)(?=^    [a-z_]+: |\Z)', re.M | re.S)
    for n, m in mods.items():
        for c in cmd_re.findall(m['text']):
            if re.search(r'(?<![\w$)])/(home|tmp|usr|opt|root)/', c):
                absp.append('%s (%s)' % (n, m['file']))
    if absp:
        fail('absolute path in the genrule cmd of %s' % ', '.join(absp[:10]))
    else:
        ok('no absolute path in genrule commands')

    # 7. Turnip's driconf file in the static table
    rule = mods.get('driconf_static.h')
    group = mods.get('files_drirc_turnip')
    if rule and group and ':files_drirc_turnip' in rule['refs'].get('srcs', set()) \
            and '00-turnip-defaults.conf' in group['refs'].get('srcs', set()) \
            and '$(locations :files_drirc_turnip)' in rule['text']:
        ok('driconf_static.h is built with 00-turnip-defaults.conf')
    else:
        fail('driconf_static.h is not built with 00-turnip-defaults.conf (postprocess.py)')

    print('check-output: %s' % ('passed' if not bad else '%d checks failed' % len(bad)))
    return 1 if bad else 0


if __name__ == '__main__':
    sys.exit(main())
