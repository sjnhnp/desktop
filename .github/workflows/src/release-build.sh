#!/usr/bin/env bash

set -euo pipefail

cleanup_keys() {
  echo "Build finished, removing API keys"
  rm -rf ~/.zen-keys
}
trap cleanup_keys EXIT

if [ -z "${ZEN_CROSS_COMPILING:-}" ] && command -v apt-get &> /dev/null; then
  sudo apt-get -o Acquire::Retries=3 update
  sudo apt-get -o Acquire::Retries=3 install -y python3-launchpadlib xvfb libnvidia-egl-wayland1 mesa-utils libgl1-mesa-dri
fi

if ! test -n "${ZEN_CROSS_COMPILING:-}" && test "$(uname -s)" = "Linux"; then
  if test -d "$HOME/.mozbuild/clang/bin"; then
      export CC="$HOME/.mozbuild/clang/bin/clang"
      export CXX="$HOME/.mozbuild/clang/bin/clang++"
  else
      export CC=clang
      export CXX=clang++
  fi
fi

(
  umask 077
  mkdir -p ~/.zen-keys
  if [ -n "${ZEN_SAFEBROWSING_API_KEY:-}" ]; then
    printf '%s\n' "$ZEN_SAFEBROWSING_API_KEY" > ~/.zen-keys/safebrowsing.dat
  fi

  if [ -n "${ZEN_MOZILLA_API_KEY:-}" ]; then
    printf '%s\n' "$ZEN_MOZILLA_API_KEY" > ~/.zen-keys/mozilla.dat
  fi

  if [ -n "${ZEN_GOOGLE_LOCATION_SERVICE_API_KEY:-}" ]; then
    printf '%s\n' "$ZEN_GOOGLE_LOCATION_SERVICE_API_KEY" > ~/.zen-keys/google_location_service.dat
  fi

  if [ -n "${ZEN_GOOGLE_CALENDAR_API_KEY:-}" ]; then
    printf '%s\n' "$ZEN_GOOGLE_CALENDAR_API_KEY" > ~/.zen-keys/google_calendar.dat
  fi
)

if [ -f "$HOME/.cargo/env" ]; then
  # shellcheck source=/dev/null
  . "$HOME/.cargo/env"
fi

bash ./scripts/mar_sign.sh -i

ulimit -n 4096 || true

if command -v Xvfb &> /dev/null; then
  if [ -z "${ZEN_CROSS_COMPILING:-}" ]; then
    Xvfb :2 -nolisten tcp -noreset -screen 0 1024x768x24 &
    export LLVM_PROFDATA="$HOME/.mozbuild/clang/bin/llvm-profdata"
    export DISPLAY=:2
  fi
  export ZEN_RELEASE=1
  npm run build
else
  echo "Xvfb could not be found, running without it"
  echo "ASSUMING YOU ARE RUNNING THIS ON MACOS"

  export ZEN_RELEASE=1
  npm run build
fi
