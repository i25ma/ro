"""Brace / paren balance check for Swift sources.

Without a Swift compiler, the cheapest structural check is whether the
delimiters balance. This is not a parser — it strips string literals and
comments first so that delimiters inside them do not count.

Usage: python check_swift_braces.py [dir ...]
"""
import io
import os
import re
import sys

SYSTEM = re.compile(r'"(?:[^"\\]|\\.)*"|"""(?:.|\n)*?"""')


def strip_noise(text):
    """Remove string literals and comments."""
    # block comments
    text = re.sub(r"/\*.*?\*/", "", text, flags=re.S)
    # line comments
    text = re.sub(r"//[^\n]*", "", text)
    # string literals
    text = SYSTEM.sub('""', text)
    return text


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
