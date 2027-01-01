# Makes "build/I Am Not Skydive.app" for this kind of Mac, with Python and all it needs inside. After native/build.sh:
#   pip install pyinstaller && pyinstaller --noconfirm --distpath build app.spec
# It is signed for this Mac only. Without the certificate of native/certificate.sh, macOS takes each new build for another
# app, and its permissions must be given again.
import ctypes
import subprocess
import sys
import tomllib
from importlib import metadata
from pathlib import Path

import Quartz
from AppKit import NSBitmapImageRep

NAME = 'I Am Not Skydive'
ROOT = Path(SPECPATH)
NATIVE = 'native/target/release'
CERTIFICATE = 'I Am Not Skydive (this Mac)'  # native/certificate.sh makes it


def icon():
    """The ring of a press and the engine's pointer, as in the menu bar (mark in engine/bar.py)."""
    q, space = Quartz, Quartz.CGColorSpaceCreateWithName(Quartz.kCGColorSpaceSRGB)
    c = q.CGBitmapContextCreate(None, 1024, 1024, 8, 0, space, q.kCGImageAlphaPremultipliedLast)
    q.CGContextTranslateCTM(c, 0, 1024)
    q.CGContextScaleCTM(c, 1, -1)
    q.CGContextSaveGState(c)
    q.CGContextAddPath(c, q.CGPathCreateWithRoundedRect(((100, 100), (824, 824)), 186, 186, None))
    q.CGContextClip(c)
    ground = q.CGGradientCreateWithColors(space, [q.CGColorCreateSRGB(.16, .16, .29, 1), q.CGColorCreateSRGB(.02, .01, .13, 1)], None)
    q.CGContextDrawLinearGradient(c, ground, (512, 100), (512, 924), 0)
    q.CGContextRestoreGState(c)
    pointer = q.CGPathCreateMutable()
    q.CGPathAddLines(pointer, None, [(472, 449), (737, 555), (629, 625), (565, 735)], 4)
    q.CGPathCloseSubpath(pointer)
    q.CGContextSetLineJoin(c, q.kCGLineJoinRound)
    q.CGContextBeginTransparencyLayer(c, None)
    q.CGContextSetRGBStrokeColor(c, 1, 1, 1, 1)
    q.CGContextSetLineWidth(c, 45)
    q.CGContextStrokeEllipseInRect(c, ((296, 262), (368, 368)))
    q.CGContextSetBlendMode(c, q.kCGBlendModeClear)  # the ring is open where the pointer is
    q.CGContextSetLineWidth(c, 92)
    q.CGContextAddPath(c, pointer)
    q.CGContextDrawPath(c, q.kCGPathFillStroke)
    q.CGContextEndTransparencyLayer(c)
    q.CGContextSetRGBFillColor(c, 1, .16, .52, 1)
    q.CGContextSetRGBStrokeColor(c, 1, .16, .52, 1)
    q.CGContextSetLineWidth(c, 40)
    q.CGContextAddPath(c, pointer)
    q.CGContextDrawPath(c, q.kCGPathFillStroke)

    folder = ROOT/'build/icon.iconset'
    folder.mkdir(parents=True, exist_ok=True)
    whole = folder/'icon_512x512@2x.png'
    whole.write_bytes(bytes(NSBitmapImageRep.alloc().initWithCGImage_(q.CGBitmapContextCreateImage(c)).representationUsingType_properties_(4, None)))
    for size in (16, 32, 128, 256, 512):
        for scale in (1, 2):
            if size*scale < 1024:
                subprocess.run(['sips', '-z', str(size*scale), str(size*scale), whole, '--out',
                                folder/f'icon_{size}x{size}{"@2x" if scale == 2 else ""}.png'], check=True, stdout=subprocess.DEVNULL)
    subprocess.run(['iconutil', '-c', 'icns', folder], check=True)
    return str(folder.with_suffix('.icns'))


def licenses():
    """Of everything in the app: Python and its packages, Cua, and the crates it is built with."""
    crates = tomllib.loads((ROOT/'native/Cargo.lock').read_text())['package']
    folders = {f'{c["name"]}-{c["version"]}': Path.home()/'.cargo/registry/src' for c in crates}
    found = [(str(ROOT/'native/cua/LICENSE.md'), 'licenses/cua')]
    found += [(str(f), f'licenses/{name}') for name, folder in folders.items() for f in folder.glob(f'*/{name}/*')
              if f.is_file() and f.name.upper().startswith(('LICEN', 'COPYING', 'NOTICE'))]
    for package in metadata.distributions():
        found += [(str(package.locate_file(f)), f'licenses/{package.name}') for f in package.files or ()
                  if '.dist-info' in str(f) and f.name.upper().startswith(('LICEN', 'COPYING', 'NOTICE', 'AUTHORS'))]
    python = Path(sys.base_prefix)/f'lib/python{sys.version_info.major}.{sys.version_info.minor}/LICENSE.txt'
    return found+[(str(python), 'licenses/python')]*python.is_file()


found = Analysis(
    ['launch_mac.py'], pathex=[str(ROOT)],
    binaries=[(f'{NATIVE}/libcuabridge.dylib', NATIVE)]+[(f'{NATIVE}/listen', NATIVE)]*(ROOT/NATIVE/'listen').is_file(),
    datas=[(f'engine/*.{kind}', 'engine') for kind in ('txt', 'html')]+licenses())
for kind in ('binaries', 'datas'):  # the browser driver of Playwright is large and only its errors are used here
    setattr(found, kind, [x for x in getattr(found, kind) if 'playwright/driver' not in x[0]])
program = EXE(PYZ(found.pure), found.scripts, exclude_binaries=True, name=NAME, console=False)
BUNDLE(
    COLLECT(program, found.binaries, found.datas, name=NAME), name=NAME+'.app', icon=icon(),
    bundle_identifier='io.github.iamnotskydive', version=tomllib.loads((ROOT/'pyproject.toml').read_text())['project']['version'],
    info_plist=dict(
        LSUIElement=True,  # the field asks for a Dock icon (engine/bar.py), the work it starts must not have a second one
        LSMinimumSystemVersion='15.0',  # OpenCV needs it. Homebrew's Python runs only on the macOS it was made for
        NSMicrophoneUsageDescription='It writes down what you say after you press the microphone.',
        NSSpeechRecognitionUsageDescription='It writes down what you say after you press the microphone.'))

# PyInstaller takes away where the bridge finds the Swift of macOS. Its debug symbols name the home folder. A change ends the
# signature, so sign again.
app = Path(DISTPATH)/f'{NAME}.app'
bridge = app/'Contents/Frameworks'/NATIVE/'libcuabridge.dylib'
subprocess.run(['strip', '-S', '-x', bridge], check=True)
subprocess.run(['install_name_tool', '-add_rpath', '/usr/lib/swift', bridge], check=True)
known = subprocess.run(['security', 'find-identity', '-p', 'codesigning'], check=True, capture_output=True, text=True).stdout
for part, by in ((bridge, '-'), (app, CERTIFICATE if f'"{CERTIFICATE}"' in known else '-')):
    subprocess.run(['codesign', '--force', '--sign', by, part], check=True)
ctypes.CDLL(str(bridge))  # no app without it
