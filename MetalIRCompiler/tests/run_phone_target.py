"""Check that the macOS plugin converts for the phone's targets (MELONX_METAL_IR_TARGET, MELONX_SIM_IOS_VERSION).

A Mac run stands in for the phone, so by default the macOS plugin must emit what the phone's plugin emits: AIR 2.6 /
MSL 3.1 libraries for an iOS 17.0 target, and the iOS 18.0 retry for a shader the converter rejects for iOS 17 only
when the simulated phone runs iOS 18+. MELONX_METAL_IR_TARGET=macos keeps the former macOS 26.0 target. Each stage
is converted, its metallib is read back (target triple and the AIR/MSL versions of its function entry) and loaded on
this Mac's device. Metal device work: run it through the Debug Tool queue.
"""
import argparse
import json
import os
from pathlib import Path
import re
import struct
import subprocess


SHADERS = {'vertex': ('vertex.vert', 0), 'fragment': ('fragment.frag', 4), 'coherent': ('coherent.comp', 5)}
PHONE = dict(triple='ios17.0', air=(2, 6), msl=(3, 1))
PHONE_IOS18 = dict(triple='ios18.0', air=(2, 7), msl=(3, 2))
MACOS = dict(triple='macosx26.0', air=(2, 8), msl=(4, 0))
# (name, environment, identity suffix, expected result per shader; None = the converter must reject it)
CASES = [
    ('phone-default', {}, '+target=ios17.0,ios18.0-retry',
     dict(vertex=PHONE, fragment=PHONE, coherent=PHONE_IOS18)),
    ('phone-ios26', {'MELONX_SIM_IOS_VERSION': '26.6.1'}, '+target=ios17.0,ios18.0-retry',
     dict(vertex=PHONE, fragment=PHONE, coherent=PHONE_IOS18)),
    ('phone-ios17', {'MELONX_SIM_IOS_VERSION': '17.5'}, '+target=ios17.0',
     dict(vertex=PHONE, fragment=PHONE, coherent=None)),
    ('macos', {'MELONX_METAL_IR_TARGET': 'macos'}, '+target=macos26.0',
     dict(vertex=MACOS, fragment=MACOS, coherent=MACOS)),
]


PLATFORMS = {1: 'macosx', 2: 'ios'}


def read_metallib(path):
    """The deployment target in the header ('ios17.0') and the (AIR, MSL) versions of each function entry."""
    data = path.read_bytes()
    if data[:4] != b'MTLB':
        return [], []
    # MTLB, u16 target flags, u16 file version major/minor, u8 file type, u8 platform (high bit set: 1 macOS,
    # 2 iOS), u16 platform version major/minor.
    platform, major, minor = data[11], *struct.unpack_from('<2H', data, 12)
    triples = [f'{PLATFORMS.get(platform & 0x7f, f"platform{platform & 0x7f}")}{major}.{minor}'] if platform & 0x80 else []
    versions = []
    for match in re.finditer(rb'VERS', data):
        size, air_major, air_minor, msl_major, msl_minor = struct.unpack_from('<H4H', data, match.end())
        if size == 8:
            versions.append(((air_major, air_minor), (msl_major, msl_minor)))
    return triples, sorted(set(versions))


def check(name, shader, expected, probe):
    if expected is None:
        if probe.get('compiled'):
            return [f'{name}/{shader}: converted, but the phone would reject it']
        return [] if 'iOS 18' in probe.get('error', '') else [f'{name}/{shader}: rejected for another reason']
    problems = []
    if not probe.get('compiled'):
        return [f'{name}/{shader}: not converted: {probe.get("error")}']
    if not (probe.get('loaded') and probe.get('function')):
        problems.append(f'{name}/{shader}: Metal did not load it: {probe.get("loadError")}')
    triples = probe['triples']
    if triples != [expected['triple']]:
        problems.append(f'{name}/{shader}: target {triples}, expected {expected["triple"]}')
    if 'air' in expected and probe['versions'] != [(expected['air'], expected['msl'])]:
        problems.append(f'{name}/{shader}: versions {probe["versions"]}, expected AIR {expected["air"]} MSL {expected["msl"]}')
    return problems


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--plugin', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--cxx', default='clang++')
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    plugin = args.plugin.resolve(strict=True)
    args.output.mkdir(parents=True, exist_ok=False)
    probe = args.output / 'phone_target_probe'
    subprocess.run([args.cxx, '-std=c++17', '-O2', '-fobjc-arc', '-I' + str(root.parent / 'MoltenVK/MoltenVK/GPUObjects'),
                    str(root / 'tests/phone_target_probe.mm'), '-framework', 'Metal', '-framework', 'Foundation',
                    '-o', str(probe)], check=True)
    spirv = {}
    for shader, (source, _) in SHADERS.items():
        spirv[shader] = args.output / f'{shader}.spv'
        subprocess.run(['glslangValidator', '-V', '--target-env', 'vulkan1.1', str(root / 'tests/phone_target' / source),
                        '-o', str(spirv[shader])], check=True, capture_output=True)
    base = {k: v for k, v in os.environ.items() if k not in ('MELONX_METAL_IR_TARGET', 'MELONX_SIM_IOS_VERSION')}
    results, problems = [], []
    for name, environment, identity, expected in CASES:
        for shader, (_, stage) in SHADERS.items():
            metallib = args.output / f'{name}-{shader}.metallib'
            run = subprocess.run([str(probe), str(plugin), str(spirv[shader]), str(stage), str(metallib)],
                                 env=dict(base, **environment), capture_output=True, text=True)
            line = next((l for l in reversed(run.stdout.splitlines()) if l.startswith('{')), None)
            result = json.loads(line) if line else {'error': run.stderr[-500:]}
            result.update(case=name, shader=shader, returncode=run.returncode,
                          retried='iOS 18 target retry' in run.stderr)
            if result.get('compiled'):
                result['triples'], result['versions'] = read_metallib(metallib)
            print(json.dumps(result))
            results.append(result)
            if run.returncode != 0:
                problems.append(f'{name}/{shader}: probe exited {run.returncode}')
                continue
            if not result.get('identity', '').endswith(identity):
                problems.append(f'{name}: identity {result.get("identity")!r}, expected suffix {identity}')
            problems += check(name, shader, expected[shader], result)
    summary = dict(passed=not problems, problems=problems, plugin=str(plugin), cases=results)
    (args.output / 'summary.json').write_text(json.dumps(summary, indent=2) + '\n')
    print(json.dumps(dict(passed=not problems, problems=problems)))
    raise SystemExit(0 if not problems else 1)


if __name__ == '__main__':
    main()
