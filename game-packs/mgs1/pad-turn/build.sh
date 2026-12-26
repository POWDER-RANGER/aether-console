#!/bin/sh
# Needs the 32-bit MinGW-w64 compiler (Ubuntu: gcc-mingw-w64-i686). Usage: build.sh [folder for the results]
set -e
cd "$(dirname "$0")"
out=${1:-build}
CC=${CC:-i686-w64-mingw32-gcc}
FLAGS="-O2 -Wall -Wextra -Wno-unused-parameter -Wno-cast-function-type -static-libgcc -s -Wl,--no-insert-timestamp"
mkdir -p "$out"
$CC $FLAGS -shared -Wl,--image-base,0x6B400000 -o "$out/dinput.dll" src/pad_turn.c src/pad_turn.def -ldxguid -luser32
$CC $FLAGS -shared -o "$out/dinput_next.dll" -Wl,--kill-at test/fake_pads.c -ldxguid
$CC $FLAGS -o "$out/fake_game.exe" test/fake_game.c -ldinput -ldxguid -luser32
