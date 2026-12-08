#!/usr/bin/env bash
# Run inside the CI container with /dev/kvm and the runner's SDK mounted.
set -euo pipefail

export ANDROID_USER_HOME=/tmp/httpdirs-android
export ANDROID_AVD_HOME="$ANDROID_USER_HOME/avd"
export PATH="$ANDROID_HOME/platform-tools:$ANDROID_HOME/emulator:$PATH"
mkdir -p "$ANDROID_AVD_HOME" results
package=com.termux
image='system-images;android-35;default;x86_64'
avd=httpdirs-ci
printf 'no\n' | "$ANDROID_HOME/cmdline-tools/latest/bin/avdmanager" create avd \
    --name "$avd" --package "$image" --device pixel_6 --force
emulator -avd "$avd" -no-window -no-audio -no-boot-anim -no-snapshot \
    -no-metrics -accel auto -gpu swiftshader -memory 2048 -cores 2 \
    >results/emulator.log 2>&1 &
emulator_pid=$!
cleanup() {
    adb logcat -d -t 1000 >results/android-logcat.log 2>&1 || true
    adb exec-out screencap -p >results/android-screen.png 2>/dev/null || true
    adb emu kill >/dev/null 2>&1 || kill "$emulator_pid" 2>/dev/null || true
}
trap cleanup EXIT
# Software emulation (no KVM) boots far slower, so allow a longer wait.
if [[ -c /dev/kvm ]]; then boot_wait=150 boot_tries=90; else boot_wait=900 boot_tries=450; fi
timeout "$boot_wait" adb wait-for-device
for ((attempt=0; attempt<boot_tries; attempt++)); do
    if [[ $(adb shell getprop sys.boot_completed | tr -d '\r') == 1 ]]; then break; fi
    kill -0 "$emulator_pid"
    sleep 2
done
[[ $(adb shell getprop sys.boot_completed | tr -d '\r') == 1 ]]

# The upstream x86_64 debug variant permits run-as after Termux bootstraps.
termux_url='https://github.com/termux/termux-app/releases/download/v0.118.3/termux-app_v0.118.3%2Bgithub-debug_x86_64.apk'
curl --fail --silent --show-error --location --retry 3 "$termux_url" -o /tmp/termux.apk
adb install -g /tmp/termux.apk
adb shell input keyevent KEYCODE_WAKEUP
adb shell wm dismiss-keyguard
adb shell am start -W -n "$package/.app.TermuxActivity"
for ((attempt=0; attempt<90; attempt++)); do
    if adb shell run-as "$package" test -x files/usr/bin/bash; then break; fi
    sleep 2
done
adb shell run-as "$package" test -x files/usr/bin/bash
adb shell run-as "$package" mkdir -p files/home/httpdirs-test/wheels
python -m pip download --no-deps --only-binary=:all: 'click>=8,<9' -d /tmp/httpdirs-wheels
for wheel in dist/httpdirs-*.whl /tmp/httpdirs-wheels/click-*.whl; do
    filename=$(basename "$wheel")
    adb shell -T "run-as $package sh -c 'cat > files/home/httpdirs-test/wheels/$filename'" <"$wheel"
done
adb shell -T "run-as $package sh -c 'cat > files/home/httpdirs-test/smoke.sh'" < .github/ci/termux-smoke.sh
base=/data/data/$package/files
adb shell -T "run-as $package env HOME=$base/home PREFIX=$base/usr TMPDIR=$base/usr/tmp PATH=$base/usr/bin:/system/bin $base/usr/bin/bash $base/home/httpdirs-test/smoke.sh"
