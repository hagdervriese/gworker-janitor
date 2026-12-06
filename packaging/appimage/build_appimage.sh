#!/usr/bin/env bash
# ==============================================================================
# Build standalone gworker-janitor-<version>-x86_64.AppImage + SHA256SUMS
# ==============================================================================
# Bundles a relocatable Python 3.12 runtime + PySide6-Essentials (trimmed to
# QtCore/QtGui/QtWidgets) + gworker-janitor without polluting host LD_LIBRARY_PATH,
# so host tools (`pacman`, `snapper`, `btrfs`, `docker`, `agy`, `konsole`) always
# use the host workstation's libraries cleanly.
# ==============================================================================
set -Eeuo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
VERSION="${1:-$(python3 -c "import tomllib, pathlib; print(tomllib.loads(pathlib.Path('${ROOT_DIR}/pyproject.toml').read_text())['project']['version'])")}"
ARCH="x86_64"

WORK_DIR="${ROOT_DIR}/packaging/appimage/work"
APPDIR="${WORK_DIR}/AppDir"
OUT_DIR="${ROOT_DIR}/dist"
APPIMAGE_NAME="gworker-janitor-${VERSION}-${ARCH}.AppImage"

rm -rf "${WORK_DIR}"
mkdir -p "${APPDIR}/usr/bin" "${APPDIR}/usr/share/applications" "${APPDIR}/usr/share/icons/hicolor/scalable/apps" "${OUT_DIR}"

echo "==> Building ${APPIMAGE_NAME}..."

# 1. Provision a relocatable Python 3.12 environment using `uv`
if ! command -v uv >/dev/null 2>&1; then
    echo "[ERR] 'uv' is required to build the standalone Python AppImage." >&2
    exit 1
fi

PYTHON_INSTALL_DIR="${WORK_DIR}/py-install"
UV_PYTHON_INSTALL_DIR="${PYTHON_INSTALL_DIR}" uv python install 3.12
PY_HOME="$(find "${PYTHON_INSTALL_DIR}" -maxdepth 1 -type d -name 'cpython-3.12*' | head -n1)"
cp -a "${PY_HOME}" "${APPDIR}/usr/python"

# 2. Install gworker-janitor + PySide6-Essentials directly into the bundled Python
rm -f "${APPDIR}/usr/python/lib/python3.12/EXTERNALLY-MANAGED"
uv pip install --python "${APPDIR}/usr/python/bin/python3" --break-system-packages --no-cache "${ROOT_DIR}[gui]"

# 3. Trim unused Qt6 modules & debug symbols to keep the AppImage lean
SITE_PKGS="$("${APPDIR}/usr/python/bin/python3" -c 'import sysconfig; print(sysconfig.get_path("purelib"))')"
PYSIDE_DIR="${SITE_PKGS}/PySide6"
if [[ -d "${PYSIDE_DIR}" ]]; then
    echo "==> Trimming unused PySide6 modules..."
    for unused in \
        Qt3D* QtBluetooth* QtCharts* QtDataVisualization* QtDesigner* \
        QtHelp* QtHttpServer* QtLocation* QtMultimedia* QtNetworkAuth* \
        QtNfc* QtOpenGL* QtPdf* QtPositioning* QtPrintSupport* QtQml* \
        QtQuick* QtRemoteObjects* QtScxml* QtSensors* QtSerialBus* \
        QtSerialPort* QtSpatialAudio* QtSql* QtStateMachine* QtTest* \
        QtTextToSpeech* QtUiTools* QtWebChannel* QtWebEngine* \
        QtWebSockets* QtXml*; do
        rm -rf "${PYSIDE_DIR}"/${unused} \
               "${PYSIDE_DIR}/Qt/lib/libQt6"${unused#Qt}* \
               "${PYSIDE_DIR}/Qt/qml" \
               "${PYSIDE_DIR}/Qt/translations" \
               "${PYSIDE_DIR}/examples" \
               "${PYSIDE_DIR}/include" \
               "${PYSIDE_DIR}/typesystems" 2>/dev/null || true
    done
    find "${APPDIR}/usr/python" -type d -name "__pycache__" -exec rm -rf {} + 2>/dev/null || true
    find "${APPDIR}/usr/python" -type d -name "tests" -exec rm -rf {} + 2>/dev/null || true
fi

# 4. Install icon (SVG + 256x256 PNG for .DirIcon compliance), desktop file, and AppRun
cp "${ROOT_DIR}/packaging/appimage/gworker-janitor.svg" "${APPDIR}/usr/share/icons/hicolor/scalable/apps/gworker-janitor.svg"
cp "${ROOT_DIR}/packaging/appimage/gworker-janitor.svg" "${SITE_PKGS}/gworker_janitor/gui/gworker-janitor.svg"

QT_QPA_PLATFORM=offscreen "${APPDIR}/usr/python/bin/python3" -c "
import sys
from PySide6.QtGui import QGuiApplication, QIcon
app = QGuiApplication(sys.argv)
pm = QIcon('${ROOT_DIR}/packaging/appimage/gworker-janitor.svg').pixmap(256, 256)
assert not pm.isNull(), 'Failed to rasterize SVG icon'
pm.save('${APPDIR}/gworker-janitor.png', 'PNG')
"
mkdir -p "${APPDIR}/usr/share/icons/hicolor/256x256/apps"
cp "${APPDIR}/gworker-janitor.png" "${APPDIR}/usr/share/icons/hicolor/256x256/apps/gworker-janitor.png"
ln -sf gworker-janitor.png "${APPDIR}/.DirIcon"

cp "${ROOT_DIR}/packaging/appimage/gworker-janitor.desktop" "${APPDIR}/gworker-janitor.desktop"
cp "${ROOT_DIR}/packaging/appimage/gworker-janitor.desktop" "${APPDIR}/usr/share/applications/gworker-janitor.desktop"

cat > "${APPDIR}/AppRun" <<'EOF'
#!/usr/bin/env bash
set -e
HERE="$(dirname "$(readlink -f "${0}")")"
export PYTHONHOME="${HERE}/usr/python"
export PYTHONDONTWRITEBYTECODE=1
# Keep host PATH intact and ensure ~/.local/bin (for `agy`) is included
case ":${PATH}:" in
    *":${HOME}/.local/bin:"*) ;;
    *) export PATH="${HOME}/.local/bin:${PATH}" ;;
esac
exec "${HERE}/usr/python/bin/python3" -m gworker_janitor "$@"
EOF
chmod +x "${APPDIR}/AppRun"

# 5. Fetch appimagetool if not already available
APPIMAGETOOL="${WORK_DIR}/appimagetool-${ARCH}.AppImage"
if command -v appimagetool >/dev/null 2>&1; then
    APPIMAGETOOL="$(command -v appimagetool)"
else
    curl -fsSL \
        "https://github.com/AppImage/appimagetool/releases/download/continuous/appimagetool-${ARCH}.AppImage" \
        -o "${APPIMAGETOOL}"
    chmod +x "${APPIMAGETOOL}"
fi

# 6. Build AppImage into a temp path and atomically replace destination (avoids ETXTBSY if open)
export ARCH="${ARCH}"
export APPIMAGE_EXTRACT_AND_RUN=1
TMP_APPIMAGE="${WORK_DIR}/${APPIMAGE_NAME}"
"${APPIMAGETOOL}" "${APPDIR}" "${TMP_APPIMAGE}"
mv -f "${TMP_APPIMAGE}" "${OUT_DIR}/${APPIMAGE_NAME}"

(
    cd "${OUT_DIR}"
    sha256sum "${APPIMAGE_NAME}" > SHA256SUMS
)

echo "==> Built: ${OUT_DIR}/${APPIMAGE_NAME}"
cat "${OUT_DIR}/SHA256SUMS"
