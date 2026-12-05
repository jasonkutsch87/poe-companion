#!/bin/bash
# Who's using/looking at github.com/jasonkutsch87/poe-companion? Run anytime; release.sh prints it after each release.
# Reads GitHub's own counters with the gh login (no extra tracking in the app).
#   - PoE-Companion.zip downloads = new installs (Josette's + anyone else's)
#   - app.zip downloads           = self-updates (each installed copy fetches it once per release)
#   - traffic = last 14 days, includes your own visits
set -e
R=jasonkutsch87/poe-companion
gh api "repos/$R" --jq '"Stars: \(.stargazers_count)  Watchers: \(.subscribers_count)  Forks: \(.forks_count)"'
gh api "repos/$R/releases?per_page=100" --jq '
  [.[].assets[]] | group_by(.name) | map({name: .[0].name, n: (map(.download_count) | add)}) | .[] |
  "Downloads \(.name): \(.n)"'
gh api "repos/$R/releases?per_page=5" --jq '.[] | "  \(.tag_name): " + ([.assets[] | "\(.name) \(.download_count)"] | join(", "))'
gh api "repos/$R/traffic/views" --jq '"Page views (14 days): \(.count) by \(.uniques) visitor(s)"'
gh api "repos/$R/traffic/clones" --jq '"Clones (14 days): \(.count) by \(.uniques)"'
gh api "repos/$R/traffic/popular/referrers" --jq 'if length > 0 then "Came from: " + (map("\(.referrer) (\(.uniques))") | join(", ")) else empty end'
gh api "repos/$R/stargazers" --jq 'if length > 0 then "Starred by: " + (map(.login) | join(", ")) else empty end'
