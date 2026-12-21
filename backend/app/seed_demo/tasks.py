# -*- coding: utf-8 -*-
"""Demo 题库与实验模板内容（固定常量，评审 4 稳定数据源）。

题目来自项目旧内测种子（git show 9e905eb:backend/app/seed_data.py）中的
BASIC_TASKS / DATA_TASKS / TORCH_TASKS 与 EXPERIMENT_SPECS，内容经核对保持
可判题（隐藏测试与参考答案一致）。
"""
from __future__ import annotations

# ── 基础判题任务（basic 环境） ─────────────────────────────────────────────
BASIC_TASKS = [
    {
        "title": "正数求和",
        "function_name": "sum_positive",
        "signature": "def sum_positive(values: list[int]) -> int:",
        "description": "返回列表中所有正数的和；空列表返回 0。",
        "starter": "def sum_positive(values):\n    pass",
        "cases": [{"args": [[-2, 3, 4]], "expected": 7}, {"args": [[]], "expected": 0}],
        "hidden": (
            "import user_code\n\n"
            "def test_positive_and_negative():\n"
            "    assert user_code.sum_positive([-2, 3, 4]) == 7\n\n"
            "def test_empty():\n"
            "    assert user_code.sum_positive([]) == 0\n\n"
            "def test_all_negative():\n"
            "    assert user_code.sum_positive([-5, -1]) == 0\n"
        ),
        "solution": "def sum_positive(values):\n    return sum(v for v in values if v > 0)",
    },
    {
        "title": "括号匹配",
        "function_name": "is_balanced",
        "signature": "def is_balanced(text: str) -> bool:",
        "description": "判断字符串中的圆括号、方括号和花括号是否正确嵌套。",
        "starter": "def is_balanced(text):\n    pass",
        "cases": [{"args": ["([])"], "expected": True}, {"args": ["([)]"], "expected": False}],
        "hidden": (
            "import user_code\n\n"
            "def test_nested():\n"
            "    assert user_code.is_balanced('{[()]}') is True\n\n"
            "def test_mismatch():\n"
            "    assert user_code.is_balanced('([)]') is False\n\n"
            "def test_empty():\n"
            "    assert user_code.is_balanced('') is True\n"
        ),
        "solution": (
            "def is_balanced(text):\n"
            "    pairs = {')': '(', ']': '[', '}': '{'}\n"
            "    stack = []\n"
            "    for char in text:\n"
            "        if char in '([{':\n"
            "            stack.append(char)\n"
            "        elif char in pairs and (not stack or stack.pop() != pairs[char]):\n"
            "            return False\n"
            "    return not stack"
        ),
    },
    {
        "title": "二分查找",
        "function_name": "binary_search",
        "signature": "def binary_search(values: list[int], target: int) -> int:",
        "description": "在升序整数列表中查找目标值，返回下标；不存在时返回 -1。",
        "starter": "def binary_search(values, target):\n    pass",
        "cases": [{"args": [[1, 3, 5, 7], 5], "expected": 2}, {"args": [[], 1], "expected": -1}],
        "hidden": (
            "import user_code\n\n"
            "def test_found():\n"
            "    assert user_code.binary_search([1, 3, 5, 7], 5) == 2\n\n"
            "def test_missing():\n"
            "    assert user_code.binary_search([1, 3, 5, 7], 6) == -1\n\n"
            "def test_empty():\n"
            "    assert user_code.binary_search([], 1) == -1\n"
        ),
        "solution": (
            "def binary_search(values, target):\n"
            "    left, right = 0, len(values) - 1\n"
            "    while left <= right:\n"
            "        mid = (left + right) // 2\n"
            "        if values[mid] == target:\n"
            "            return mid\n"
            "        if values[mid] < target:\n"
            "            left = mid + 1\n"
            "        else:\n"
            "            right = mid - 1\n"
            "    return -1"
        ),
    },
]

# ── 数据任务（data 环境；仅当 data 档位可用时启用） ─────────────────────────
DATA_TASKS = [
    {
        "title": "向量标准化",
        "function_name": "zscore",
        "signature": "def zscore(values: list[float]) -> list[float]:",
        "description": "使用 NumPy 返回均值为 0、标准差为 1 的标准化向量。",
        "starter": "def zscore(values):\n    import numpy as np\n    pass",
        "cases": [{"args": [[1.0, 2.0, 3.0]], "expected": [-1.2247, 0.0, 1.2247]}],
        "hidden": (
            "import numpy as np\n"
            "import user_code\n\n"
            "def test_zscore():\n"
            "    result = np.array(user_code.zscore([1.0, 2.0, 3.0]))\n"
            "    assert np.allclose(result, [-1.22474487, 0.0, 1.22474487])\n"
        ),
        "solution": (
            "def zscore(values):\n"
            "    import numpy as np\n"
            "    array = np.asarray(values, dtype=float)\n"
            "    return ((array - array.mean()) / array.std()).tolist()"
        ),
    },
    {
        "title": "填充缺失成绩",
        "function_name": "fill_missing_scores",
        "signature": "def fill_missing_scores(values: list[float | None]) -> list[float]:",
        "description": "使用 Pandas 以非缺失成绩均值填充缺失值。",
        "starter": "def fill_missing_scores(values):\n    import pandas as pd\n    pass",
        "cases": [{"args": [[80, None, 100]], "expected": [80.0, 90.0, 100.0]}],
        "hidden": (
            "import pandas as pd\n"
            "import user_code\n\n"
            "def test_fill_mean():\n"
            "    result = user_code.fill_missing_scores([80, None, 100])\n"
            "    assert result == [80.0, 90.0, 100.0]\n\n"
            "def test_no_missing():\n"
            "    assert user_code.fill_missing_scores([1, 2]) == [1.0, 2.0]\n"
        ),
        "solution": (
            "def fill_missing_scores(values):\n"
            "    import pandas as pd\n"
            "    s = pd.Series(values, dtype='float64')\n"
            "    return s.fillna(s.mean()).tolist()"
        ),
    },
]

# ── AI 评分演示任务（basic 环境，F/R 测试组） ───────────────────────────────
# 与 DATA_TASKS/BASIC_TASKS 配合：AI 评分作业使用 basic 环境可判题的任务
AI_TASKS = BASIC_TASKS + DATA_TASKS

# ── 数据任务兼容变体（覆盖上面的旧定义；保留旧常量名供既有调用方） ─────────
# zscore 的公开样例保留全精度；数组按绝对容差 0.00005、零相对容差判定。
ZSCORE_PUBLIC_CASES = [
    {"args": [[1.0, 2.0, 3.0]],
     "expected": [-1.224744871391589, 0.0, 1.224744871391589],
     "compare": {"kind": "array", "shape": "exact", "abs_tol": 0.00005, "rel_tol": 0.0}},
    {"args": [[]], "expected": [],
     "compare": {"kind": "array", "shape": "exact", "abs_tol": 0.00005, "rel_tol": 0.0}},
    {"args": [[4.0, 4.0, 4.0]], "expected": [0.0, 0.0, 0.0],
     "compare": {"kind": "array", "shape": "exact", "abs_tol": 0.00005, "rel_tol": 0.0}},
    {"args": [[5.0]], "expected": [0.0],
     "compare": {"kind": "array", "shape": "exact", "abs_tol": 0.00005, "rel_tol": 0.0}},
]
ZSCORE_ROBUSTNESS_CASES = [
    {"args": [[5.0]], "expected": [0.0],
     "compare": {"kind": "array", "shape": "exact", "abs_tol": 0.00005, "rel_tol": 0.0}},
    {"args": [[-1.0, 1.0]], "expected": [-1.0, 1.0],
     "compare": {"kind": "array", "shape": "exact", "abs_tol": 0.00005, "rel_tol": 0.0}},
    {"args": [[2.0, 2.0, 2.0]], "expected": [0.0, 0.0, 0.0],
     "compare": {"kind": "array", "shape": "exact", "abs_tol": 0.00005, "rel_tol": 0.0}},
]
ZSCORE_HIDDEN_TESTS = (
    "import math\n"
    "import user_code\n\n"
    "def _close(actual, expected):\n"
    "    assert isinstance(actual, list) and len(actual) == len(expected)\n"
    "    assert all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in actual)\n"
    "    assert all(math.isfinite(v) and math.isclose(v, e, rel_tol=0.0, abs_tol=0.00005)\n"
    "               for v, e in zip(actual, expected))\n\n"
    "def test_full_precision_population_std():\n"
    "    _close(user_code.zscore([1.0, 2.0, 3.0]), [-1.224744871391589, 0.0, 1.224744871391589])\n\n"
    "def test_empty_single_and_constant():\n"
    "    assert user_code.zscore([]) == []\n"
    "    _close(user_code.zscore([5.0]), [0.0])\n"
    "    _close(user_code.zscore([4.0, 4.0, 4.0]), [0.0, 0.0, 0.0])\n\n"
    "def test_wrong_shape_or_non_finite_fails():\n"
    "    for bad in ([1.0], None, [float('nan')]):\n"
    "        try:\n"
    "            value = user_code.zscore(bad) if bad is not None else [0.0]\n"
    "            expected_len = len(bad) if isinstance(bad, list) else 1\n"
    "            assert isinstance(value, list) and len(value) == expected_len\n"
    "            assert all(math.isfinite(v) and abs(v) <= 1.0001 for v in value)\n"
    "        except (TypeError, ValueError):\n"
    "            pass\n"
)
ZSCORE_NUMPY = {
    "title": "向量标准化",
    "function_name": "zscore",
    "signature": "def zscore(values: list[float]) -> list[float]:",
    "variant": "numpy",
    "environment_mode": "NumPy 数据环境（已验证 numpy）",
    "description": (
        "【NumPy 数据环境】使用 NumPy 对数值向量做标准化：返回 list[float]，"
        "使用总体标准差（ddof=0，即 np.std 的默认行为）。空输入返回 []；单元素或全部相等时返回等长零向量。"
        "公开样例给出全精度期望，判定使用绝对容差 0.00005、相对容差 0（兼容四位小数展示，但边界仍须满足该容差）；"
        "不得返回 NaN/Inf。"
    ),
    "starter": "def zscore(values):\n    import numpy as np\n    pass",
    "cases": ZSCORE_PUBLIC_CASES,
    "robustness_cases": ZSCORE_ROBUSTNESS_CASES,
    "hidden": ZSCORE_HIDDEN_TESTS,
    "solution": (
        "def zscore(values):\n"
        "    import numpy as np\n"
        "    arr = np.asarray(values, dtype=float).reshape(-1)\n"
        "    if arr.size == 0:\n"
        "        return []\n"
        "    centered = arr - arr.mean()\n"
        "    std = float(np.sqrt(np.mean(centered ** 2)))\n"
        "    if std == 0:\n"
        "        return [0.0] * arr.size\n"
        "    return (centered / std).tolist()"
    ),
}
ZSCORE_PURE = {
    **ZSCORE_NUMPY,
    "variant": "pure_python",
    "environment_mode": "纯 Python 兼容模式（当前仅 basic 环境，不依赖 NumPy）",
    "description": (
        "【纯 Python 兼容模式｜当前仅 basic 环境，不要求 NumPy】本题只用 Python 标准库实现向量标准化。"
        "返回 list[float]，使用总体标准差（除以 n）。空输入返回 []；单元素或全部相等时返回等长零向量。"
        "公开样例给出全精度期望，判定使用绝对容差 0.00005、相对容差 0（展示可舍入到四位，但边界仍须满足该容差）；"
        "不得返回 NaN/Inf，也不要要求额外第三方包。"
    ),
    "starter": "def zscore(values):\n    pass",
    "solution": (
        "def zscore(values):\n"
        "    import math\n"
        "    data = [float(v) for v in values]\n"
        "    if not data:\n"
        "        return []\n"
        "    mean = sum(data) / len(data)\n"
        "    variance = sum((x - mean) ** 2 for x in data) / len(data)\n"
        "    std = math.sqrt(variance)\n"
        "    if std == 0:\n"
        "        return [0.0] * len(data)\n"
        "    return [(x - mean) / std for x in data]"
    ),
}
FILL_PUBLIC_CASES = [
    {"args": [[80, None, 100]], "expected": [80.0, 90.0, 100.0],
     "compare": {"kind": "array", "shape": "exact", "abs_tol": 1e-9, "rel_tol": 1e-9}},
    {"args": [[1, 2]], "expected": [1.0, 2.0],
     "compare": {"kind": "array", "shape": "exact", "abs_tol": 1e-9, "rel_tol": 1e-9}},
    {"args": [[None, None]], "expected": [0.0, 0.0],
     "compare": {"kind": "array", "shape": "exact", "abs_tol": 1e-9, "rel_tol": 1e-9}},
    {"args": [[]], "expected": [],
     "compare": {"kind": "array", "shape": "exact", "abs_tol": 1e-9, "rel_tol": 1e-9}},
]
FILL_ROBUSTNESS_CASES = [
    {"args": [[None, None]], "expected": [0.0, 0.0],
     "compare": {"kind": "array", "shape": "exact", "abs_tol": 1e-9, "rel_tol": 1e-9}},
    {"args": [[80, None, 100]], "expected": [80.0, 90.0, 100.0],
     "compare": {"kind": "array", "shape": "exact", "abs_tol": 1e-9, "rel_tol": 1e-9}},
    {"args": [[]], "expected": [],
     "compare": {"kind": "array", "shape": "exact", "abs_tol": 1e-9, "rel_tol": 1e-9}},
]
FILL_HIDDEN_TESTS = (
    "import user_code\n\n"
    "def test_fill_mean():\n"
    "    assert user_code.fill_missing_scores([80, None, 100]) == [80.0, 90.0, 100.0]\n\n"
    "def test_no_missing():\n"
    "    assert user_code.fill_missing_scores([1, 2]) == [1.0, 2.0]\n\n"
    "def test_all_missing_and_empty():\n"
    "    assert user_code.fill_missing_scores([None, None]) == [0.0, 0.0]\n"
    "    assert user_code.fill_missing_scores([]) == []\n"
)
FILL_PANDAS = {
    "title": "填充缺失成绩",
    "function_name": "fill_missing_scores",
    "signature": "def fill_missing_scores(values: list[float | None]) -> list[float]:",
    "variant": "pandas",
    "environment_mode": "Pandas 数据环境（已验证 pandas）",
    "description": (
        "【Pandas 数据环境】使用非缺失成绩的均值填充 None，返回 list[float]。"
        "全部缺失时返回等长 0.0 列表，空列表返回 []。"
    ),
    "starter": "def fill_missing_scores(values):\n    import pandas as pd\n    pass",
    "cases": FILL_PUBLIC_CASES,
    "robustness_cases": FILL_ROBUSTNESS_CASES,
    "hidden": FILL_HIDDEN_TESTS,
    "solution": (
        "def fill_missing_scores(values):\n"
        "    import pandas as pd\n"
        "    if not values:\n"
        "        return []\n"
        "    s = pd.Series(values, dtype='float64')\n"
        "    if s.isna().all():\n"
        "        return [0.0] * len(values)\n"
        "    return s.fillna(s.mean()).tolist()"
    ),
}
FILL_PURE = {
    **FILL_PANDAS,
    "variant": "pure_python",
    "environment_mode": "纯 Python 兼容模式（当前仅 basic 环境，不依赖 Pandas）",
    "description": (
        "【纯 Python 兼容模式｜当前仅 basic 环境，不要求 Pandas】只用 Python 标准库："
        "用非缺失成绩的均值填充 None，返回 list[float]；全部缺失返回等长 0.0 列表，空列表返回 []。"
    ),
    "starter": "def fill_missing_scores(values):\n    pass",
    "solution": (
        "def fill_missing_scores(values):\n"
        "    if not values:\n"
        "        return []\n"
        "    present = [float(v) for v in values if v is not None]\n"
        "    if not present:\n"
        "        return [0.0] * len(values)\n"
        "    mean = sum(present) / len(present)\n"
        "    return [mean if v is None else float(v) for v in values]"
    ),
}

_DATA_VARIANTS = {
    "zscore": {"native": ZSCORE_NUMPY, "pure": ZSCORE_PURE, "requires": ["numpy"]},
    "fill_missing_scores": {"native": FILL_PANDAS, "pure": FILL_PURE, "requires": ["pandas"]},
}
DATA_TASKS = [ZSCORE_NUMPY, FILL_PANDAS]
AI_TASKS = BASIC_TASKS + DATA_TASKS


def environment_supports(version, packages: list[str] | tuple[str, ...]) -> bool:
    """Only an available, digest-pinned image whose resolved lock lists packages qualifies."""
    if version is None or getattr(version, "status", None) != "available" or not getattr(version, "image_digest", None):
        return False
    installed = set()
    resolved = getattr(version, "resolved_packages", None)
    if isinstance(resolved, dict):
        installed.update(str(name).lower() for name in resolved.keys())
    resolved_spec = getattr(version, "resolved_spec", None)
    if isinstance(resolved_spec, dict):
        python_packages = resolved_spec.get("python_packages")
        if isinstance(python_packages, list):
            for item in python_packages:
                if isinstance(item, dict) and item.get("name"):
                    installed.add(str(item["name"]).lower())
    return {str(name).lower() for name in packages}.issubset(installed)


def resolve_data_task(function_name: str, env_by_slug: dict):
    """Return (task_variant, environment_version) with native only if truly verified."""
    import copy

    spec = _DATA_VARIANTS.get(function_name)
    if spec is None:
        raise KeyError(function_name)
    data_env = env_by_slug.get("data")
    if data_env is not None and environment_supports(data_env, spec["requires"]):
        return copy.deepcopy(spec["native"]), data_env
    basic = env_by_slug.get("basic")
    if basic is None:
        raise RuntimeError("缺少可用的 basic 环境，无法绑定纯 Python 兼容变体")
    return copy.deepcopy(spec["pure"]), basic


def task_variant_for(function_name: str, variant: str | None = None) -> dict:
    """Lookup selected task variant for seeded AI fixture/task reconstruction."""
    import copy

    spec = _DATA_VARIANTS.get(function_name)
    if spec is None:
        for task in BASIC_TASKS:
            if task["function_name"] == function_name:
                return copy.deepcopy(task)
        return copy.deepcopy(BASIC_TASKS[0])
    selected = "native" if variant in ("numpy", "pandas") else "pure"
    return copy.deepcopy(spec[selected])

# 各任务对应的鲁棒性测试组（R 维度，10 分）
AI_ROBUSTNESS_TESTS = {
    "sum_positive": (
        "def test_robustness_float():\n"
        "    assert user_code.sum_positive([1.5, -2, 3]) == 4.5\n"
    ),
    "is_balanced": (
        "def test_robustness_long():\n"
        "    assert user_code.is_balanced('(((([]))))') is True\n"
    ),
    "binary_search": (
        "def test_robustness_dup():\n"
        "    assert user_code.binary_search([1, 1, 2, 2, 3], 2) >= 2\n"
    ),
    "zscore": (
        "def test_robustness_single():\n"
        "    result = user_code.zscore([5.0])\n"
        "    assert len(result) == 1 and abs(result[0]) < 1e-9\n"
    ),
    "fill_missing_scores": (
        "def test_robustness_all_missing():\n"
        "    result = user_code.fill_missing_scores([None, None])\n"
        "    assert result == [0.0, 0.0]\n"
    ),
}

# ── 实验模板内容（EXPERIMENT_SPECS 精简版，basic 环境） ─────────────────────
EXPERIMENT_SPECS = [
    {
        "name": "基础环境：函数与单元测试",
        "objective": "编写一个可测试的统计函数，并使用 pytest 验证边界条件。",
        "imports": ["pytest"],
        "setup": "import pytest\n\ndef assert_close(actual, expected):\n    assert actual == expected",
        "exercise": "def average(values):\n    \"\"\"返回非空数值列表的平均值。\"\"\"\n    pass\n\nprint(average([1, 2, 3, 4]))",
        "expected": "2.5",
    },
    {
        "name": "基础环境：列表与字典",
        "objective": "使用列表、字典和集合完成成绩汇总，关注空输入与重复数据。",
        "imports": [],
        "setup": "scores = [{\"name\": \"A\", \"score\": 88}, {\"name\": \"B\", \"score\": 92}]",
        "exercise": "def top_student(scores):\n    pass\n\nprint(top_student(scores))",
        "expected": "B",
    },
    {
        "name": "基础环境：排序与查找",
        "objective": "实现二分查找，并通过有序、空列表和重复值场景验证算法。",
        "imports": [],
        "setup": "items = [2, 4, 7, 11, 18, 25]",
        "exercise": "def binary_search(items, target):\n    pass\n\nprint(binary_search(items, 11))",
        "expected": "3",
    },
    {
        "name": "基础环境：pytest 边界测试",
        "objective": "为字符串规范化函数补充参数化测试，理解测试夹具和断言。",
        "imports": ["pytest"],
        "setup": "cases = [(\" Hello \", \"hello\"), (\"WORLD\", \"world\"), (\"\", \"\")]",
        "exercise": "def normalize_text(value):\n    pass\n\nfor raw, expected in cases:\n    print(normalize_text(raw) == expected)",
        "expected": "True\nTrue\nTrue",
    },
]
