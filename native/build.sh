#!/bin/sh
# Builds the library engine/desktop.py uses to reach Mac apps. Needs git, Rust (rustup.rs) and Xcode's command line tools.
# The input code is Cua's (github.com/trycua/cua, MIT), at one fixed commit. cua.patch changes three things:
# each mouse event is sent once instead of twice, floating windows are accepted besides ordinary ones, and a press can be
# the second of a double click.
set -eu
cd "$(dirname "$0")"
commit=bacca039e5c963da7bdaaa1ab12f1a87cfdd1058
if [ "$(git -C cua log -1 --format=%H 2>/dev/null)" != "$commit" ] || ! git -C cua diff | cmp -s - cua.patch; then
    rm -rf cua
    git init -q cua
    git -C cua sparse-checkout set libs/cua-driver/rust
    git -C cua fetch -q --depth 1 --filter=blob:none https://github.com/trycua/cua "$commit"
    git -C cua checkout -q FETCH_HEAD
    git -C cua apply ../cua.patch
fi
cargo build --release --locked --config "build.rustflags=['--remap-path-prefix=$HOME=~']"  # nobody's home folder in it
# Writes down speech for the microphone button. Older versions of macOS cannot, and the button then starts their dictation.
swiftc -O -swift-version 5 -target "$(uname -m)-apple-macos26.0" listen.swift -o target/release/listen || echo 'Without voice: this needs macOS 26 and its command line tools.'
