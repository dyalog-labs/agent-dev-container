#!/usr/bin/env bash
#
# validate-skills.sh
# Checks the kit's skills: every SKILL.md has the front matter Claude Code needs,
# and the worked example of each issue-link skill prints a correct link.
# Exits non-zero on any unexpected result.
#
# This file is part of the kit source, not the shipped payload.
#
# Usage:
#   ./validate-skills.sh [SKILLS_DIR]
# SKILLS_DIR defaults to the kit's own .claude/skills next to this script.

set -o pipefail

SKILLS_DIR="${1:-$(cd "$(dirname "$0")" && pwd)/.claude/skills}"

pass=0; fail=0

# check DESC COMMAND...
check() {
  local desc="$1"; shift
  if "$@" >/dev/null 2>&1; then
    pass=$((pass+1))
  else
    fail=$((fail+1))
    echo "FAIL: $desc"
  fi
}

# Prints the output of the first bash block of a skill.
run_example() {
  [[ -f "$SKILLS_DIR/$1/SKILL.md" ]] || return 1
  awk '/^```bash$/ {on=1; next} /^```$/ && on {exit} on' "$SKILLS_DIR/$1/SKILL.md" | bash
}

# is_link LINK PREFIX: a single line, with PREFIX and a query that is fully
# percent-encoded, so that it survives terminals, Markdown and chat clients.
is_link() {
  [[ "$1" == "$2"* ]] || return 1
  local query="${1#"$2"}"
  [[ "$query" =~ ^[A-Za-z0-9_.~%=\&-]+$ ]]
}

# has_field LINK NAME [TEXT...]: field NAME is present, not empty, and its
# decoded value contains each TEXT.
has_field() {
  python3 -I - "$@" <<'EOF'
import sys
from urllib.parse import parse_qs, urlsplit
link, name, *texts = sys.argv[1:]
values = parse_qs(urlsplit(link).query, strict_parsing=True, errors="strict").get(name, [])
sys.exit(not (len(values) == 1 and all(t in values[0] for t in texts)))
EOF
}

echo "Validating skills in: $SKILLS_DIR"

for dir in "$SKILLS_DIR"/*/; do
  name=$(basename "$dir")
  check "$name: front matter name matches the directory" grep -qx "name: $name" "$dir/SKILL.md"
  check "$name: front matter has a description"          grep -q '^description: .' "$dir/SKILL.md"
done

link=$(run_example github-issue-link)
check "github-issue-link: example prints an encoded link"        is_link "$link" "https://github.com/dyalog-labs/agent-dev-container/issues/new?"
check "github-issue-link: example fills in the title"            has_field "$link" title
check "github-issue-link: body keeps newlines, &, #, + and APL"  has_field "$link" body $'\n' '&' '#' '+' '⎕'

link=$(run_example mantis-issue-link)
check "mantis-issue-link: example prints an encoded link"        is_link "$link" "https://mantis.dyalog.com/bug_report_page.php?"
check "mantis-issue-link: example fills in the summary"          has_field "$link" summary
check "mantis-issue-link: example fills in the description"      has_field "$link" description
check "mantis-issue-link: steps keep newlines, <pre>, & and APL" has_field "$link" steps_to_reproduce $'\n' '<pre>' '&' '⎕'
for field in additional_info reproducibility platform os product_version; do
  check "mantis-issue-link: example fills in $field"             has_field "$link" "$field"
done

echo
echo "PASS=$pass FAIL=$fail"
[[ "$fail" == 0 ]]
