#!/bin/bash
set -eo pipefail

framework=.runtime/Python.xcframework
source "$PROJECT_DIR/$framework/build/utils.sh"

# The support package stores native extension modules separately for each architecture.
read -r -a architectures <<< "$ARCHS"
ARCHS="${architectures[0]}" install_stdlib "$framework"
stdlib="$CODESIGNING_FOLDER_PATH/python/lib/python3.13"
rm -rf "$stdlib/test"
if [[ ${#architectures[@]} -gt 1 ]]; then
    other="$PROJECT_DIR/$framework/$SLICE_FOLDER/lib-${architectures[1]}/python3.13"
    cp "$other"/_sysconfigdata_*.py "$stdlib/"
    for module in "$stdlib"/lib-dynload/*.so; do
        xcrun lipo -create "$module" "$other/lib-dynload/${module##*/}" -output "$module"
    done
fi

(
    cd "$CODESIGNING_FOLDER_PATH"
    CODESIGNING_FOLDER_PATH=.
    EXPANDED_CODE_SIGN_IDENTITY="${EXPANDED_CODE_SIGN_IDENTITY:--}"
    process_dylibs "$framework" python/lib/python3.13/lib-dynload
)

app="$CODESIGNING_FOLDER_PATH/python/app"
repo="$PROJECT_DIR/../.."
mkdir -p "$app/core"
cp "$PROJECT_DIR/.runtime/cacert.pem" "$CODESIGNING_FOLDER_PATH/python/"
cp "$PROJECT_DIR/StudyCompanion/ios_backend.py" "$PROJECT_DIR/StudyCompanion/ios_console.py" \
    "$PROJECT_DIR/StudyCompanion/ios_sign.py" "$PROJECT_DIR/StudyCompanion/ios_live.py" \
    "$repo/mobile/android_study_data.py" "$repo/mobile/android_bridge.py" "$app/"
rsync -a --delete --exclude '__pycache__/' --exclude '*.pyc' "$repo/core/" "$app/core/"
