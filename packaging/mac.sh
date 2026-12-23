#!/bin/sh
# Rouge.app and Rouge.dmg for both kinds of Mac.   Run on a Mac with the Python from python.org:  sh packaging/mac.sh
set -eu
cd "$(dirname "$0")/.."
python -m pip install --quiet -r requirements.txt 'delocate==0.12.*' dmgbuild     # 0.13 can't join wheels with Xcode 27 (delocate issue 279)

# Pillow comes in two halves, one per kind of Mac: join them, so that one app runs on both
rm -rf build/pillow dist && mkdir -p build/pillow
version=$(python -c "import PIL; print(PIL.__version__)")
for kind in macosx_11_0_arm64 macosx_10_15_x86_64; do
    python -m pip download --quiet --no-deps --only-binary :all: --platform $kind -d build/pillow "pillow==$version"
done
delocate-merge build/pillow/*arm64.whl build/pillow/*x86_64.whl -w build/pillow/both
python -m pip install --quiet --force-reinstall --no-deps build/pillow/both/*.whl

python -m PyInstaller --noconfirm --log-level WARN Rouge.spec
codesign --verify --deep --strict dist/Rouge.app
lipo dist/Rouge.app/Contents/MacOS/Rouge -verify_arch arm64 x86_64
# nothing in it may be for one kind only
find dist/Rouge.app -type f \( -name '*.so' -o -name '*.dylib' -o -name Python \) | while read -r f; do
    lipo "$f" -verify_arch arm64 x86_64 || { echo "only for one kind of Mac: $f"; exit 1; }
done
dmgbuild -s packaging/dmg.py Rouge dist/Rouge.dmg
