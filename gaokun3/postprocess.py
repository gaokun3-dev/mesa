#!/usr/bin/env python3
"""Limit vulkan.freedreno to 64-bit, after meson2hermetic.

Usage: python3 gaokun3/postprocess.py <mesa directory>   (idempotent)

The generator writes compile_multilib for target.android only when a
target exists in every configuration (ANDROID_MULTILIB in
mesonbuild/convert/build_systems/soong/state.py is only set outside the
conditional branches). vulkan.freedreno exists in a single configuration
(gaokun_turnip) and on a single platform (android_arm64), so it gets no
compile_multilib, and its 32-bit arm variant falls to the default branch
of the select(): an empty .so without sources, installed as
/vendor/lib/hw/vulkan.freedreno.so. libvulkan in 32-bit processes would
dlopen it and fail to find HAL_MODULE_INFO_SYM. (A 32-bit Turnip would
need an android_arm platform in the configuration.)

This is the only post-processing step. Fix new problems in the generator
or in the configuration if possible, rather than here.
"""
import os
import re
import sys

MODULE = 'vulkan.freedreno'
BP = 'src/freedreno/vulkan/Android.bp'
LINE = '            compile_multilib: "64",\n'


def module_span(text, name):
    m = re.search(r'^cc_library_shared \{\n    name: "%s",\n' % re.escape(name), text, re.M)
    if not m:
        return None
    end = text.find('\n}\n', m.start())
    if end < 0:
        return None
    return m.start(), end + 1          # includes the '\n', not the closing brace


def main():
    if len(sys.argv) != 2:
        sys.exit(__doc__.split('\n\n')[1])
    path = os.path.join(sys.argv[1], BP)
    if not os.path.isfile(path):
        sys.exit('error: %s not found (no Turnip output? check the gaokun_turnip configuration)' % path)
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
