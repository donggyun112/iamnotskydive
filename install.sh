#!/bin/sh
# Puts the released app into Applications and opens it:
#   curl -fsSL https://raw.githubusercontent.com/donggyun112/iamnotskydive/main/install.sh | sh
# Apple has not checked the app, and macOS does not warn of that when curl fetches it. What arrives must be the very file
# named here, or nothing is installed.
set -eu
version=0.2.0
sum=ba1fa17fc81395a9ff6ba2a6ec828dd32a29a90a624d9faf7830d1832b3caaae
name='I Am Not Skydive'

fail() {
    echo "$1" >&2
    exit 1
}

main() {
    [ "$(uname -s)" = Darwin ] && [ "$(sysctl -n hw.optional.arm64 2>/dev/null)" = 1 ] || fail 'This needs a Mac with Apple silicon.'
    [ "$(sw_vers -productVersion | cut -d. -f1)" -ge 15 ] || fail 'This needs macOS 15 or later.'
    ! pgrep -qf "/$name.app/Contents/MacOS/" || fail "Quit $name first, then run this again."
    to=/Applications
    [ -w "$to" ] || { to="$HOME/Applications"; mkdir -p "$to"; }

    new=$(mktemp -d)
    trap 'rm -rf "$new"' EXIT
    echo "Fetching $name $version (60 MB)"
    curl -fL --proto '=https' --proto-redir '=https' --progress-bar -o "$new/app.zip" \
        "https://github.com/donggyun112/iamnotskydive/releases/download/v$version/I-Am-Not-Skydive.zip"
    echo "$sum  $new/app.zip" | shasum -a 256 -c - >/dev/null 2>&1 || fail 'This is not the file that was released. Nothing was installed.'
    ditto -x -k "$new/app.zip" "$new"
    codesign --verify --deep --strict "$new/$name.app" || fail 'The app is damaged. Nothing was installed.'
    rm -rf "${to:?}/$name.app"
    ditto "$new/$name.app" "$to/$name.app"
    echo "It is in $to. Choose in its settings what does the work."
    open "$to/$name.app"
}

main  # at the end, so that half of this file does nothing
