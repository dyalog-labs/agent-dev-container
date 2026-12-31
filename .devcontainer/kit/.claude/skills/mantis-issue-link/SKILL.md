---
name: mantis-issue-link
description: Generate a link that opens the report form of Dyalog's Mantis bug tracker (mantis.dyalog.com) with the fields filled in. Use when the user wants to log, report or file an issue in Mantis, typically about the Dyalog interpreter, IDE or documentation, or asks for a link to a pre-filled Mantis issue.
---

# Mantis Issue Link

The link opens the form. The user reviews the text and submits it, so never say that the issue has been created.

## Workflow

1. Collect the summary, the description, the steps to reproduce and the version. Ask the user for what is missing; do not invent a version or a reproducibility.
2. Generate the link with the command below.
3. Give the user the link on a line of its own, without a line break in it. Tell them to select the project in Mantis first: with "All Projects" selected, Mantis asks for the project and drops the text.

## Command

`jq` encodes the values. Do not write the encoded link by hand: a missed `&`, `#` or `+` cuts off or changes the text without an error. Replace the values, and keep the quotes in `<<'EOF'`, which prevent the shell from expanding the text.

```bash
description=$(cat <<'EOF'
)ED shows an empty window for a function whose first line is a comment.

Expected: the editor shows the function.
EOF
)
steps=$(cat <<'EOF'
<pre>
      ⎕FX 'foo' '⍝ a & b' '⎕←1+1'
      )ED foo
</pre>

The window is empty.
EOF
)
jq -rn \
  --arg summary 'Editor is empty for a function that starts with a comment' \
  --arg description "$description" \
  --arg steps_to_reproduce "$steps" \
  --arg additional_info 'Seen in the Windows IDE and in Ride.' \
  --arg reproducibility 10 \
  --arg platform 21.0.55109 \
  --arg os Linux \
  --arg product_version 21.0 \
  '"https://mantis.dyalog.com/bug_report_page.php?"
   + ($ARGS.named | to_entries | map("\(.key)=\(.value | @uri)") | join("&"))'
```

## Fields

Each `--arg NAME VALUE` becomes a field. Leave out a field to keep its default.

| Name | Value |
|---|---|
| `summary` | One line |
| `description` | What happens, and what is expected |
| `steps_to_reproduce` | Session input and output |
| `additional_info` | Where it was seen, workarounds, related behaviour |
| `reproducibility` | 10 always, 30 sometimes, 50 random, 70 have not tried, 90 unable to reproduce, 100 not applicable |
| `severity` | 10 feature, 20 trivial, 30 text, 40 tweak, 50 minor, 60 major, 70 crash, 80 block |
| `platform` | Full version of the interpreter, such as `21.0.55109` |
| `os` | Such as `Linux` or `Windows` |
| `product_version` | Release, such as `21.0` |

- Write plain text, not Markdown. Put APL code and session output between `<pre>` and `</pre>`, which keep the spaces.
- `2⊃'.'⎕WG'APLVersion'` gives the version as `21.0.55109.0`. The first three parts are the platform, and the first two the product version.

## Limits

- Keep the link below 8000 characters, or the server rejects it. A newline takes 3 characters and an APL character 9. Shorten logs and code, or give the user the rest to paste into the form.
- Leave out passwords, tokens and personal data. The text ends up in the browser history.
