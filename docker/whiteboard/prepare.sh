#!/bin/sh
# Makes the whiteboard's files out of Excalidraw's, in $1. Used by the Dockerfile.
#
# Excalidraw's own page is made for its maker's website, with fonts from there, and only
# works at the top of an address. This page takes index.html from here instead and changes
# three places in the program. It stops the build when a new version of Excalidraw no longer
# has them, so that nobody gets a page that calls outside.
set -eu

app=$1
own=$2
cd "$app"

fail() {
    echo "prepare.sh: $1" >&2
    exit 1
}

script=$(sed -n 's|.*<script type="module" crossorigin src="/assets/\([A-Za-z0-9_-]*\.js\)">.*|\1|p' index.html)
style=$(sed -n 's|.*<link rel="stylesheet" crossorigin href="/assets/\([A-Za-z0-9_-]*\.css\)">.*|\1|p' index.html)
[ -f "assets/$script" ] || fail "the program was not found in index.html"
[ -f "assets/$style" ] || fail "the style sheet was not found in index.html"

# Changes one place in the program. $1: the text, $2: what it becomes.
change() {
    found=$(grep -lF -- "$1" assets/*.js || true)
    [ "$(printf '%s\n' "$found" | grep -c .)" = 1 ] || fail "expected in one file: $1"
    before=$(printf '%s' "$1" | sed 's/[][\.*^$|]/\\&/g')
    after=$(printf '%s' "$2" | sed 's/[&|\]/\\&/g')
    sed -i "s|$before|$after|g" "$found"
    ! grep -qF -- "$1" "$found" || fail "could not change: $1"
}

# Parts of the program are found beside it, so that /whiteboard works too.
change '=function(t){return"/"+t}' '=function(t){return new URL("../"+t,import.meta.url).href}'
# It keeps no copy of itself in the browser.
change '"serviceWorker"in navigator' '!1'
# Its fonts come from here only. start.js names the place; this is where it looks last.
change '"ASSETS_FALLBACK_URL",`https://esm.sh/' '"ASSETS_FALLBACK_URL",window.EXCALIDRAW_ASSET_PATH||`https://esm.sh/'
sed -i 's|https://excalidraw\.nyc3\.cdn\.digitaloceanspaces\.com/oss/|../|g' assets/*.css
! grep -q 'digitaloceanspaces' assets/*.css || fail "a font still comes from another server"

rm -rf index.html _headers sw.js.map workbox-* service-worker.js sitemap.xml robots.txt \
    manifest.webmanifest oss_promo_* og-image-* screenshots 50x.html
sed -e "s|@SCRIPT@|$script|" -e "s|@STYLE@|$style|" "$own/index.html" > index.html
cp "$own/start.js" "$own/whiteboard.css" "$own/sw.js" .
# An older one than sw.js, from before 2024
cp sw.js service-worker.js
chmod -R a+rX .
