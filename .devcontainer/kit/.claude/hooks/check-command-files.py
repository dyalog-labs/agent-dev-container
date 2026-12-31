#!/usr/bin/env python3
"""
check-command-files.py
Helper of block-dangerous-bash.sh. Splits a shell command into words, and
checks file names only where a command takes a file, and -a only among the
options of `git commit`. Search patterns, messages and here-documents are text.

Reads the command from stdin. Prints the first violation, or nothing:
    read        a command reads a secret file
    write       a command writes to a protected path
    commit-all  git commit -a / --all
Any exit code other than 0 means that the command could not be checked.

This is a deny-list, not a sandbox: programs in other languages (python -c,
awk and sed scripts) are not examined.
"""

import re
import sys
from posixpath import normpath

START = r"(?:^|[^\w.-])"
END = r"(?!\w)"
CREDENTIAL_DIR = r"(?:\.ssh|\.gnupg|\.aws|\.config/gcloud)/"
SECRET = re.compile(
    rf"{START}(?:\.env|\.netrc|\.npmrc|\.pgpass|id_rsa|id_ed25519|id_ecdsa|id_dsa|CLAUDE\.local\.md){END}"
    rf"|\.(?:pem|key|p12|pfx){END}|{CREDENTIAL_DIR}"
)
PROTECTED = re.compile(
    rf"{START}(?:\.env{END}|\.mcp\.json{END}|\.git/)"
    rf"|\.claude/(?:(?:hooks|statusline)/|settings(?:\.local)?\.json)|{CREDENTIAL_DIR}"
)
# Template env files hold no secrets, so reading them is allowed.
TEMPLATE = re.compile(rf"\.env(?:\.[\w-]+)*\.(?:example|sample|template|dist){END}")

GREP = {"grep", "egrep", "fgrep", "rg", "ag"}
AWK = {"awk", "gawk"}
READERS = GREP | AWK | set(
    "cat tac nl head tail less more view bat batcat sed cut od xxd hexdump strings"
    " base64 base32 sort uniq rev wc cmp diff tr".split()
)
WRITERS = {"tee", "dd", "truncate", "install", "cp", "mv", "ln"}
SHELLS = {"sh", "bash", "zsh", "dash", "ksh", "fish", "su", "ssh"}
PRINTERS = {"echo", "printf"}
KNOWN = READERS | WRITERS | SHELLS | PRINTERS | {"eval"}

# Commands whose first operand is a pattern or a script, unless an option gives
# it: (options with the pattern, options with a file of patterns, other options
# that take a value). An option missing here makes the check stricter.
PATTERN_OPTIONS = {
    "grep": ({"-e", "--regexp"}, {"-f", "--file"},
             {"-A", "-B", "-C", "-D", "-d", "-m", "--after-context", "--before-context", "--context",
              "--max-count", "--include", "--exclude", "--exclude-dir"}),
    "rg": ({"-e", "--regexp"}, {"-f", "--file"},
           {"-A", "-B", "-C", "-E", "-G", "-M", "-T", "-g", "-j", "-m", "-r", "-t", "--after-context",
            "--before-context", "--context", "--glob", "--iglob", "--max-count", "--replace", "--type"}),
    "sed": ({"-e", "--expression"}, {"-f", "--file"}, {"-l", "--line-length"}),
    "awk": ({"-e", "--source"}, {"-f", "--file"}, {"-F", "-v", "--field-separator", "--assign"}),
}
PATTERN_OPTIONS.update({"ag": PATTERN_OPTIONS["rg"], "gawk": PATTERN_OPTIONS["awk"],
                        "egrep": PATTERN_OPTIONS["grep"], "fgrep": PATTERN_OPTIONS["grep"]})

COMMIT_VALUES = {"--message", "--file", "--author", "--date", "--template", "--reuse-message",
                 "--reedit-message", "--fixup", "--squash", "--cleanup", "--trailer", "--pathspec-from-file"}
GIT_VALUES = {"-C", "-c", "--git-dir", "--work-tree", "--namespace", "--exec-path", "--config-env"}

ASSIGNMENT = re.compile(r"([A-Za-z_]\w*)\+?=(.*)", re.S)
VARIABLE = re.compile(r"\$\{?([A-Za-z_]\w*)")
# Runs of characters without a meaning to the shell, in a word and in quotes.
PLAIN = re.compile(r"""[^\s;&|()<>'"\\$`]+""")
PLAIN_QUOTED = re.compile(r"""[^"\\$`}]+""")


class Violation(Exception):
    pass


class Word:
    """A word without its quotes. `subs` holds the parsed code of each command
    substitution in it, which `text` shows as `$()`. `streams` holds the code of
    `<(...)` and `>(...)`, whose output is content and never a file name."""

    def __init__(self, text="", subs=()):
        self.text = text
        self.subs = list(subs)
        self.streams = []


class Command:
    def __init__(self, stdin=()):
        self.words = []
        self.redirects = []       # (operator, Word)
        self.stdin = list(stdin)  # Words: here-documents and here-strings


class Parser:
    """Splits shell code into pipelines, which are lists of Commands."""

    def __init__(self, code):
        self.code = code
        self.pos = 0
        self.heredocs = []  # (Command, delimiter, literal, strip tabs)

    def at(self, text):
        return self.code.startswith(text, self.pos)

    def parse(self, nested=False):
        """Parses up to the end or, if nested, past the closing parenthesis."""
        pipelines = [[Command()]]
        depth = 0
        piped = False
        while self.pos < len(self.code):
            command = pipelines[-1][-1]
            char = self.code[self.pos]
            if char in " \t\r":
                self.pos += 1
            elif self.at("\\\n"):
                self.pos += 2
            elif char == "#":
                end = self.code.find("\n", self.pos)
                self.pos = len(self.code) if end < 0 else end
            elif char == "\n":
                self.pos += 1
                self.read_heredocs()
                # A newline after `|` continues the pipeline.
                if not piped:
                    pipelines.append([Command()])
            elif self.at("((") and not command.words:
                piped = False
                command.words.append(self.arithmetic())
            elif char in "()":
                self.pos += 1
                if char == ")" and nested and depth == 0:
                    return pipelines
                depth = depth + 1 if char == "(" else max(0, depth - 1)
                # A group shares the pipeline: `(echo a) | xargs cat`.
                pipelines[-1].append(Command())
            elif self.at("&>") or (char in "<>" and not self.at("<(") and not self.at(">(")):
                piped = False
                self.redirect(command)
            elif char in ";&|":
                operator = re.compile(r"\|\||\|&|&&|[;&|]").match(self.code, self.pos)[0]
                self.pos += len(operator)
                piped = operator in ("|", "|&")
                if piped:
                    pipelines[-1].append(Command())
                else:
                    pipelines.append([Command()])
            else:
                piped = False
                word = self.word()
                # Digits right before a redirect are a file descriptor.
                if not (word.text.isdigit() and self.code[self.pos:self.pos + 1] in ("<", ">")):
                    command.words.append(word)
        self.read_heredocs()
        return pipelines

    def redirect(self, command):
        operator = re.compile(r"&>>?|<<<|<<-?|<>|<&|>>|>\||>&|[<>]").match(self.code, self.pos)[0]
        self.pos += len(operator)
        while self.pos < len(self.code) and (self.code[self.pos] in " \t" or self.at("\\\n")):
            self.pos += 2 if self.at("\\\n") else 1
        start = self.pos
        target = self.word()
        if operator in ("<<", "<<-"):
            literal = re.search(r"['\"\\]", self.code[start:self.pos]) is not None
            self.heredocs.append((command, target.text, literal, operator == "<<-"))
        elif operator == "<<<":
            command.stdin.append(target)
        else:
            command.redirects.append((operator, target))

    def read_heredocs(self):
        for command, delimiter, literal, strip in self.heredocs:
            lines = []
            while self.pos < len(self.code):
                end = self.code.find("\n", self.pos)
                end = len(self.code) if end < 0 else end
                line = self.code[self.pos:end]
                self.pos = end + 1
                if strip:
                    line = line.lstrip("\t")
                if line == delimiter:
                    break
                lines.append(line)
            body = "\n".join(lines)
            command.stdin.append(Word(body) if literal else Parser(body).quoted(None))
        self.heredocs = []

    def word(self):
        word = Word()
        while self.pos < len(self.code):
            char = self.code[self.pos]
            plain = PLAIN.match(self.code, self.pos)
            if plain:
                word.text += plain[0]
                self.pos = plain.end()
            elif self.at("<(") or self.at(">("):
                self.pos += 2
                word.streams.append(self.substitution())
            elif char in " \t\r\n;&|()<>":
                break
            elif char == "'":
                end = self.code.find("'", self.pos + 1)
                end = len(self.code) if end < 0 else end
                word.text += self.code[self.pos + 1:end]
                self.pos = end + 1
            elif self.at("$'"):
                self.pos += 2
                self.ansi_quoted(word)
            elif char == '"' or self.at('$"'):
                self.pos += 1 if char == '"' else 2
                self.quoted('"', word)
            elif char == "\\":
                if not self.at("\\\n"):
                    word.text += self.code[self.pos + 1:self.pos + 2]
                self.pos += 2
            elif not self.expansion(word):
                word.text += char
                self.pos += 1
        return word

    def ansi_quoted(self, word):
        while self.pos < len(self.code) and self.code[self.pos] != "'":
            if self.code[self.pos] == "\\":
                self.pos += 1
                word.text += {"n": "\n", "t": "\t"}.get(self.code[self.pos:self.pos + 1],
                                                       self.code[self.pos:self.pos + 1])
            else:
                word.text += self.code[self.pos]
            self.pos += 1
        self.pos += 1

    def quoted(self, end, word=None):
        """Reads double-quoted text up to `end`; None reads to the end of the code."""
        word = word or Word()
        while self.pos < len(self.code):
            plain = PLAIN_QUOTED.match(self.code, self.pos)
            if plain:
                word.text += plain[0]
                self.pos = plain.end()
                continue
            char = self.code[self.pos]
            if char == end:
                self.pos += 1
                break
            if char == "\\" and self.code[self.pos + 1:self.pos + 2] in ("$", "`", '"', "\\", "\n"):
                if not self.at("\\\n"):
                    word.text += self.code[self.pos + 1]
                self.pos += 2
            elif not self.expansion(word):
                word.text += char
                self.pos += 1
        return word

    def expansion(self, word):
        """Reads a substitution or `${...}` at the current position, if there is one."""
        if self.at("$(("):
            self.pos += 1
            inner = self.arithmetic()
            word.text += "$()"
            word.subs += inner.subs
        elif self.at("$("):
            self.pos += 2
            word.text += "$()"
            word.subs.append(self.substitution())
        elif self.at("`"):
            match = re.compile(r"`((?:\\.|[^\\`])*)`?", re.S).match(self.code, self.pos)
            self.pos = match.end()
            word.text += "$()"
            word.subs.append(Parser(re.sub(r"\\([$`\\])", r"\1", match[1])).parse())
        elif self.at("${"):
            self.pos += 2
            word.text += "${"
            self.quoted("}", word)
            word.text += "}"
        else:
            return False
        return True

    def substitution(self):
        # A here-document of the outer command starts after the outer line.
        outer, self.heredocs = self.heredocs, []
        pipelines = self.parse(nested=True)
        self.heredocs = outer
        return pipelines

    def arithmetic(self):
        """Reads `((...))`, in which `<<` and `>` are operators on numbers."""
        word = Word()
        depth = 0
        while self.pos < len(self.code):
            if self.expansion(word):
                continue
            char = self.code[self.pos]
            depth += {"(": 1, ")": -1}.get(char, 0)
            word.text += char
            self.pos += 1
            if depth == 0:
                break
        # `((a); b)` is a subshell in a subshell.
        word.subs.append(Parser(word.text[1:-1]).parse())
        return word


class Checker:
    def __init__(self):
        self.variables = {}  # name: Words it can hold
        self.directory = ""

    def code(self, text):
        self.pipelines(Parser(text).parse())

    def pipelines(self, pipelines):
        for pipeline in pipelines:
            for index, command in enumerate(pipeline):
                self.command(command, pipeline[:index])

    def command(self, command, upstream):
        words = command.words
        self.assign(words, upstream)
        for word in words + [target for _, target in command.redirects] + command.stdin:
            for sub in word.subs + word.streams:
                self.pipelines(sub)

        for operator, target in command.redirects:
            if ">" in operator:
                self.file(target, "write")
            if "<" in operator:
                self.file(target, "read")

        self.git_commit(words)
        index, name = effective(words)
        if name is None:
            return
        before, args = words[:index], words[index + 1:]
        kinds = {access(name, args)} - {None}
        for kind in kinds:
            for word in files(name, args):
                self.file(word, kind)

        if name in ("eval", "ssh"):
            self.code(" ".join(word.text for word in args))
        if name in SHELLS:
            for text in command.stdin + [text for source in upstream for text in output(source)]:
                self.code(text.text)
            for position, option in enumerate(args[:-1], 1):
                if re.fullmatch(r"-[a-zA-Z]*c", option.text):
                    script = Parser(args[position].text).parse()
                    self.pipelines(script)
                    kinds = {access(name, args) for name, args in commands(script)} - {None}
                    for kind in kinds:
                        self.names(args[position + 1:], kind)
                    break

        runners = {base(word) for word in before}
        for kind in kinds:
            if runners & {"find", "xargs"}:
                self.names(searched(before), kind)
            if "xargs" in runners:
                self.listing(upstream + [Command(stdin=command.stdin)], kind)

    def assign(self, words, upstream):
        texts = [word.text for word in words]
        for word in words:
            match = ASSIGNMENT.fullmatch(word.text)
            if match:
                self.variables.setdefault(match[1], []).append(Word(match[2], word.subs))
        if "for" in texts[:2] and "in" in texts:
            start = texts.index("in")
            self.variables.setdefault(texts[start - 1], []).extend(words[start + 1:])
        if "read" in texts and upstream:
            for name in texts[texts.index("read") + 1:]:
                self.variables.setdefault(name, []).append(Word("", [[upstream]]))
        if texts[:1] in (["cd"], ["pushd"]) and len(texts) > 1:
            target = texts[-1]
            absolute = target[:1] in ("/", "~", "$", "-")
            self.directory = normpath(("" if absolute else self.directory) + target) + "/"

    def file(self, word, kind, seen=()):
        """Checks a word that names a file, or whose output names files."""
        self.name(word.text, kind)
        for sub in word.subs:
            for pipeline in sub:
                self.listing(pipeline, kind, seen)
        for name in VARIABLE.findall(word.text):
            if name not in seen:
                for value in self.variables.get(name, []):
                    self.file(value, kind, (*seen, name))

    def name(self, text, kind):
        candidates = [text]
        if self.directory and text[:1] not in ("/", "~", "-", "$"):
            candidates.append(self.directory + text)
        for candidate in candidates:
            if kind == "read":
                candidate = TEMPLATE.sub("ENVTPL", candidate)
            if (SECRET if kind == "read" else PROTECTED).search(candidate):
                raise Violation(kind)

    def listing(self, pipeline, kind, seen=()):
        """Checks a pipeline whose output is used as file names."""
        for command in pipeline:
            index, name = effective(command.words)
            words = searched(command.words)
            if name in PATTERN_OPTIONS:
                words = command.words[:index] + files(name, command.words[index + 1:])
            self.names(words, kind, seen)
            for text in command.stdin:
                self.names([Word(part) for part in text.text.split()], kind, seen)

    def names(self, words, kind, seen=()):
        for word in words:
            self.file(word, kind, seen)

    def git_commit(self, words):
        index, _ = effective(words)
        names = [base(word) for word in words[:index]]
        if "git" not in names:
            return
        texts = [word.text for word in words[names.index("git") + 1:]]
        while texts and texts[0].startswith("-"):
            del texts[:2 if texts[0] in GIT_VALUES else 1]
        if texts[:1] != ["commit"]:
            return
        options = iter(texts[1:])
        for option in options:
            if option == "--":
                return
            if option == "--all":
                raise Violation("commit-all")
            if option in COMMIT_VALUES:
                next(options, None)
            elif re.match(r"-[a-zA-Z]", option):
                # The rest of a cluster is the value of the first option that
                # takes one: `-am` is -a and -m, `-ma` is the message "a".
                flags = re.match(r"-([^mFCctuS]*)(.?)(.*)", option, re.S)
                if "a" in flags[1]:
                    raise Violation("commit-all")
                if flags[2] and flags[2] in "mFCct" and not flags[3]:
                    next(options, None)


def base(word):
    return word.text.rsplit("/", 1)[-1]


def effective(words):
    """Finds the first command that is known here, also after a prefix such as
    `if`, `timeout 5`, `xargs -0` or `docker exec app`."""
    for index, word in enumerate(words):
        if base(word) in KNOWN:
            return index, base(word)
    return len(words), None


def commands(pipelines):
    """Yields the name and arguments of each known command."""
    for pipeline in pipelines:
        for command in pipeline:
            index, name = effective(command.words)
            if name:
                yield name, command.words[index + 1:]


def searched(words):
    """Drops the paths that `find` leaves out: `-not -path './.git/*'`."""
    return [word for index, word in enumerate(words)
            if index < 2 or words[index - 2].text not in ("!", "-not")]


def access(name, args):
    if name in WRITERS:
        return "write"
    if name == "sed" and any(re.match(r"-[a-zA-Z]*i|--in-place", word.text) for word in args):
        return "write"
    return "read" if name in READERS else None


def files(name, args):
    """Returns the arguments that can be files: all, except patterns, scripts
    and option values. The operands of tr are characters."""
    if name == "tr":
        return []
    if name not in PATTERN_OPTIONS:
        return args
    pattern, pattern_file, other = PATTERN_OPTIONS[name]
    found, operands = [], []
    given = False
    rest = iter(args)
    for word in rest:
        text = word.text
        if text == "--":
            operands += rest
        elif not text.startswith("-") or text == "-":
            operands.append(word)
        elif text.startswith("--"):
            option, has_value, _ = text.partition("=")
            given |= option in pattern | pattern_file
            if option in pattern_file and not has_value:
                found += [value for value in [next(rest, None)] if value]
            elif option in pattern | other:
                if not has_value:
                    next(rest, None)
            else:
                found.append(word)
        else:
            for position, letter in enumerate(text[1:], 2):
                option = "-" + letter
                if name == "sed" and letter == "i":
                    break  # The rest is the suffix of the backup.
                if option in pattern | pattern_file | other:
                    given |= option not in other
                    value = Word(text[position:], word.subs) if text[position:] else next(rest, None)
                    if option in pattern_file and value:
                        found.append(value)
                    break
    return found + (operands if given else operands[1:])


def output(command):
    """Returns the texts that a command passes on: what echo or printf prints,
    and its here-documents."""
    index, name = effective(command.words)
    texts = list(command.stdin)
    if name in PRINTERS:
        texts.append(Word(" ".join(word.text for word in command.words[index + 1:]).replace("\\n", "\n")))
    return texts


def main():
    code = sys.stdin.buffer.read().decode("utf-8", "surrogateescape")
    try:
        Checker().code(code)
    except Violation as violation:
        print(violation)


if __name__ == "__main__":
    main()
