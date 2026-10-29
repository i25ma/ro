"""Brace / paren balance check for Swift sources.

Without a Swift compiler, the cheapest structural check is whether the
delimiters balance. This is not a parser — it removes string literals and
comments first so that delimiters inside them do not count.

Why a hand-written scanner (and not two regex passes)
----------------------------------------------------
The previous implementation stripped **block comments**, then **line
comments**, then **string literals** — three independent regex passes.

That order is wrong, and it was wrong in a way that produced a *false
alarm* on ordinary code:

    let endpoint = "https://example.com/ingest"

Step 2 (``//[^\\n]*``) sees the ``//`` **inside the string literal** and
deletes the rest of the line — including the closing quote. Step 3 then
finds an unterminated literal, leaves it alone, and the delimiter scan runs
over half a line of code. The result was "braces do not balance" on a file
that the Swift compiler happily accepts.

Two more defects in the same three lines:

* Swift **block comments nest** (``/* a /* b */ c */``). The old
  ``/\\*.*?\\*/`` regex is non-greedy, so it stopped at the **first**
  ``*/`` and left the tail of the comment in the text as if it were code.
* Newlines inside strings and block comments were **deleted**, so every
  reported line number after a multi-line literal was wrong.

A single left-to-right scan has none of these problems: at every position
it knows whether it is looking at code, a string, or a comment, and it
never has to guess. Newlines are kept so that reported line numbers stay
true to the original file.

Usage: python check_swift_braces.py [dir ...]
"""
import io
import os
import sys


def strip_noise(text):
    """Remove string literals and comments in a single pass.

    Newlines are preserved so that line numbers reported by :func:`check`
    refer to the original file.
    """
    out = []
    i = 0
    n = len(text)
    while i < n:
        ch = text[i]
        nxt = text[i + 1] if i + 1 < n else ""

        # ── multi-line string literal """…""" ─────────────────────────────
        if text.startswith('"""', i):
            end = text.find('"""', i + 3)
            end = n if end < 0 else end + 3
            out.append("\n" * text.count("\n", i, end))
            i = end
            continue

        # ── ordinary string literal "…" (with backslash escapes) ─────────
        if ch == '"':
            j = i + 1
            while j < n:
                if text[j] == "\\":
                    j += 2
                    continue
                if text[j] == '"':
                    j += 1
                    break
                j += 1
            out.append("\n" * text.count("\n", i, j))
            i = j
            continue

        # ── line comment //… ─────────────────────────────────────────────
        if ch == "/" and nxt == "/":
            while i < n and text[i] != "\n":
                i += 1
            continue

        # ── block comment /*…*/ (Swift allows **nested** ones) ──────────
        if ch == "/" and nxt == "*":
            depth = 1
            j = i + 2
            while j < n and depth > 0:
                if text.startswith("/*", j):
                    depth += 1
                    j += 2
                elif text.startswith("*/", j):
                    depth -= 1
                    j += 2
                else:
                    j += 1
            out.append("\n" * text.count("\n", i, j))
            i = j
            continue

        out.append(ch)
        i += 1
    return "".join(out)


def check(path):
    text = strip_noise(io.open(path, encoding="utf-8", errors="replace").read())
    stack = []
    pairs = {")": "(", "]": "[", "}": "{"}
    line = 1
    for ch in text:
        if ch == "\n":
            line += 1
        elif ch in "([{":
            stack.append((ch, line))
        elif ch in ")]}":
            if not stack:
                return "line %d: unexpected %r" % (line, ch)
            opener, oline = stack.pop()
            if opener != pairs[ch]:
                return "line %d: %r closes %r opened at line %d" % (line, ch, opener, oline)
    if stack:
        opener, oline = stack[-1]
        return "line %d: %r never closed" % (oline, opener)
    return None


def main(argv):
    roots = argv[1:] or [os.path.dirname(os.path.abspath(__file__)) + "/.."]
    files = []
    for root in roots:
        root = os.path.abspath(root)
        for dirpath, dirs, names in os.walk(root):
            dirs[:] = [d for d in dirs if d not in (".build", ".swiftpm")]
            for n in names:
                if n.endswith(".swift"):
                    files.append(os.path.join(dirpath, n))
    bad = []
    for f in sorted(files):
        err = check(f)
        if err:
            bad.append("%s: %s" % (os.path.relpath(f), err))
    print("swift files checked:", len(files))
    if bad:
        print("PROBLEMS: %d" % len(bad))
        for b in bad:
            print("  " + b)
        return 1
    print("OK: all delimiters balance")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
