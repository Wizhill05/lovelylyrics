#!/usr/bin/env bash
# Renders the Tunnel theme's whole loop by itself: no internet, nobody watching, and never more than
# LIMIT_MB of files on disk. It can be stopped, or the machine switched off, at any moment; "start"
# goes on where it was.
#
#   tools/tunnel/render.sh start     begin or go on, in the background (it also outlives a logout)
#   tools/tunnel/render.sh status    how far it is, and when it will be done
#   tools/tunnel/render.sh stop      stop; at most the frame it was busy with is lost
#   tools/tunnel/render.sh encode    make tunnel.mp4 again from the kept copy (CRF=21 for a smaller one)
#   tools/tunnel/render.sh clean     throw this render away
#
# It renders at 1920x1080 with 128 samples, and stops sampling a pixel once its noise is under 0.015:
# about 15 s a frame on an RTX 4060 laptop, 8 hours for the loop. RES, SAMPLES and NOISE choose
# otherwise when a render begins (SAMPLES=52 NOISE=0.03 is the quick one: 6 s a frame, 3 hours), and
# HANDS=1 puts the driver's hands on the wheel (they are left out unless asked for); after
# that, "start" always goes on with what it began with.
#
# The frames are big (9 MB each, 17 GB in all), so it works in pieces: render up to BATCH frames, pack
# them into a nearly lossless video, check that, delete the frames, and go on. At the end the pieces
# become OUT/tunnel.mp4, next to the track.json and matte.png that belong to it. Copy those three to
# web/media/tunnel/ to use them; this script does not touch the app.
set -uo pipefail

here=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
root=$(cd "$here/../.." && pwd)
self=$here/$(basename "${BASH_SOURCE[0]}")
OUT=$(realpath -m "${OUT:-$root/tests/out/tunnel/full}")
CARS=$(realpath -m "${CARS:-$root/tests/out/tunnel/cars/garage}")
FRAMES=${FRAMES:-1920}          # the whole loop; fewer only to try the script out
BATCH=${BATCH:-100}
LIMIT_MB=${LIMIT_MB:-1400}
CRF=${CRF:-18}                  # of the final video
RES=${RES:-1920x1080}
SAMPLES=${SAMPLES:-128}
NOISE=${NOISE:-0.015}
HANDS=${HANDS:-0}                # 1: the driver's hands on the wheel
UNIT=${UNIT:-tunnel-render}
if [ -z "${BLENDER:-}" ]; then
    BLENDER=$root/tests/out/tunnel/bl/blender/blender
    [ -x "$BLENDER" ] || BLENDER=$(command -v blender || true)
fi
frame_mb=10                     # a little more than a frame takes (at 1920x1080)
guess=16                        # seconds a frame, before it has timed any
spare_mb=70                     # for the piece being packed, and the final video
tags=setparams=range=tv:colorspace=bt709:color_primaries=bt709:color_trc=bt709

say() { printf '%s  %s\n' "$(date '+%d %b %H:%M:%S')" "$*" | tee -a "$OUT/log.txt"; }
state() { printf '%s\n' "$*" > "$OUT/state.tmp" && mv "$OUT/state.tmp" "$OUT/state"; }
tell() { notify-send -a "Tunnel render" "$1" "${2:-}" 2>/dev/null || true; }
give_up() { say "GAVE UP: $*"; state "failed: $*"; tell "The tunnel render has stopped" "$*"; exit 1; }
running() { systemctl --user is-active --quiet "$UNIT"; }
used_mb() { du -sm "$OUT" | cut -f1; }
free_mb() { df -m --output=avail "$OUT" | tail -1 | tr -d ' '; }
frame() { printf '%s/frames/%04d.png' "$OUT" "$1"; }
pictures() { ffprobe -v error -count_packets -select_streams v:0 -show_entries stream=nb_read_packets -of csv=p=0 "$1" 2>/dev/null | tr -dc 0-9; }

# A whole frame: not one that was being written when somebody pulled the plug.
whole() { [ -f "$1" ] && [ "$(stat -c %s "$1")" -gt 2000000 ] && tail -c 8 "$1" | grep -aq '^IEND'; }

# The first frame that is in no piece yet.
packed() {
    local next=0 f name
    for f in "$OUT"/pieces/*-*.mkv; do
        [ -e "$f" ] || break
        name=$(basename "$f" .mkv)
        [ $((10#${name%-*})) -eq "$next" ] || break
        next=$((10#${name#*-} + 1))
    done
    echo "$next"
}

# How many frames from this one on are there.
waiting() {
    local n=0
    while whole "$(frame $(($1 + n)))"; do n=$((n + 1)); done
    echo "$n"
}

blender() {     # seconds it may take, then the scene's arguments
    local limit=$1
    shift
    timeout -k 20 "$limit" "$BLENDER" -b --factory-startup --python-exit-code 1 \
        -P "$OUT/scene/build_scene.py" -- --out "$OUT" --cars "$CARS" --gpu-only \
        --res "$RES" --samples "$SAMPLES" --noise "$NOISE" $([ "$HANDS" = 1 ] && echo --hands) "$@" \
        > "$OUT/blender.log" 2>&1 < /dev/null
}

settings() { echo "$RES, $SAMPLES samples, noise $NOISE, $([ "$HANDS" = 1 ] && echo with || echo no) hands"; }

# A render keeps the settings it began with. (One from before there was a choice had the quick one, and a hand.)
quality() {
    local w h
    if [ -s "$OUT/scene/quality" ]; then
        read -r RES SAMPLES NOISE HANDS < "$OUT/scene/quality"
        HANDS=${HANDS:-1}
    elif [ -e "$OUT/scene/copied" ]; then
        RES=1920x1080 SAMPLES=52 NOISE=0.03 HANDS=1
    fi
    w=${RES%x*} h=${RES#*x}
    frame_mb=$(((w * h * 10 + 2073599) / 2073600))
    # Measured: about 0.115 s for each sample at 1920x1080 (0.125 with the hands), and in step with the
    # number of pixels.
    guess=$(awk -v s="$SAMPLES" -v p=$((w * h)) -v k="$([ "$HANDS" = 1 ] && echo 0.125 || echo 0.115)" \
        'BEGIN {printf "%.1f", k * s * p / 2073600}')
}

# Seconds a frame: as the last few batches took, or the guess.
each() { tail -5 "$OUT/times" 2> /dev/null | awk -v g="$guess" '{f += $1; s += $2} END {printf "%.1f", (f > 0) ? s / f : g}'; }

why() { grep -aE "Error|error|not enough|out of memory" "$OUT/blender.log" | grep -av "^Traceback" | tail -1 | cut -c1-200; }

# The scene is copied first, so that working on it does not change a render halfway.
prepare() {
    mkdir -p "$OUT/frames" "$OUT/pieces"
    if [ ! -e "$OUT/scene/copied" ]; then
        mkdir -p "$OUT/scene"
        cp -r "$here/build_scene.py" "$here/cars.py" "$here/car" "$OUT/scene/" || give_up "could not copy the scene"
        printf '%s %s %s %s\n' "$RES" "$SAMPLES" "$NOISE" "$HANDS" > "$OUT/scene/quality"
        touch "$OUT/scene/copied"
    fi
    quality
    [ -e "$OUT/scene/ready" ] && return
    local try
    for try in 1 2 3; do
        say "working out the light, the camera's track and the matte"
        if blender 1500 --export --matte && [ -s "$OUT/track.json" ] && [ -s "$OUT/matte.png" ]; then
            touch "$OUT/scene/ready"
            return
        fi
        say "that did not work: $(why)"
        sleep $((try * 20))
    done
    give_up "could not set the scene up: $(why) (see $OUT/blender.log)"
}

# Throws away frames that are in a piece already, and broken ones.
tidy() {
    local next f
    next=$(packed)
    for f in "${OUT:?}"/frames/*.png; do
        [ -e "$f" ] || break
        if [ $((10#$(basename "$f" .png))) -lt "$next" ] || ! whole "$f"; then rm -f "${f:?}"; fi
    done
}

# Frames $1 to $2 into one piece. It is only called a piece, and the frames only deleted, once it is complete.
pack() {
    local from=$1 to=$2 n=$(($2 - $1 + 1)) part piece f
    part=$OUT/pieces/part.tmp.mkv
    piece=$(printf '%s/pieces/%04d-%04d.mkv' "$OUT" "$from" "$to")
    if nice ffmpeg -nostdin -v error -xerror -y -framerate 30 -start_number "$from" -i "$OUT/frames/%04d.png" -frames:v "$n" \
        -vf "scale=out_color_matrix=bt709:out_range=tv,format=yuv444p10le,$tags" -c:v libx264 -preset medium -crf 5 "$part" >> "$OUT/log.txt" 2>&1 < /dev/null &&
        [ "$(pictures "$part")" = "$n" ]; then
        sync "$part"
        mv "$part" "$piece"
        tidy
        say "packed frames $from to $to: $(du -m "$piece" | cut -f1) MB"
        return
    fi
    say "could not pack frames $from to $to; looking for a broken one"
    for ((f = from; f <= to; f++)); do
        part=$(frame "$f")
        ffmpeg -nostdin -v error -xerror -i "$part" -f null - 2>/dev/null < /dev/null || rm -f "${part:?}"
    done
    return 1
}

finish() {
    local f
    say "making the video (crf $CRF)"
    : > "$OUT/pieces/list.txt"
    for f in "$OUT"/pieces/*-*.mkv; do printf "file '%s'\n" "$(basename "$f")" >> "$OUT/pieces/list.txt"; done
    # (From 10 bits to 8 the scaler adds a fine pattern by itself, so the dark walls show no steps.)
    nice ffmpeg -nostdin -v error -y -f concat -i "$OUT/pieces/list.txt" \
        -vf "setpts=N/(30*TB),$tags,scale=in_range=tv:out_range=tv,format=yuv420p" \
        -r 30 -c:v libx264 -preset veryslow -crf "$CRF" -tune film -g 30 -movflags +faststart -an \
        "$OUT/tunnel.tmp.mp4" >> "$OUT/log.txt" 2>&1 < /dev/null || give_up "could not make the video (see $OUT/log.txt)"
    [ "$(pictures "$OUT/tunnel.tmp.mp4")" = "$FRAMES" ] || give_up "the video has $(pictures "$OUT/tunnel.tmp.mp4") frames, not $FRAMES"
    mv "$OUT/tunnel.tmp.mp4" "$OUT/tunnel.mp4"
    # A page of small pictures, to see at a glance that nothing is black or broken.
    ffmpeg -nostdin -v error -y -i "$OUT/tunnel.mp4" -vf "select='not(mod(n\,$(((FRAMES + 23) / 24))))',scale=480:-2,tile=4x6" \
        -frames:v 1 -q:v 3 -update 1 "$OUT/sheet.jpg" >> "$OUT/log.txt" 2>&1 < /dev/null || true
}

run() {
    [ -x "$BLENDER" ] || { echo "Blender not found; set BLENDER=/path/to/blender"; exit 1; }
    mkdir -p "$OUT"
    exec 9> "$OUT/.lock"
    flock -n 9 || { echo "another render is already busy in $OUT"; exit 1; }
    state running
    say "started: $FRAMES frames, at most $LIMIT_MB MB on disk"
    prepare
    say "settings: $(settings)"
    local next have n to room free tries=0 last=-1 began before per
    while tidy; next=$(packed); [ "$next" -lt "$FRAMES" ]; do
        have=$(waiting "$next")
        # Give up only when it gets no further at all.
        if [ $((next + have)) -gt "$last" ]; then tries=0; else tries=$((tries + 1)); fi
        last=$((next + have))
        [ "$tries" -lt 6 ] || give_up "no new frame after $tries tries: $(why)"
        [ "$tries" -eq 0 ] || sleep $((tries * 30))
        room=$((LIMIT_MB - $(used_mb) - spare_mb))
        free=$(($(free_mb) - 300))
        [ "$free" -lt "$room" ] && room=$free
        n=$((have + (room > 0 ? room / frame_mb : 0)))
        [ "$n" -gt "$BATCH" ] && n=$BATCH
        if [ "$n" -lt 1 ]; then
            say "no room on the disk ($(free_mb) MB free, $(used_mb) MB of $LIMIT_MB MB used); waiting"
            last=-1
            sleep 60
            continue
        fi
        to=$((next + n - 1))
        [ "$to" -ge "$FRAMES" ] && to=$((FRAMES - 1))
        n=$((to - next + 1))
        if [ "$have" -lt "$n" ]; then
            say "rendering frames $((next + have)) to $to"
            began=$SECONDS
            before=$have
            # Four times as long as a frame takes, and it hangs.
            per=$(awk -v e="$(each)" 'BEGIN {printf "%d", (e * 4 > 30) ? e * 4 : 30}')
            blender $((600 + (n - have) * per)) --render --start "$next" --end "$to" ||
                say "Blender stopped early: $(why)"
            tidy
            have=$(waiting "$next")
            [ "$have" -gt "$before" ] && echo "$((have - before)) $((SECONDS - began))" >> "$OUT/times"
        fi
        [ "$have" -ge "$n" ] && pack "$next" "$to"
    done
    finish
    state finished
    say "FINISHED: $OUT/tunnel.mp4, $(du -m "$OUT/tunnel.mp4" | cut -f1) MB"
    tell "The tunnel is rendered" "$OUT/tunnel.mp4"
}

frames_done() {
    local next
    next=$(packed)
    echo $((next + $(waiting "$next")))
}

start() {
    local tool from names pass=() v keep=() want hours
    [ -x "$BLENDER" ] || { echo "Blender not found; set BLENDER=/path/to/blender"; exit 1; }
    [[ $RES =~ ^[0-9]+x[0-9]+$ && $SAMPLES =~ ^[0-9]+$ && $NOISE =~ ^[0-9.]+$ && $HANDS =~ ^[01]$ ]] ||
        { echo "RES must be like 1920x1080, SAMPLES a number, NOISE like 0.015, HANDS 0 or 1"; exit 1; }
    for tool in ffmpeg ffprobe systemd-run; do command -v $tool > /dev/null || { echo "$tool is not installed"; exit 1; }; done
    if running; then echo "It is already running."; status; exit 0; fi
    if [ -e "$OUT/state" ] && [ "$(cat "$OUT/state")" = finished ]; then
        echo "It is already finished: $OUT/tunnel.mp4"
        echo "(\"clean\" throws it away, to begin again.)"
        exit 0
    fi
    mkdir -p "$OUT"
    want=$(settings)
    quality
    [ "$want" = "$(settings)" ] ||
        echo "Note: this render began with $(settings), and goes on so; \"clean\" first to begin again with $want."
    hours=$(awk -v n=$((FRAMES - $(frames_done))) -v e="$(each)" 'BEGIN {printf "%.0f", n * e / 3600 + 0.2}')
    echo "Settings: $(settings). About $(each) s a frame; $hours hours to go."
    if [ -e "$OUT/scene/copied" ] && ! { cmp -s "$here/build_scene.py" "$OUT/scene/build_scene.py" && cmp -s "$here/cars.py" "$OUT/scene/cars.py"; }; then
        echo "Note: the scene has changed since this render began. It goes on with the old one; \"clean\" first to begin again with the new one."
    fi
    [ -e "$CARS/garage-$(sha256sum "$here/cars.py" | cut -c1-12).blend" ] || echo "Note: the first run downloads the cars (160 MB), so it needs the internet once."
    grep -qs 0 /sys/class/power_supply/A*/online && echo "Warning: the laptop is on battery. Plug it in: this takes about $hours hours."
    [ "$(free_mb)" -gt $((LIMIT_MB + 300 - $(used_mb))) ] || echo "Warning: only $(free_mb) MB free on this disk."
    [ "$(free -m | awk '/^Mem/{print $7}')" -gt 4500 ] || echo "Warning: less than 4.5 GB of memory is free. Close something big, or it may be stopped."
    state starting
    names=(OUT CARS FRAMES BATCH LIMIT_MB CRF BLENDER RES SAMPLES NOISE HANDS)
    for v in "${names[@]}"; do pass+=("--setenv=$v=${!v}"); done
    # The machine must not go to sleep meanwhile, not even with the lid closed.
    if systemd-run --user --wait --pipe -q systemd-inhibit --what=sleep:idle:handle-lid-switch true 2> /dev/null; then
        keep=(systemd-inhibit --what=sleep:idle:handle-lid-switch --who="Tunnel render" --why="rendering the tunnel" --mode=block)
    else
        echo "Warning: cannot keep the laptop awake. Switch automatic sleep off, and leave the lid open."
    fi
    from=$(frames_done)
    # If memory runs out, this is what gets stopped (and tries again), not your other programs.
    systemd-run --user --collect -q --unit="$UNIT" --description="Tunnel render" "${pass[@]}" \
        -p OOMScoreAdjust=900 -p OOMPolicy=continue -p MemoryHigh=4800M -p MemoryMax=5500M -p Nice=5 -p TimeoutStopSec=15 \
        "${keep[@]}" "$self" run || { echo "could not start it"; exit 1; }
    echo "Started. Waiting for the first frame, to be sure that it works (this takes a minute or two)."
    while running; do
        sleep 2
        if [ "$(frames_done)" -gt "$from" ]; then
            echo "It works. You can close this window, and the lid. To see how far it is:"
            echo "  $self status"
            return
        fi
    done
    status
    [ "$(cat "$OUT/state")" = finished ]
}

status() {
    local done now left each
    [ -e "$OUT/state" ] || { echo "Nothing rendered yet in $OUT"; return; }
    quality
    done=$(frames_done)
    now=$(cat "$OUT/state")
    if running; then now=running; elif [ "$now" = running ] || [ "$now" = starting ]; then now="stopped (\"start\" goes on from here)"; fi
    echo "State:   $now"
    echo "Frames:  $done of $FRAMES ($((done * 100 / FRAMES))%)"
    if [ "$now" = running ] && [ "$done" -lt "$FRAMES" ]; then
        each=$(each)
        left=$(awk -v n=$((FRAMES - done)) -v e="$each" 'BEGIN {printf "%d", n * e + 400}')
        echo "To go:   about $((left / 3600)) h $((left % 3600 / 60)) min, until $(date -d "+$left seconds" '+%a %H:%M') ($each s a frame)"
    fi
    echo "Settings: $(settings)"
    echo "On disk: $(used_mb) MB (at most $LIMIT_MB MB), $(free_mb) MB free"
    [ "$now" = finished ] && echo "Video:   $OUT/tunnel.mp4 (an overview: $OUT/sheet.jpg)"
    echo "Log:     $OUT/log.txt"
    tail -4 "$OUT/log.txt" 2> /dev/null | sed 's/^/  /'
}

case ${1:-} in
    start) start ;;
    status) status ;;
    run) run ;;
    stop)
        running || { echo "It is not running."; exit 0; }
        systemctl --user stop "$UNIT"
        say "stopped by hand"
        status
        ;;
    encode)
        running && { echo "It is still rendering."; exit 1; }
        [ "$(packed)" -ge "$FRAMES" ] || { echo "Not all frames are there yet."; exit 1; }
        finish
        state finished
        say "made $OUT/tunnel.mp4 again, $(du -m "$OUT/tunnel.mp4" | cut -f1) MB"
        ;;
    clean)
        running && { echo "It is still rendering; stop it first."; exit 1; }
        [ -e "$OUT/state" ] || { echo "There is no render in $OUT"; exit 1; }
        rm -rf "${OUT:?}/frames" "${OUT:?}/pieces" "${OUT:?}/scene"
        rm -f "${OUT:?}"/{state,times,log.txt,blender.log,light.npy,light.json,track.json,matte.png,tunnel.mp4,tunnel.tmp.mp4,sheet.jpg,.lock}
        echo "Cleaned $OUT"
        ;;
    *)
        sed -n '2,/^set/{/^set/d;s/^# \{0,1\}//;p}' "$self"
        exit 1
        ;;
esac
