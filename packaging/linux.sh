#!/bin/sh
# Rouge.AppImage, one file for every Linux on a 64-bit PC.   Run on the oldest Linux it should work on:  sh packaging/linux.sh
set -eu
cd "$(dirname "$0")/.."
python -m pip install --quiet -r requirements.txt
rm -rf build/AppDir dist
python -m PyInstaller --noconfirm --log-level WARN Rouge.spec

get() {     # address, file, SHA-256
    curl -sSfL --retry 3 -o "$2" "$1" && echo "$3  $2" | sha256sum -c - && chmod +x "$2"
}
get https://github.com/AppImage/appimagetool/releases/download/1.9.1/appimagetool-x86_64.AppImage build/appimagetool \
    ed4ce84f0d9caff66f50bcca6ff6f35aae54ce8135408b3fa33abfc3cb384eb0
get https://github.com/AppImage/type2-runtime/releases/download/20251108/runtime-x86_64 build/runtime \
    2fca8b443c92510f1483a883f60061ad09b46b978b2631c807cd873a47ec260d

mkdir -p build/AppDir
cp -R dist/Rouge build/AppDir/app
cp packaging/rouge.desktop build/AppDir/
cp icons/rouge_512.png build/AppDir/rouge.png
printf '#!/bin/sh\nexec "${APPDIR:-$(dirname "$(readlink -f "$0")")}/app/Rouge" "$@"\n' > build/AppDir/AppRun
chmod +x build/AppDir/AppRun
ARCH=x86_64 build/appimagetool --appimage-extract-and-run --no-appstream --runtime-file build/runtime build/AppDir dist/Rouge.AppImage
