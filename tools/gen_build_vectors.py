"""Generate the `golden/build/` input corpus.

This script only writes **inputs**. The expected values (`expect.sha256`,
`expect.json`) are produced by the Rust integration test
(`crates/ro-build/tests/golden_build.rs`) in "bless" mode:

    RO_BLESS=1 cargo test -p ro-build --test golden_build

Keeping the expectations machine-generated (rather than hand-copied) means a
behaviour change shows up as a *failing test with a diff*, not as a silently
updated hash file.

Run:  python tools/gen_build_vectors.py
"""

import io
import json
import os
import shutil
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
GOLDEN = os.path.join(ROOT, "golden", "build")


def write(rel, text):
    path = os.path.join(GOLDEN, rel)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with io.open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)
    return path


# ------------------------------------------------------------------ normal set
MINIMAL = """\
version: 1
sdks:
  - id: appsflyer
    requires: [consent]
"""

FULL_FIELDS = """\
version: 1
budgets:
  coldStartP95Ms: 1800
  initBudgetMs: 400
  sizeBudgetKb: 280
  initTimeoutMs: 250
consent:
  mode: cmp
  timeoutMs: 900
  onTimeout: deny
  onDeny: skip
  onRevoke: skip
sdks:
  - id: appsflyer
    adapter: ro-adapter-appsflyer-android
    priority: 10
    trigger: consent
    requires: [consent]
    dependsOn: []
    conditionTimeoutMs: 0
    onConditionTimeout: skip
    onMainThread: false
    timeoutMs: 200
    enabled: true
  - id: max
    adapter: ro-adapter-max-android
    priority: 20
    trigger: idle
    requires: [consent]
    dependsOn: []
    conditionTimeoutMs: 0
    onConditionTimeout: skip
    onMainThread: false
    timeoutMs: 300
    enabled: true
  - id: onesignal
    adapter: ro-adapter-onesignal-android
    priority: 30
    trigger: firstFrame
    requires: []
    dependsOn: []
    conditionTimeoutMs: 0
    onConditionTimeout: skip
    onMainThread: false
    timeoutMs: 150
    enabled: true
"""

INHERIT_BASE = """\
version: 1
budgets:
  coldStartP95Ms: 2000
  initBudgetMs: 350
  sizeBudgetKb: 300
  initTimeoutMs: 300
sdks:
  - id: appsflyer
    requires: [consent]
    trigger: consent
  - id: onesignal
    trigger: firstFrame
"""

INHERIT_CHILD = """\
extends: ./base.yaml
budgets:
  initBudgetMs: 400
sdks:
  - id: appsflyer
    trigger: firstFrame
  - id: max
    requires: [consent]
"""

CHAIN_BASE = """\
version: 1
sdks:
  - id: onesignal
    trigger: firstFrame
"""

CHAIN_TEAM = """\
extends: ./base.yaml
sdks:
  - id: max
    requires: [consent]
"""

CHAIN_GAME = """\
extends: ./team.yaml
sdks:
  - id: appsflyer
    requires: [consent]
"""

REQUIRES_LOGIN = """\
version: 1
sdks:
  - id: adjust
    trigger: firstFrame
    requires: [login]
    conditionTimeoutMs: 60000
    onConditionTimeout: skip
"""

CONDITION_TIMEOUT = """\
version: 1
sdks:
  - id: adjust
    trigger: firstFrame
    requires: [login]
    conditionTimeoutMs: 30000
    onConditionTimeout: init_anyway
"""

PRIORITY_ORDER = """\
version: 1
sdks:
  - id: onesignal
    priority: 30
    trigger: firstFrame
  - id: appsflyer
    priority: 10
    requires: [consent]
  - id: max
    priority: 20
    requires: [consent]
"""

DEPENDS_TOPO = """\
version: 1
sdks:
  - id: crashlytics
    priority: 40
    trigger: firstFrame
    dependsOn: [firebase_analytics]
  - id: firebase_analytics
    priority: 30
    trigger: firstFrame
    dependsOn: [onesignal]
  - id: onesignal
    priority: 20
    trigger: firstFrame
  - id: appsflyer
    priority: 10
    requires: [consent]
"""

# The plan used by the variant tests. Several sdks, so that shuffling the
# array order is a meaningful test.
VARIANT_BASE = """\
version: 1
sdks:
  - id: onesignal
    priority: 30
    trigger: firstFrame
  - id: appsflyer
    priority: 10
    requires: [consent]
  - id: max
    priority: 20
    requires: [consent]
"""

# ------------------------------------------------------------------- variants
V1_COMMENTS = """\
# a leading comment
version: 1
# a comment between keys
sdks:
  # a comment inside the list
  - id: onesignal
    priority: 30
    trigger: firstFrame
  - id: appsflyer
    priority: 10
    requires: [consent]
  - id: max
    priority: 20
    requires: [consent]
# a trailing comment
"""

V2_REINDENT = """\
version: 1
sdks:
    - id: onesignal
      priority: 30
      trigger: firstFrame
    - id: appsflyer
      priority: 10
      requires: [consent]
    - id: max
      priority: 20
      requires: [consent]
"""

V3_REORDER_KEYS = """\
sdks:
  - trigger: firstFrame
    priority: 30
    id: onesignal
  - requires: [consent]
    priority: 10
    id: appsflyer
  - priority: 20
    requires: [consent]
    id: max
version: 1
"""

V4_EXPLICIT_DEFAULTS = """\
version: 1
budgets:
  coldStartP95Ms: 2000
  initBudgetMs: 350
  sizeBudgetKb: 300
  initTimeoutMs: 300
consent:
  mode: att
  timeoutMs: 800
  onTimeout: deny
  onDeny: skip
  onRevoke: skip
sdks:
  - id: onesignal
    priority: 30
    trigger: firstFrame
    requires: []
    dependsOn: []
    conditionTimeoutMs: 0
    onConditionTimeout: skip
    onMainThread: false
    timeoutMs: 300
    enabled: true
  - id: appsflyer
    priority: 10
    trigger: firstFrame
    requires: [consent]
    dependsOn: []
    conditionTimeoutMs: 0
    onConditionTimeout: skip
    onMainThread: false
    timeoutMs: 300
    enabled: true
  - id: max
    priority: 20
    trigger: firstFrame
    requires: [consent]
    dependsOn: []
    conditionTimeoutMs: 0
    onConditionTimeout: skip
    onMainThread: false
    timeoutMs: 300
    enabled: true
"""

# V5: the same sdks, written in a different order. The canonical form must
# still sort them topologically, then by (priority, sdk_id).
V5_SHUFFLED = """\
version: 1
sdks:
  - id: max
    priority: 20
    requires: [consent]
  - id: onesignal
    priority: 30
    trigger: firstFrame
  - id: appsflyer
    priority: 10
    requires: [consent]
"""

# V8: exactly one field changed. The sha256 MUST differ - this is the reverse
# control that stops "canonicalisation" from degenerating into "everything maps
# to the same output".
V8_PRIORITY_CHANGE = """\
version: 1
sdks:
  - id: onesignal
    priority: 30
    trigger: firstFrame
  - id: appsflyer
    priority: 11
    requires: [consent]
  - id: max
    priority: 20
    requires: [consent]
"""

# --------------------------------------------------------------------- errors
ERRORS = {
    "e001_missing_version": """\
sdks:
  - id: appsflyer
""",
    "e002_unknown_field": """\
version: 1
notARealField: 42
sdks:
  - id: appsflyer
""",
    "e003_bad_enum": """\
version: 1
sdks:
  - id: appsflyer
    trigger: whenever
""",
    "e004_out_of_range": """\
version: 1
sdks:
  - id: appsflyer
    priority: 1000
""",
    "e005_duplicate_condition": """\
version: 1
sdks:
  - id: appsflyer
    requires: [consent, consent]
""",
    "e005_consent_init_anyway": """\
version: 1
sdks:
  - id: appsflyer
    requires: [consent]
    onConditionTimeout: init_anyway
""",
    "e006_dependency_cycle": """\
version: 1
sdks:
  - id: appsflyer
    dependsOn: [max]
  - id: max
    dependsOn: [appsflyer]
""",
    "e006_inherit_cycle": """\
extends: ./child.yaml
sdks:
  - id: appsflyer
""",
    "e007_inherit_not_found": """\
extends: ./does-not-exist.yaml
version: 1
sdks:
  - id: appsflyer
""",
    "e009_unknown_sdk_id": """\
version: 1
sdks:
  - id: definitely_not_an_sdk
""",
    "e010_adapter_missing": """\
version: 1
sdks:
  - id: appsflyer
    adapter: ro-adapter-nonexistent-android
""",
    "e010_adapter_mismatch": """\
version: 1
sdks:
  - id: appsflyer
    adapter: ro-adapter-max-android
""",
    "e011_budget_conflict": """\
version: 1
budgets:
  initBudgetMs: 100
  initTimeoutMs: 300
sdks:
  - id: appsflyer
""",
    "e012_duplicate_sdk_id": """\
version: 1
sdks:
  - id: appsflyer
  - id: appsflyer
""",
}


def main():
    if os.path.isdir(GOLDEN):
        shutil.rmtree(GOLDEN)
    os.makedirs(GOLDEN, exist_ok=True)

    # normal vectors
    write("v001_minimal/input.yaml", MINIMAL)
    write("v002_full_fields/input.yaml", FULL_FIELDS)
    write("v003_inherit_merged/base.yaml", INHERIT_BASE)
    write("v003_inherit_merged/input.yaml", INHERIT_CHILD)
    write("v004_requires_login/input.yaml", REQUIRES_LOGIN)
    write("v005_condition_timeout/input.yaml", CONDITION_TIMEOUT)
    write("v006_priority_order/input.yaml", PRIORITY_ORDER)
    write("v007_depends_on_topo/input.yaml", DEPENDS_TOPO)
    write("v008_inherit_chain/base.yaml", CHAIN_BASE)
    write("v008_inherit_chain/team.yaml", CHAIN_TEAM)
    write("v008_inherit_chain/input.yaml", CHAIN_GAME)

    # the parent of the variant family
    write("variants/v000_parent/input.yaml", VARIANT_BASE)

    write("variants/v001_comments/input.yaml", V1_COMMENTS)
    write("variants/v002_reindent/input.yaml", V2_REINDENT)
    write("variants/v003_reorder_keys/input.yaml", V3_REORDER_KEYS)
    write("variants/v004_explicit_defaults/input.yaml", V4_EXPLICIT_DEFAULTS)
    write("variants/v005_shuffled_sdks/input.yaml", V5_SHUFFLED)
    write("variants/v008_priority_change/input.yaml", V8_PRIORITY_CHANGE)

    # V6: the same base file reached through a different *relative* spelling.
    # NOTE: absolute paths in `extends` are rejected on purpose (E001) - a
    # build must not depend on where the machine put the file - so V6 tests the
    # path-spelling invariance instead. See golden/build/README.md.
    write("variants/v006_relative_extends/base.yaml", INHERIT_BASE)
    # The intermediate directory must exist for `./shared/../base.yaml` to
    # resolve on every platform.
    write("variants/v006_relative_extends/shared/base.yaml", INHERIT_BASE)
    write("variants/v006_relative_extends/input.yaml", """\
extends: ./shared/../base.yaml
budgets:
  initBudgetMs: 400
sdks:
  - id: appsflyer
    trigger: firstFrame
  - id: max
    requires: [consent]
""")

    # error vectors
    for name, text in ERRORS.items():
        write("errors/%s/input.yaml" % name, text)

    # E006 inheritance cycle needs the second file
    write("errors/e006_inherit_cycle/child.yaml", """\
extends: ./input.yaml
version: 1
sdks:
  - id: max
""")

    # E008: the inheritance chain has to be deeper than 8 levels.
    depth = 9
    for i in range(depth):
        nxt = "extends: ./l%d.yaml\n" % (i + 1) if i + 1 < depth else "version: 1\n"
        write("errors/e008_inherit_depth/l%d.yaml" % i, nxt + "sdks:\n  - id: appsflyer\n")
    write("errors/e008_inherit_depth/input.yaml", "extends: ./l0.yaml\n")

    # The manifest is consumed by the Rust test.
    manifest = {
        "normal": [
            "v001_minimal",
            "v002_full_fields",
            "v003_inherit_merged",
            "v004_requires_login",
            "v005_condition_timeout",
            "v006_priority_order",
            "v007_depends_on_topo",
            "v008_inherit_chain",
        ],
        # variant -> { parent: which vector it is compared against,
        #              relation: "same" (identical sha256) | "different" (must differ) }
        "variants": {
            "variants/v001_comments": {"parent": "variants/v000_parent", "relation": "same"},
            "variants/v002_reindent": {"parent": "variants/v000_parent", "relation": "same"},
            "variants/v003_reorder_keys": {"parent": "variants/v000_parent", "relation": "same"},
            "variants/v004_explicit_defaults": {"parent": "variants/v000_parent", "relation": "same"},
            "variants/v005_shuffled_sdks": {"parent": "variants/v000_parent", "relation": "same"},
            "variants/v008_priority_change": {"parent": "variants/v000_parent", "relation": "different"},
            # V6 belongs to the inheritance family: the same base file reached
            # through a different relative spelling.
            "variants/v006_relative_extends": {"parent": "v003_inherit_merged", "relation": "same"},
        },
        "errors": sorted(list(ERRORS.keys()) + ["e008_inherit_depth"]),
    }
    write("manifest.json", json.dumps(manifest, indent=2, ensure_ascii=False) + "\n")

    print("wrote the golden/build input corpus")
    return 0


if __name__ == "__main__":
    sys.exit(main())
