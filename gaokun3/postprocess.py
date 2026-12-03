#!/usr/bin/env python3
"""Post-process the Android.bp files that meson2hermetic generated.

Usage: python3 gaokun3/postprocess.py <mesa directory>   (idempotent)

1. Limit vulkan.freedreno to 64-bit. The generator writes compile_multilib for target.android only when a
target exists in every configuration (ANDROID_MULTILIB in
mesonbuild/convert/build_systems/soong/state.py is only set outside the
conditional branches). vulkan.freedreno exists in a single configuration
(gaokun_turnip) and on a single platform (android_arm64), so it gets no
compile_multilib, and its 32-bit arm variant falls to the default branch
of the select(): an empty .so without sources, installed as
/vendor/lib/hw/vulkan.freedreno.so. libvulkan in 32-bit processes would
dlopen it and fail to find HAL_MODULE_INFO_SYM. (A 32-bit Turnip would
need an android_arm platform in the configuration.)

2. Build the static driconf table with 00-turnip-defaults.conf. The
driver configuration files (files_drirc in src/util/meson.build) differ
between the configurations and sit in different directories, and Soong
filegroups cannot be selected per platform, so the generator keeps the
files_drirc of one configuration (lavapipe's) and drops Turnip's. Without
this, Turnip on Android loses its application workarounds. Add a
filegroup for it in src/freedreno/vulkan and have the driconf_static.h
genrule read it too.

Fix new problems in the generator or in the configuration if possible,
rather than here.
"""
import os
import re
import sys

MODULE = 'vulkan.freedreno'
BP = 'src/freedreno/vulkan/Android.bp'
LINE = '            compile_multilib: "64",\n'
DRIRC_GROUP = 'files_drirc_turnip'
DRIRC_CONF = '00-turnip-defaults.conf'
STATIC_BP = 'src/util/Android.bp'
STATIC_RULE = 'driconf_static.h'


def module_span(text, name, mtype='cc_library_shared'):
    m = re.search(r'^%s \{\n    name: "%s",\n' % (mtype, re.escape(name)), text, re.M)
    if not m:
        return None
    end = text.find('\n}\n', m.start())
    if end < 0:
        return None
    return m.start(), end + 1          # includes the '\n', not the closing brace


def add_turnip_drirc(mesa):
    path = os.path.join(mesa, BP)
    text = open(path).read()
    if 'name: "%s",' % DRIRC_GROUP in text:
        print('  %s already defined' % DRIRC_GROUP)
    else:
        text = (text.rstrip('\n') + '\n\nfilegroup {\n    name: "%s",\n    srcs: [\n'
                '        "%s",\n    ],\n}\n' % (DRIRC_GROUP, DRIRC_CONF))
        open(path, 'w').write(text)
        print('  + filegroup %s in %s' % (DRIRC_GROUP, BP))

    path = os.path.join(mesa, STATIC_BP)
    text = open(path).read()
    span = module_span(text, STATIC_RULE, 'genrule')
    if not span:
        sys.exit('error: no genrule "%s" in %s' % (STATIC_RULE, STATIC_BP))
    a, b = span
    body = text[a:b]
    if ':%s' % DRIRC_GROUP in body:
        print('  %s already reads %s' % (STATIC_RULE, DRIRC_GROUP))
        return
    src = '        ":files_drirc",\n'
    cmd = '$(location :files_drirc)'
    if body.count(src) != 1 or body.count(cmd) != 1:
        sys.exit('error: unexpected srcs or cmd in genrule "%s" (%s)' % (STATIC_RULE, STATIC_BP))
    body = body.replace(src, src + '        ":%s",\n' % DRIRC_GROUP)
    body = body.replace(cmd, '$(locations :files_drirc) $(locations :%s)' % DRIRC_GROUP)
    open(path, 'w').write(text[:a] + body + text[b:])
    print('  + %s: reads %s' % (STATIC_RULE, DRIRC_GROUP))


def main():
    if len(sys.argv) != 2:
        sys.exit(__doc__.split('\n\n')[1])
    path = os.path.join(sys.argv[1], BP)
    if not os.path.isfile(path):
        sys.exit('error: %s not found (no Turnip output? check the gaokun_turnip configuration)' % path)
    add_turnip_drirc(sys.argv[1])
    text = open(path).read()
    span = module_span(text, MODULE)
    if not span:
        sys.exit('error: no cc_library_shared "%s" in %s' % (MODULE, BP))
    a, b = span
    body = text[a:b]
    if 'compile_multilib: "64"' in body:
        print('  %s already has compile_multilib: "64"' % MODULE)
        return
    anchor = '    target: {\n        android: {\n'
    if anchor in body:
        body = body.replace(anchor, anchor + LINE, 1)
    else:
        body += '    target: {\n        android: {\n' + LINE + '        },\n    },\n'
    open(path, 'w').write(text[:a] + body + text[b:])
    print('  %s: set target.android.compile_multilib = "64"' % MODULE)


if __name__ == '__main__':
    main()
