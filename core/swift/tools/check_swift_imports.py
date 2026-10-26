"""Static check: every `import X` in a Swift target must resolve to that
target's own name or one of its declared dependencies.

This catches the most common SwiftPM build error that cannot be caught
without a compiler: importing a module the target does not depend on.

Why it exists
-------------
The Swift toolchain is not available on every machine that touches this
repository (the Windows development box has no `swiftc`), so a wrong
`import` would otherwise only surface on a macOS CI run — long after the
code was written. This check is cheap, runs anywhere Python 3 does, and
turns that class of mistake into a local failure.

System modules (Foundation, Dispatch, XCTest, ...) are exempt: they are not
SwiftPM targets and never need to be declared as a dependency.
"""
import io
import os
import re
import sys

# Modules provided by the platform, never SwiftPM targets.
SYSTEM_MODULES = {
    "Foundation",
    "FoundationNetworking",
    "Dispatch",
    "XCTest",
    "Darwin",
    "Glibc",
    "CoreFoundation",
    "os",
    "Combine",
    "UIKit",
    "AppKit",
    "Security",
    "CryptoKit",
}

root = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
pkg = io.open(os.path.join(root, "Package.swift"), encoding="utf-8").read()

# --- parse targets -----------------------------------------------------------
targets = {}
for m in re.finditer(
    r'\.target\(name:\s*"([^"]+)"(?:\s*,\s*dependencies:\s*\[([^\]]*)\])?', pkg
):
    name, deps = m.group(1), m.group(2) or ""
    dep_names = set(re.findall(r'"([^"]+)"', deps))
    targets[name] = dep_names
for m in re.finditer(
    r'\.testTarget\(name:\s*"([^"]+)"(?:\s*,\s*dependencies:\s*\[([^\]]*)\])?', pkg
):
    name, deps = m.group(1), m.group(2) or ""
    dep_names = set(re.findall(r'"([^"]+)"', deps))
    targets[name] = dep_names

# --- map source dir -> target ------------------------------------------------
src_dirs = {}
for m in re.finditer(
    r'\.target\(\s*name:\s*"([^"]+)"[^)]*?path:\s*"([^"]+)"', pkg, re.S
):
    src_dirs[m.group(1)] = m.group(2)

problems = []
checked = 0
for name, deps in sorted(targets.items()):
    # locate the directory by convention: Sources/<Name> or Tests/<Name>
    candidates = [
        os.path.join(root, "Sources", name),
        os.path.join(root, "Tests", name),
    ]
    for d in candidates:
        if not os.path.isdir(d):
            continue
        for dirpath, _dirs, files in os.walk(d):
            for f in files:
                if not f.endswith(".swift"):
                    continue
                checked += 1
                path = os.path.join(dirpath, f)
                text = io.open(path, encoding="utf-8", errors="replace").read()
                for imp in re.findall(r"^\s*import\s+([A-Za-z_][A-Za-z0-9_]*)", text, re.M):
                    if imp in SYSTEM_MODULES:
                        continue
                    if imp == name or imp in deps:
                        continue
                    problems.append(
                        "%s imports %s but declares only %s"
                        % (os.path.relpath(path, root).replace("\\", "/"), imp,
                           sorted(deps) or ["<none>"])
                    )

print("targets parsed:", len(targets))
print("swift files scanned:", checked)
if problems:
    print("PROBLEMS: %d" % len(problems))
    for p in problems:
        print("  " + p)
    sys.exit(1)
print("OK: every import resolves to a declared dependency")
