#!/bin/bash
# Publish a new version: bump companion/VERSION, commit + push, build the zips, create a GitHub Release.
# Installed copies pick it up the next time they start (launcher.py).
#   companion/win/release.sh [patch|minor|major] "What changed"
set -e
cd "$(dirname "$0")/../.."          # repo root (~/Documents/PoE-Builds; .gitignore lets only the app through)
part=${1:-patch}; notes=${2:-"Updates"}
old=$(cat companion/VERSION)
IFS=. read -r a b c <<< "$old"
case $part in major) a=$((a+1)); b=0; c=0;; minor) b=$((b+1)); c=0;; *) c=$((c+1));; esac
new="$a.$b.$c"
echo "$new" > companion/VERSION
git add -A
git commit -q -m "v$new: $notes" || true
git push -q
companion/win/build_zip.sh >/dev/null
companion/win/build_installer.sh >/dev/null 2>&1
gh release create "v$new" companion/win/dist/PoE-Companion-Setup.exe companion/win/dist/app.zip companion/win/dist/PoE-Companion.zip --title "v$new" --notes "$notes"
echo "Released v$new (was $old)"
echo; echo "--- who's using it (if strangers show up here, consider a Linux download) ---"
companion/win/repo_stats.sh || true
