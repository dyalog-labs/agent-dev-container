---
name: github-issue-link
description: Generate a link that opens GitHub's new-issue form with the title and body filled in. Use when the user wants to log, report or file an issue in a GitHub repository and Claude cannot create it directly (no `gh` authentication, no access to the repository), or when the user asks for a link to a pre-filled issue.
---

# GitHub Issue Link

The link opens the form. The user reviews the text and submits it, so never say that the issue has been created.

## Workflow

1. Look for issue templates in `.github/ISSUE_TEMPLATE/`. If one fits, follow its headings in the body and add `--arg template bug_report.md` with its file name.
2. Write the title and body, and generate the link with the command below.
3. Give the user the link on a line of its own, without a line break in it.

## Command

`jq` encodes the values. Do not write the encoded link by hand: a missed `&`, `#` or `+` cuts off or changes the text without an error. Replace the repository, the title and the text of the body, and keep the quotes in `<<'EOF'`, which prevent the shell from expanding the text.

```bash
body=$(cat <<'EOF'
`⎕←1+1` shows nothing when the file name has a `#` or `&` in it.

## Steps to reproduce

    echo '⎕←1+1' > 'a&b #1.apls'
    dyalogscript 'a&b #1.apls'

Expected: `2`
EOF
)
jq -rn --arg title 'Script output is empty for some file names' --arg body "$body" \
  '"https://github.com/dyalog-labs/agent-dev-container/issues/new?"
   + ($ARGS.named | to_entries | map("\(.key)=\(.value | @uri)") | join("&"))'
```

Put a title that contains a single quote in a here-document as well.

## Fields

Each `--arg NAME VALUE` becomes a field:

| Name | Value |
|---|---|
| `title`, `body` | Text; the body is Markdown |
| `template` | File name of a template in `ISSUE_TEMPLATE/` |
| `labels`, `assignees` | Comma-separated names |
| `milestone` | Name of a milestone |
| `projects` | `owner/number` |

- Use `labels`, `assignees`, `milestone` and `projects` only if the user has the right to set them. GitHub answers with a 404 page otherwise.
- A template that is a form (`.yml`) has no body. Fill in its text fields by their `id` instead of `body`.

## Limits

- Keep the link below 6000 characters. GitHub fails on longer links when the user has to sign in first. A newline takes 3 characters and an APL character 9. Shorten logs and code, or give the user the rest to paste into the form.
- Leave out passwords, tokens and personal data. The text ends up in the browser history, and the issues of a public repository are public.
