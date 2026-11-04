#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""workflow 文件可解析性守卫。

⚠️ **这道门禁为什么存在（本仓真的踩过）**
------------------------------------------------
`.github/workflows/ci.yml` 里曾经有一行：

    - name: @ro/cocos 绑定包（跨端对账 + 包契约 + 变异自检）

`@` 在 YAML 里是**保留指示符**，**不能**作为 plain scalar 的开头
→ **整个 ci.yml 无法被 YAML 解析**。

后果是**静默**的、而且是**全线**的：

  * GitHub Actions 在**加载阶段**就拒绝这个 workflow →
    **一个作业都不会跑**，所有门禁（fmt / clippy / test / 边界断言…）全部失效；
  * 本地 `scripts/run-all.sh` 照常全绿 →
    **「本地绿」与「CI 绿」在结果上完全一样**，没有任何东西会告诉你两者不一致；
  * `git status` / `git log` 也看不出来 —— 那行字看起来完全正常。

→ 必须有一道**在本地就能跑**的守卫，盯住「workflow 文件能不能被加载」。

规则
----
  W1  `.github/workflows/` 下的每个 `*.yml` / `*.yaml` 都必须能被 YAML 解析
  W2  每个 workflow 必须有**非空**的 `jobs` 映射
      （能解析 ≠ 是有效 workflow；`jobs: {}` 加载了也什么都不跑）
  W3  **重复的映射键**必须报红
      （GitHub 的解析器对重复键是报错的；同一份 YAML 在本地「看着没事」）
  W4  **空集合必须报红**：一个 workflow 文件都没有 = 守卫空转，不算通过
  W5  解析器（PyYAML）缺失时：
        本机 → SKIP（这是**环境限制**，不是代码坏了）
        CI（`RO_WORKFLOW_REQUIRED=1`）→ **FAIL**（不许静默跳过）

⚠️ **本守卫是「下限」，不是「上限」**
   PyYAML 实现的是 YAML 1.1，GitHub 用的是它自己的解析器 ——
   所以「这里绿」**不能**推出「GitHub 一定能加载」。
   但反过来的方向是可靠的：**这里红 ⇒ GitHub 一定加载不了**，
   而这正是最贵的那种失败（整个 CI 静默失效）。
"""

from __future__ import annotations

import argparse
import os
import sys

WORKFLOW_DIR = os.path.join(".github", "workflows")


def _load_parser_module():
    """拿 PyYAML；拿不到就返回 None（由调用方决定 SKIP 还是 FAIL）。"""
    try:
        import yaml  # type: ignore
    except ImportError:
        return None
    return yaml


def _make_unique_key_loader(yaml):
    """一个对**重复映射键**报错的 loader。

    GitHub Actions 的解析器遇到重复键会报错；PyYAML 默认是「后者覆盖前者」，
    **静默**吞掉 —— 于是本地这份 YAML 看着没问题，GitHub 上加载失败。
    """

    class UniqueKeyLoader(yaml.SafeLoader):
        pass

    def construct_mapping(loader, node, deep=False):
        mapping = {}
        for key_node, value_node in node.value:
            key = loader.construct_object(key_node, deep=deep)
            try:
                duplicate = key in mapping
            except TypeError:
                # 键不可哈希 —— 交给 PyYAML 自己去报错，别在这里糊过去
                duplicate = False
            if duplicate:
                raise yaml.constructor.ConstructorError(
                    "while constructing a mapping",
                    node.start_mark,
                    "found duplicate key %r" % (key,),
                    key_node.start_mark,
                )
            mapping[key] = loader.construct_object(value_node, deep=deep)
        return mapping

    UniqueKeyLoader.add_constructor(
        yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG, construct_mapping)
    return UniqueKeyLoader


def check(root: str):
    """返回 (failures, checked, parser_missing)。"""
    yaml = _load_parser_module()
    if yaml is None:
        return [], 0, True

    workflows_dir = os.path.join(root, WORKFLOW_DIR)
    if not os.path.isdir(workflows_dir):
        return ["找不到目录 %s —— 这不是「仓库没有 workflow」，是**路径不对**"
                % WORKFLOW_DIR], 0, False

    names = sorted(
        n for n in os.listdir(workflows_dir)
        if n.endswith(".yml") or n.endswith(".yaml")
    )
    if not names:
        # 空集合必须判红 —— 「扫了 0 个文件」和「全部检查通过」在结果上长得一样。
        return ["%s 下**一个** workflow 文件都没有 —— 守卫空转了，这不算通过"
                % WORKFLOW_DIR], 0, False

    loader_cls = _make_unique_key_loader(yaml)
    failures = []
    for name in names:
        rel = os.path.join(WORKFLOW_DIR, name).replace("\\", "/")
        path = os.path.join(workflows_dir, name)
        try:
            with open(path, "rb") as fh:
                data = fh.read()
        except OSError as exc:
            failures.append("%s：读不了（%s）" % (rel, exc))
            continue

        try:
            doc = yaml.load(data.decode("utf-8"), Loader=loader_cls)
        except UnicodeDecodeError as exc:
            failures.append("%s：不是合法 UTF-8（%s）" % (rel, exc))
            continue
        except Exception as exc:  # yaml.YAMLError 及其子类
            mark = getattr(exc, "problem_mark", None)
            where = "" if mark is None else "（第 %d 行第 %d 列）" % (
                mark.line + 1, mark.column + 1)
            problem = getattr(exc, "problem", None) or str(exc).splitlines()[0]
            failures.append("%s：YAML 解析失败%s —— %s" % (rel, where, problem))
            continue

        if not isinstance(doc, dict):
            failures.append("%s：顶层不是映射（解析出来是 %s）"
                            % (rel, type(doc).__name__))
            continue

        jobs = doc.get("jobs")
        if jobs is None:
            failures.append("%s：没有 `jobs` —— 能解析不代表它是个 workflow"
                            % rel)
            continue
        if not isinstance(jobs, dict) or not jobs:
            failures.append("%s：`jobs` 是空的 —— 这个 workflow 加载了也什么都不跑"
                            % rel)
            continue

    return failures, len(names), False


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description="workflow 文件可解析性守卫")
    ap.add_argument("--root", required=True, help="仓库根目录")
    args = ap.parse_args(argv)

    root = os.path.abspath(args.root)
    print("[INFO] 扫描仓库：%s" % root)

    failures, checked, parser_missing = check(root)

    if parser_missing:
        required = os.environ.get("RO_WORKFLOW_REQUIRED", "").strip().lower()
        if required in ("1", "true", "yes"):
            print("[FAIL] 没有 PyYAML —— 在 CI 里这道门禁**不许**被跳过。"
                  "装上它：python3 -m pip install pyyaml", file=sys.stderr)
            return 1
        print("[SKIP] 没装 PyYAML，本机验不了 workflow 能不能被 YAML 解析"
              "（这是环境限制，不是代码坏了）")
        return 0

    if failures:
        print("[FAIL] workflow 文件检查发现 %d 处问题：" % len(failures),
              file=sys.stderr)
        for f in failures:
            print("       - %s" % f, file=sys.stderr)
        print(
            "[FAIL] workflow 文件加载不了 ⇒ **整个 CI 一个作业都不会跑**，"
            "而本地门禁照常全绿。修法见 tools/check_workflow_yaml.py 的规则说明。",
            file=sys.stderr,
        )
        return 1

    print("[PASS] workflow 文件检查通过（%d 个文件都能被 YAML 解析，且有 jobs）"
          % checked)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
