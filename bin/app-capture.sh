#!/usr/bin/env bash
set -uo pipefail

usage="usage: app-capture.sh <app path | process name> --out <file.png> [--relaunch] [--at x,y] [--click x,y]... [--drag x1,y1,x2,y2]... [--crop x,y,w,h] [--keep-hover]
  Runs the clicks and drags in the order given, then captures the app's window alone
  (screencapture -l), so windows over it never reach the image, covered or not.
  Without clicks or drags the app is left where it is: nothing is brought to the front and
  the pointer is not touched. With them the app is brought to the front and the real pointer
  does the clicking (JUCE ignores events posted to its process and activates itself on every
  mouse-down); afterwards the pointer goes back where it was and the app that was in front
  is activated again, unless --keep-hover.
  Every coordinate is in points from the window's top-left corner.
  --relaunch    quit a running copy and open the app path (in the background when there are
                no clicks or drags), waiting for its window
  --at          move the window there first (clicks reach whatever is on top, so use this
                when another window covers the part being clicked)
  --crop        keep only that part of the window in the image
  --keep-hover  leave the pointer where the last action put it and the app in front"

target=""
out=""
relaunch=no
at=""
crop=""
keepHover=no
actions=()

while [ $# -gt 0 ]; do
    case "$1" in
        --out)        out="$2"; shift ;;
        --relaunch)   relaunch=yes ;;
        --at)         at="$2"; shift ;;
        --click)      actions+=("click,$2"); shift ;;
        --drag)       actions+=("drag,$2"); shift ;;
        --crop)       crop="$2"; shift ;;
        --keep-hover) keepHover=yes ;;
        -h|--help)    echo "$usage"; exit 0 ;;
        *)            target="$1" ;;
    esac
    shift
done

if [ -z "$target" ] || [ -z "$out" ]; then
    echo "$usage" >&2
    exit 2
fi

name=$(basename "$target" .app)

previous=$(osascript -l JavaScript -e "
ObjC.import('AppKit'); ObjC.import('CoreGraphics');
var p = \$.CGEventGetLocation(\$.CGEventCreate(null));
[\$.NSWorkspace.sharedWorkspace.frontmostApplication.processIdentifier, p.x, p.y].join(' ');
")

if [ "$relaunch" = yes ]; then
    if pgrep -xq "$name"; then
        osascript -e "tell application \"$name\" to quit" >/dev/null 2>&1
        for _ in $(seq 1 20); do
            pgrep -xq "$name" || break
            sleep 0.25
        done
        pkill -x "$name" 2>/dev/null
    fi
    if [ ${#actions[@]} -gt 0 ]; then
        open "$target" || exit 1
    else
        open -g "$target" || exit 1
    fi
fi

for _ in $(seq 1 40); do
    if osascript -e "tell application \"System Events\" to tell process \"$name\" to count windows" 2>/dev/null | grep -q '^[1-9]'; then
        break
    fi
    sleep 0.25
done

if [ ${#actions[@]} -gt 0 ]; then
    osascript -e "tell application \"System Events\" to tell process \"$name\" to set frontmost to true" >/dev/null || exit 1
fi

if [ -n "$at" ]; then
    osascript -e "tell application \"System Events\" to tell process \"$name\" to set position of window 1 to {${at}}" >/dev/null || exit 1
fi

sleep 0.5

window=$(osascript -l JavaScript -e "
ObjC.import('CoreGraphics');
var all = ObjC.deepUnwrap(ObjC.castRefToObject(\$.CGWindowListCopyWindowInfo(\$.kCGWindowListOptionOnScreenOnly, 0)));
var own = all.filter(function (w) { return w.kCGWindowOwnerName === '$name' && w.kCGWindowLayer === 0; });
own.length ? [own[0].kCGWindowNumber, own[0].kCGWindowBounds.X, own[0].kCGWindowBounds.Y, own[0].kCGWindowBounds.Width].join(' ') : '';
")

if [ -z "$window" ]; then
    echo "app-capture: no on-screen window for $name" >&2
    exit 1
fi

read -r windowId originX originY windowWidth <<<"$window"

if [ ${#actions[@]} -gt 0 ]; then
    osascript -l JavaScript - "$originX" "$originY" "${actions[@]}" <<'EOF' || exit 1
ObjC.import('ApplicationServices');
function run(argv) {
    var ox = Number(argv[0]), oy = Number(argv[1]);
    function post(type, x, y) {
        $.CGEventPost($.kCGHIDEventTap, $.CGEventCreateMouseEvent(null, type, $.CGPointMake(ox + x, oy + y), 0));
    }
    argv.slice(2).forEach(function (action) {
        var p = action.split(',');
        var v = p.slice(1).map(Number);
        post($.kCGEventMouseMoved, v[0], v[1]);
        delay(0.2);
        post($.kCGEventLeftMouseDown, v[0], v[1]);
        if (p[0] === 'drag') {
            for (var i = 1; i <= 12; i++) {
                delay(0.02);
                post($.kCGEventLeftMouseDragged, v[0] + (v[2] - v[0]) * i / 12, v[1] + (v[3] - v[1]) * i / 12);
            }
            post($.kCGEventLeftMouseUp, v[2], v[3]);
        } else {
            delay(0.06);
            post($.kCGEventLeftMouseUp, v[0], v[1]);
        }
        delay(0.4);
    });
    return '';
}
EOF
    if [ "$keepHover" = no ]; then
        osascript -l JavaScript - $previous <<'EOF' >/dev/null
ObjC.import('AppKit'); ObjC.import('ApplicationServices');
function run(argv) {
    $.CGEventPost($.kCGHIDEventTap, $.CGEventCreateMouseEvent(null, $.kCGEventMouseMoved, $.CGPointMake(Number(argv[1]), Number(argv[2])), 0));
    var app = $.NSRunningApplication.runningApplicationWithProcessIdentifier(Number(argv[0]));
    if (! app.isNil()) {
        app.activateWithOptions(0);
    }
    return '';
}
EOF
    fi
    sleep 0.5
fi

screencapture -x -o -l "$windowId" "$out" || exit 1

if [ -n "$crop" ]; then
    IFS=, read -r cropX cropY cropW cropH <<<"$crop"
    pixels=$(sips -g pixelWidth "$out" | awk '/pixelWidth/ { print $2 }')
    scale=$(awk -v p="$pixels" -v w="$windowWidth" 'BEGIN { printf "%.4f", p / w }')
    read -r px py pw ph <<<"$(awk -v s="$scale" -v x="$cropX" -v y="$cropY" -v w="$cropW" -v h="$cropH" 'BEGIN { printf "%d %d %d %d", x * s, y * s, w * s, h * s }')"
    osascript -l JavaScript - "$out" "$px" "$py" "$pw" "$ph" <<'EOF' || exit 1
ObjC.import('AppKit');
function run(argv) {
    var v = argv.slice(1).map(Number);
    var rep = $.NSBitmapImageRep.imageRepWithData($.NSData.dataWithContentsOfFile(argv[0]));
    var cropped = $.CGImageCreateWithImageInRect(rep.CGImage, $.CGRectMake(v[0], v[1], v[2], v[3]));
    var png = $.NSBitmapImageRep.alloc.initWithCGImage(cropped).representationUsingTypeProperties($.NSBitmapImageFileTypePNG, $());
    png.writeToFileAtomically(argv[0], true);
    return '';
}
EOF
fi

echo "$out"
