#!/usr/bin/env bash
#
# validate-hooks.sh
# Exercises the kit's PreToolUse hooks against positive and negative cases.
# Run after changing a hook to confirm it still behaves. Exits non-zero on any
# unexpected result.
#
# This file is part of the kit source, not the shipped payload: install-kit-here
# copies CLAUDE.md, PROCESS.md and .claude/ into a project, not this script.
#
# Usage:
#   ./validate-hooks.sh [HOOKS_DIR]
# HOOKS_DIR defaults to the kit's own .claude/hooks next to this script.

set -o pipefail

HOOKS_DIR="${1:-$(cd "$(dirname "$0")" && pwd)/.claude/hooks}"
bash_hook="$HOOKS_DIR/block-dangerous-bash.sh"
paths_hook="$HOOKS_DIR/protect-paths.sh"
reads_hook="$HOOKS_DIR/protect-reads.sh"

pass=0; fail=0

# expect HOOK EXPECTED_EXIT JSON DESC
expect() {
  local hook="$1" want="$2" json="$3" desc="$4" got
  printf '%s' "$json" | bash "$hook" >/dev/null 2>&1
  got=$?
  if [[ "$got" == "$want" ]]; then
    pass=$((pass+1))
  else
    fail=$((fail+1))
    echo "FAIL: $desc (want exit $want, got $got)"
  fi
}

bash_json() { printf '{"tool_name":"Bash","tool_input":{"command":"%s"}}' "$1"; }
# cmd_json JSON-encodes its argument, so it accepts quotes and newlines.
cmd_json() { jq -cn --arg c "$1" '{tool_name:"Bash",tool_input:{command:$c}}'; }
path_json() { printf '{"tool_name":"%s","tool_input":{"file_path":"%s"}}' "$1" "$2"; }

echo "Validating hooks in: $HOOKS_DIR"
for h in "$bash_hook" "$paths_hook" "$reads_hook"; do
  [[ -f "$h" ]] || { echo "MISSING: $h"; exit 2; }
  bash -n "$h" || { echo "SYNTAX ERROR: $h"; exit 2; }
done

# block-dangerous-bash.sh: write-protection (block 10)
expect "$bash_hook" 2 "$(bash_json 'echo X > .env')"                           "bash: redirect to .env"
expect "$bash_hook" 2 "$(bash_json 'echo {} >> .claude/settings.local.json')"  "bash: redirect to settings.local.json"
expect "$bash_hook" 2 "$(bash_json 'echo {} > .mcp.json')"                     "bash: redirect to .mcp.json"
expect "$bash_hook" 2 "$(bash_json "sed -i s/a/b/ .env")"                      "bash: sed -i on .env"
expect "$bash_hook" 2 "$(bash_json 'cp /tmp/x.sh .claude/hooks/x.sh')"         "bash: cp into hooks/"
expect "$bash_hook" 2 "$(bash_json 'echo k >> .ssh/authorized_keys')"          "bash: write ssh key"
expect "$bash_hook" 0 "$(bash_json 'git log > /tmp/out')"                      "bash: git log redirect allowed"
expect "$bash_hook" 0 "$(bash_json 'echo x > src/main.go')"                    "bash: write normal file allowed"

# block-dangerous-bash.sh: secret reads (block 11)
expect "$bash_hook" 2 "$(bash_json 'cat .env')"                               "bash: cat .env blocked"
expect "$bash_hook" 2 "$(bash_json 'grep PASSWORD .env')"                     "bash: grep .env blocked"
expect "$bash_hook" 2 "$(bash_json 'cat .env.local')"                         "bash: cat .env.local blocked"
expect "$bash_hook" 2 "$(bash_json 'base64 .env')"                            "bash: base64 .env blocked"
expect "$bash_hook" 2 "$(bash_json 'cat .npmrc')"                             "bash: cat .npmrc blocked"
expect "$bash_hook" 2 "$(bash_json 'cat /home/user/.ssh/id_rsa')"            "bash: cat ssh key blocked"
expect "$bash_hook" 2 "$(bash_json 'cat server.key')"                        "bash: cat *.key blocked"
expect "$bash_hook" 2 "$(bash_json 'cat .env > /tmp/out')"                    "bash: read .env piped to write blocked"
expect "$bash_hook" 0 "$(bash_json 'cat .env.example')"                       "bash: .env.example template read allowed"
expect "$bash_hook" 0 "$(bash_json 'cat .env.sample')"                        "bash: .env.sample template read allowed"
expect "$bash_hook" 0 "$(bash_json 'cat .env.template')"                      "bash: .env.template template read allowed"
expect "$bash_hook" 0 "$(bash_json 'cat .env.dist')"                          "bash: .env.dist template read allowed"
expect "$bash_hook" 0 "$(bash_json 'cat .claude/settings.json')"             "bash: read settings.json allowed"
expect "$bash_hook" 0 "$(bash_json 'cat .git/config')"                        "bash: read .git/config allowed"
expect "$bash_hook" 0 "$(bash_json 'git log | head')"                         "bash: reader in pipeline, no secret, allowed"
expect "$bash_hook" 0 "$(bash_json 'cat README.md')"                          "bash: read normal file allowed"

# block-dangerous-bash.sh: go fail-fast (block 4a)
expect "$bash_hook" 2 "$(bash_json 'go test -failfast ./...')"                 "bash: go test -failfast"
expect "$bash_hook" 0 "$(bash_json 'go test ./...')"                           "bash: go test allowed"
expect "$bash_hook" 0 "$(bash_json 'go test -run TestFoo ./...')"              "bash: go test -run allowed"

# block-dangerous-bash.sh: regressions (pre-existing rules still fire)
expect "$bash_hook" 2 "$(bash_json 'git push --force origin main')"            "bash: force-push still blocked"
expect "$bash_hook" 2 "$(bash_json 'sudo rm -rf /tmp/x')"                      "bash: sudo still blocked"

# block-dangerous-bash.sh: text that is not a file operand is allowed
expect "$bash_hook" 0 "$(cmd_json "grep -n 'e.key ===' src/app.js")"           "bash: .key property in a grep pattern allowed"
expect "$bash_hook" 0 "$(cmd_json "sed -i 's/e.key/e.code/' src/app.js")"      "bash: .key property in a sed script allowed"
expect "$bash_hook" 0 "$(cmd_json "node -e \"if (e.key === 'Enter') f()\" | head")" "bash: .key property in inline code allowed"
expect "$bash_hook" 0 "$(cmd_json $'python3 - <<\'EOF\'\ns = "if (e.key === \'Enter\')"\nEOF\ncat src/app.js')" "bash: .key property in a here-document allowed"
expect "$bash_hook" 0 "$(cmd_json "grep -rn '\.env' src > /tmp/out")"          "bash: .env in a grep pattern allowed"
expect "$bash_hook" 0 "$(cmd_json "grep -rn '.git/' docs > /tmp/out")"         "bash: .git/ in a grep pattern with redirect allowed"
expect "$bash_hook" 0 "$(cmd_json "echo 'see .claude/hooks/ for details' > notes.md")" "bash: .claude/hooks/ in an echoed string allowed"
expect "$bash_hook" 0 "$(cmd_json $'cat > notes.md <<\'EOF\'\nCopy .env.example to .env\nEOF')" "bash: .env in a here-document allowed"
expect "$bash_hook" 0 "$(cmd_json 'cat .git/config 2>/dev/null')"              "bash: read .git/config with stderr discarded allowed"

# block-dangerous-bash.sh: secrets and protected paths stay blocked in every
# position where a command takes a file or runs nested code
expect "$bash_hook" 2 "$(cmd_json 'cat "server.key"')"                         "bash: quoted key file blocked"
expect "$bash_hook" 2 "$(cmd_json "grep -e KEY .env")"                         "bash: grep -e PATTERN on .env blocked"
expect "$bash_hook" 2 "$(cmd_json "sed 's/a/b/' .env")"                        "bash: sed script on .env blocked"
expect "$bash_hook" 2 "$(cmd_json 'cat < .env')"                               "bash: input redirect from .env blocked"
expect "$bash_hook" 2 "$(cmd_json 'cp .env /tmp/out')"                         "bash: cp from .env blocked"
expect "$bash_hook" 2 "$(cmd_json $'cat \\\n  .env')"                          "bash: .env after a line continuation blocked"
expect "$bash_hook" 2 "$(cmd_json 'echo "$(cat .env)"')"                       "bash: .env in a quoted command substitution blocked"
expect "$bash_hook" 2 "$(cmd_json 'bash -c "cat .env"')"                       "bash: .env in bash -c blocked"
expect "$bash_hook" 2 "$(cmd_json $'bash <<\'EOF\'\ncat .env\nEOF')"           "bash: .env in a here-document run by bash blocked"
expect "$bash_hook" 2 "$(cmd_json $'cat <<EOF\n$(cat .env)\nEOF')"             "bash: command substitution in an unquoted here-document blocked"
expect "$bash_hook" 2 "$(cmd_json $'cat <<\'EOF\' > .env\nA=1\nEOF')"          "bash: here-document written to .env blocked"
expect "$bash_hook" 2 "$(cmd_json 'echo .env | xargs cat')"                    "bash: .env through xargs blocked"
expect "$bash_hook" 2 "$(cmd_json 'find . -name .env -exec cat {} +')"         "bash: .env through find -exec blocked"

# block-dangerous-bash.sh: file names in other directories, and indirect names
expect "$bash_hook" 2 "$(cmd_json 'cat ./app/.env')"                           "bash: .env in a directory blocked"
expect "$bash_hook" 2 "$(cmd_json 'echo x > /workspace/.git/config')"          "bash: write to an absolute .git/ path blocked"
expect "$bash_hook" 2 "$(cmd_json 'cd .claude && cp /tmp/x.sh hooks/')"        "bash: cp into hooks/ after cd blocked"
expect "$bash_hook" 2 "$(cmd_json 'f=.env; cat "$f"')"                         "bash: .env through a variable blocked"
expect "$bash_hook" 2 "$(cmd_json 'for f in .env x; do cat "$f"; done')"       "bash: .env through a for loop blocked"
expect "$bash_hook" 2 "$(cmd_json 'find . -name .env | while read -r f; do cat "$f"; done')" "bash: .env through a while loop blocked"
expect "$bash_hook" 2 "$(cmd_json 'cat $(find . -name .env)')"                 "bash: .env from a command substitution blocked"
expect "$bash_hook" 2 "$(cmd_json "find . -name .env | xargs -I{} sh -c 'cat {}'")" "bash: .env through xargs sh -c blocked"
expect "$bash_hook" 2 "$(cmd_json 'docker exec app cat .env')"                 "bash: .env read behind a prefix command blocked"
expect "$bash_hook" 2 "$(cmd_json 'ssh host "cat .env"')"                      "bash: .env read over ssh blocked"
expect "$bash_hook" 2 "$(cmd_json $'# don\'t\ncat .env')"                      "bash: apostrophe in a comment does not hide .env"
expect "$bash_hook" 2 "$(cmd_json $'echo $((1<<2))\ncat .env')"                "bash: arithmetic shift does not hide .env"
expect "$bash_hook" 0 "$(cmd_json "grep -A 3 'e.key' src/app.js")"             "bash: grep pattern after an option value allowed"
expect "$bash_hook" 0 "$(cmd_json "grep -rl 'e.key' src | xargs sed -i 's/e.key/e.code/'")" "bash: replacement of .key through xargs allowed"
expect "$bash_hook" 0 "$(cmd_json "find . -type f -not -path './.git/*' -exec sed -i 's/a/b/' {} +")" "bash: find that leaves out .git/ allowed"
expect "$bash_hook" 0 "$(cmd_json 'diff <(jq .key a.json) <(jq .key b.json)')" "bash: jq filter .key in a process substitution allowed"
expect "$bash_hook" 0 "$(cmd_json 'gh pr create --body "Reads .env" | tail -1')" "bash: .env in the text of a pull request allowed"

# block-dangerous-bash.sh: git commit -a (block 3b)
expect "$bash_hook" 0 "$(cmd_json 'git commit --amend --no-edit')"             "bash: git commit --amend allowed"
expect "$bash_hook" 0 "$(cmd_json 'git commit -m "Add x" && ls -a')"           "bash: -a of a later command allowed"
expect "$bash_hook" 0 "$(cmd_json 'git commit -m "Explain the -a option"')"    "bash: -a in a commit message allowed"
expect "$bash_hook" 0 "$(cmd_json $'git commit -m "$(cat <<\'EOF\'\nExplain the -a option\nEOF\n)"')" "bash: -a in a here-document commit message allowed"
expect "$bash_hook" 2 "$(cmd_json 'git commit -am "Add x"')"                   "bash: git commit -am blocked"
expect "$bash_hook" 2 "$(cmd_json 'git commit -m "Add x" -a')"                 "bash: git commit with trailing -a blocked"
expect "$bash_hook" 2 "$(cmd_json 'git commit --all -m "Add x"')"              "bash: git commit --all blocked"
expect "$bash_hook" 2 "$(cmd_json 'git commit --amend -a --no-edit')"          "bash: git commit --amend -a blocked"
expect "$bash_hook" 2 "$(cmd_json 'git add x && git commit -a -m "Add x"')"    "bash: git commit -a after another command blocked"

# protect-paths.sh: new and regression
expect "$paths_hook" 2 "$(path_json Write .claude/settings.local.json)"        "paths: settings.local.json blocked"
expect "$paths_hook" 2 "$(path_json Write .mcp.json)"                          "paths: .mcp.json blocked"
expect "$paths_hook" 2 "$(path_json Write app/.env)"                           "paths: .env still blocked"
expect "$paths_hook" 2 "$(path_json Edit .claude/settings.json)"               "paths: settings.json still blocked"
expect "$paths_hook" 0 "$(path_json Write src/main.go)"                        "paths: normal file allowed"

# protect-reads.sh: Read-tool hook
expect "$reads_hook" 2 "$(path_json Read /workspace/.env)"                     "reads: .env blocked"
expect "$reads_hook" 2 "$(path_json Read /home/user/.ssh/id_rsa)"              "reads: ssh key blocked"
expect "$reads_hook" 0 "$(path_json Read /workspace/src/main.go)"              "reads: normal file allowed"

echo
echo "PASS=$pass FAIL=$fail"
[[ "$fail" == 0 ]]
