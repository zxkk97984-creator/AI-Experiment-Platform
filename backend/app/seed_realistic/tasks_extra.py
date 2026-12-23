# -*- coding: utf-8 -*-
"""扩展仿真题库族：由 tasks.py 传入注册函数 _t，保持单一题库注册表。"""
from __future__ import annotations


def register(_t):
    for th in (0, 5, 10):
        _t(key=f"count_below_{th}", title=f"统计小于 {th} 的元素个数", fn="count_below",
           solution=f"""def count_below(values):
    return sum(1 for x in values if x < {th})
""",
           description=f"统计整数列表中小于 {th} 的元素个数。",
           public=[[[1, 2, 3]], [[th - 1, th, th + 1]]],
           hidden=[[[]], [[th]], [[-10, 0, 10]], [[th - 2, th - 1]], [[100, 200]]],
           topic="循环与条件", tags=("循环", "条件判断", "计数"))
        _t(key=f"count_in_range_{th}", title=f"统计区间 [0, {th}] 内的元素个数", fn="count_in_range",
           solution=f"""def count_in_range(values):
    return sum(1 for x in values if 0 <= x <= {th})
""",
           description=f"统计整数列表中值在闭区间 [0, {th}] 内的元素个数。",
           public=[[[0, 1, 2, 3]], [[-1, 5]]],
           hidden=[[[]], [[0]], [[th]], [[-1, th + 1]], [[1, 2, 3, 4, 5, 6]]],
           topic="循环与条件", tags=("条件判断", "区间", "计数"))
    _t(key="count_value", title="统计指定值出现次数", fn="count_value",
       solution="""def count_value(values, target):
    return sum(1 for x in values if x == target)
""",
       description="统计列表中等于 target 的元素个数。",
       public=[[[1, 2, 1, 3], 1], [[], 0]],
       hidden=[[[1, 1, 1], 1], [[1, 2, 3], 4], [[0, 0], 0], [["a", "b", "a"], "a"]],
       topic="循环与条件", tags=("列表", "计数", "边界条件"))
    _t(key="sum_between", title="区间内元素求和", fn="sum_between",
       solution="""def sum_between(values, low, high):
    return sum(x for x in values if low <= x <= high)
""",
       description="返回列表中值在闭区间 [low, high] 内所有元素之和。",
       public=[[[1, 5, 10, 20], 5, 15], [[], 0, 10]],
       hidden=[[[-5, 0, 5], 0, 5], [[1, 2], 3, 4], [[10, 10, 10], 10, 10]],
       topic="循环与条件", tags=("条件判断", "区间", "求和"))
    _t(key="remove_spaces", title="删除字符串中的所有空格", fn="remove_spaces",
       solution="""def remove_spaces(text):
    return "".join(c for c in text if not c.isspace())
""",
       description="删除字符串中的所有空白字符（空格、制表符、换行），返回新字符串。",
       public=[["a b c"], ["  "]],
       hidden=[[""], ["abc"], ["a\tb\nc"], ["中 文 字 符"]],
       topic="字符串", tags=("字符串", "过滤", "清洗"))
    _t(key="swap_case", title="大小写互换", fn="swap_case",
       solution="""def swap_case(text):
    result = []
    for c in text:
        if "a" <= c <= "z":
            result.append(c.upper())
        elif "A" <= c <= "Z":
            result.append(c.lower())
        else:
            result.append(c)
    return "".join(result)
""",
       description="将字符串中的英文字母大写转小写、小写转大写，其他字符保持不变。",
       public=[["Hello World"], ["abc123"]],
       hidden=[[""], ["ABC"], ["aBc"], ["Python3.12"], ["中A文b"]],
       topic="字符串", tags=("字符串", "字符处理"))
    _t(key="count_digits_text", title="统计字符串中的数字字符个数", fn="count_digits_text",
       solution="""def count_digits_text(text):
    return sum(1 for c in text if c.isdigit())
""",
       description="统计字符串中数字字符 0-9 的个数。",
       public=[["abc123"], ["no digits"]],
       hidden=[[""], ["0"], ["2026-12-23"], ["a1b2c3"], ["中文123"]],
       topic="字符串", tags=("字符串", "遍历", "计数"))
    _t(key="count_consonants", title="统计辅音字母个数", fn="count_consonants",
       solution="""def count_consonants(text):
    return sum(1 for c in text.lower() if "a" <= c <= "z" and c not in "aeiou")
""",
       description="统计字符串中英文字母辅音（非 a/e/i/o/u 的字母）的个数，不区分大小写。",
       public=[["Hello"], ["AEIOU"]],
       hidden=[[""], ["bcdfg"], ["Python 3"], ["xyz"], ["a1b2c"]],
       topic="字符串", tags=("字符串", "条件判断", "计数"))
    _t(key="word_lengths", title="统计每个单词长度", fn="word_lengths",
       solution="""def word_lengths(text):
    return [len(w) for w in text.split()]
""",
       description="将句子按空白分词，返回每个单词长度组成的列表；空句子返回空列表。",
       public=[["I love Python"], [""]],
       hidden=[["   "], ["one"], ["a bb ccc"], ["  hi   there "]],
       topic="字符串", tags=("字符串", "分割", "列表推导式"))
    _t(key="starts_with_vowel", title="判断是否以元音开头", fn="starts_with_vowel",
       solution="""def starts_with_vowel(word):
    return bool(word) and word[0].lower() in "aeiou"
""",
       description="判断单词是否以元音字母 a/e/i/o/u 开头（忽略大小写）；空字符串返回 False。",
       public=[["apple"], ["banana"]],
       hidden=[[""], ["Orange"], ["rhythm"], ["AI"], ["x"]],
       topic="字符串", tags=("字符串", "条件判断", "边界条件"))
    _t(key="is_sorted_asc", title="判断列表是否升序", fn="is_sorted_asc",
       solution="""def is_sorted_asc(values):
    for i in range(1, len(values)):
        if values[i] < values[i - 1]:
            return False
    return True
""",
       description="判断列表是否按非递减顺序排列；空列表和单元素列表视为已排序。",
       public=[[[1, 2, 2, 3]], [[1, 3, 2]]],
       hidden=[[[]], [[5]], [[1, 1, 1]], [[3, 2]], [[-2, -1, 0]]],
       topic="列表", tags=("列表", "遍历", "边界条件"))
    _t(key="range_of_values", title="极差（最大值减最小值）", fn="range_of_values",
       solution="""def range_of_values(values):
    if not values:
        return None
    return max(values) - min(values)
""",
       description="返回数值列表的极差（最大值减最小值）；空列表返回 None。",
       public=[[[1, 5, 3]], [[4]]],
       hidden=[[[]], [[-2, 2]], [[10, 10, 10]], [[100, 0, 50]]],
       topic="统计计算", tags=("统计", "极差", "边界条件"))
    _t(key="adjacent_duplicate_pairs", title="统计相邻相等元素对", fn="adjacent_duplicate_pairs",
       solution="""def adjacent_duplicate_pairs(values):
    return sum(1 for i in range(1, len(values)) if values[i] == values[i - 1])
""",
       description="统计列表中有多少对相邻元素相等。",
       public=[[[1, 1, 2, 2, 2]], [[1, 2, 3]]],
       hidden=[[[]], [[5]], [[5, 5]], [[1, 1, 1, 1]], [["a", "b", "b"]]],
       topic="列表", tags=("列表", "遍历", "计数"))
    _t(key="count_greater_than_average", title="统计高于平均分的个数", fn="count_greater_than_average",
       solution="""def count_greater_than_average(scores):
    if not scores:
        return 0
    avg = sum(scores) / len(scores)
    return sum(1 for x in scores if x > avg)
""",
       description="统计成绩列表中严格高于平均分的元素个数；空列表返回 0。",
       public=[[[60, 70, 80, 90]], [[70, 70]]],
       hidden=[[[]], [[50]], [[100, 0, 0]], [[1, 2, 3, 4]], [[59, 60, 61]]],
       topic="统计计算", tags=("统计", "平均值", "条件判断"))
    _t(key="multiply_list", title="列表元素相乘", fn="multiply_list",
       solution="""def multiply_list(values, factor):
    return [x * factor for x in values]
""",
       description="将列表中每个元素乘以 factor，返回新列表。",
       public=[[[1, 2, 3], 2], [[], 5]],
       hidden=[[[0, -1], 3], [[1, 2], 0], [[2.5, 4], 2]],
       topic="列表", tags=("列表", "列表推导式"))
    _t(key="find_duplicates", title="找出列表中的所有重复元素", fn="find_duplicates",
       solution="""def find_duplicates(values):
    counts = {}
    for x in values:
        counts[x] = counts.get(x, 0) + 1
    result = []
    seen = set()
    for x in values:
        if counts[x] > 1 and x not in seen:
            seen.add(x)
            result.append(x)
    return result
""",
       description="返回列表中重复出现（至少 2 次）的不同元素，按首次出现顺序排列。",
       public=[[[1, 2, 1, 3, 2]], [[1, 2, 3]]],
       hidden=[[[]], [[7]], [[4, 4, 4]], [[1, 2, 2, 1]], [["a", "b", "a"]]],
       topic="列表", tags=("列表", "字典", "去重"))
    _t(key="elements_once", title="只出现一次的元素", fn="elements_once",
       solution="""def elements_once(values):
    counts = {}
    for x in values:
        counts[x] = counts.get(x, 0) + 1
    seen = set()
    result = []
    for x in values:
        if counts[x] == 1 and x not in seen:
            seen.add(x)
            result.append(x)
    return result
""",
       description="返回列表中恰好出现一次的元素，按首次出现顺序排列。",
       public=[[[1, 2, 1, 3]], [[1, 1]]],
       hidden=[[[]], [[5]], [[2, 2, 3, 4, 3]], [["a", "b", "c", "b"]]],
       topic="列表", tags=("列表", "字典", "计数"))
    _t(key="take_every_kth", title="每隔 k 个取一个元素", fn="take_every_kth",
       solution="""def take_every_kth(values, k):
    if k <= 0:
        return []
    return values[::k]
""",
       description="从列表下标 0 开始每隔 k 个位置取一个元素（取下标 0, k, 2k, ...）；k<=0 返回空列表。",
       public=[[[0, 1, 2, 3, 4, 5], 2], [[1, 2, 3], 1]],
       hidden=[[[], 2], [[1, 2, 3], 0], [[1, 2, 3], 5], [["a", "b", "c", "d"], 3]],
       topic="列表", tags=("列表", "切片", "边界条件"))
    _t(key="sum_even_indexed", title="偶数下标元素之和", fn="sum_even_indexed",
       solution="""def sum_even_indexed(values):
    return sum(values[i] for i in range(0, len(values), 2))
""",
       description="返回列表中下标为 0, 2, 4, ... 的元素之和。",
       public=[[[1, 2, 3, 4, 5]], [[]]],
       hidden=[[[5]], [[1, 10]], [[-1, 100, -2, 200]], [[2, 2, 2]]],
       topic="列表", tags=("列表", "下标", "求和"))
    _t(key="dict_value_sum", title="字典数值求和", fn="dict_value_sum",
       solution="""def dict_value_sum(mapping):
    total = 0
    for value in mapping.values():
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            total += value
    return total
""",
       description="返回字典中所有数值型 value 的总和（忽略非数值 value）。",
       public=[[{"a": 1, "b": 2}], [{}]],
       hidden=[[{"a": -1}], [{"a": 1, "b": "x", "c": 2}], [{"a": 0.5, "b": 0.5}], [{"a": True, "b": 3}]],
       topic="字典", tags=("字典", "遍历", "求和"))
    _t(key="filter_dict_by_value", title="筛选字典中值不小于阈值的项", fn="filter_dict_by_value",
       solution="""def filter_dict_by_value(mapping, threshold):
    return {k: v for k, v in mapping.items() if v >= threshold}
""",
       description="返回新字典，仅保留值大于等于 threshold 的键值对。",
       public=[[{"a": 1, "b": 5, "c": 3}, 3], [{}, 1]],
       hidden=[[{"x": -1}, 0], [{"x": 10}, 10], [{"a": 2, "b": 2}, 3]],
       topic="字典", tags=("字典", "过滤", "推导式"))
    _t(key="key_with_max_value", title="返回字典中值最大的键", fn="key_with_max_value",
       solution="""def key_with_max_value(mapping):
    if not mapping:
        return None
    best_key = None
    best_value = None
    for k, v in mapping.items():
        if best_value is None or v > best_value or (v == best_value and k < best_key):
            best_key, best_value = k, v
    return best_key
""",
       description="返回值最大的键；若最大值对应多个键，返回其中字典序最小的；空字典返回 None。",
       public=[[{"a": 1, "b": 3, "c": 2}], [{}]],
       hidden=[[{"x": -1, "y": -2}], [{"b": 5, "a": 5}], [{"k": 0}]],
       topic="字典", tags=("字典", "最大值", "边界条件"))
    _t(key="dict_keys_difference", title="两个字典的键差集", fn="dict_keys_difference",
       solution="""def dict_keys_difference(a, b):
    return sorted(set(a) - set(b))
""",
       description="返回在字典 a 中出现但不在字典 b 中出现的键，按字典序排序。",
       public=[[{"a": 1, "b": 2}, {"b": 3}], [{}, {"x": 1}]],
       hidden=[[{"a": 1}, {"a": 1}], [{"z": 1, "a": 2}, {}], [{"1": 1, "2": 2}, {"3": 3}]],
       topic="字典", tags=("字典", "集合", "差集"))
    _t(key="merge_record_lists", title="合并学生记录列表", fn="merge_record_lists",
       solution="""def merge_record_lists(a, b):
    by_id = {}
    order = []
    for row in list(a) + list(b):
        key = row.get("id")
        if key not in by_id:
            order.append(key)
            by_id[key] = dict(row)
        else:
            by_id[key].update(row)
    return [by_id[k] for k in order]
""",
       description="合并两个记录列表（按 id 去重；后出现的记录覆盖同 id 已有字段），保持首次出现顺序。",
       public=[[[{"id": 1, "score": 80}, {"id": 2, "score": 70}], [{"id": 2, "score": 95}, {"id": 3, "score": 60}]]],
       hidden=[[[], []], [[{"id": 1}], []], [[], [{"id": "a", "x": 1}]], [[{"id": 1, "x": 1}], [{"id": 1, "y": 2}]]],
       topic="数据处理", tags=("记录", "合并", "字典"))
    _t(key="binary_to_decimal", title="二进制字符串转十进制", fn="binary_to_decimal",
       solution="""def binary_to_decimal(bits):
    value = 0
    for ch in bits:
        if ch not in "01":
            return None
        value = value * 2 + (1 if ch == "1" else 0)
    return value
""",
       description="将只含 0/1 的二进制字符串转换为十进制整数；空字符串或含非法字符返回 None。",
       public=[["1011"], ["0"]],
       hidden=[[""], ["1"], ["11111111"], ["100000"], ["102"]],
       topic="数学", tags=("进制转换", "字符串", "边界条件"))
    _t(key="decimal_to_binary", title="十进制非负整数转二进制字符串", fn="decimal_to_binary",
       solution="""def decimal_to_binary(n):
    if n < 0:
        return None
    if n == 0:
        return "0"
    digits = []
    while n > 0:
        digits.append("1" if n % 2 else "0")
        n //= 2
    return "".join(reversed(digits))
""",
       description="将非负整数转换为不带前导零的二进制字符串；负数返回 None。",
       public=[[5], [0]],
       hidden=[[1], [8], [255], [-1], [1024]],
       topic="数学", tags=("进制转换", "循环", "边界条件"))
    _t(key="collatz_steps", title="冰雹猜想步数", fn="collatz_steps",
       solution="""def collatz_steps(n):
    if n <= 0:
        return None
    steps = 0
    while n != 1:
        if n % 2 == 0:
            n //= 2
        else:
            n = 3 * n + 1
        steps += 1
    return steps
""",
       description="对正整数 n 反复执行：偶数除以 2，奇数乘 3 加 1，返回变为 1 所需步数；n<=0 返回 None。",
       public=[[6], [1]],
       hidden=[[0], [2], [7], [27], [-3]],
       topic="循环与数学", tags=("循环", "数学", "边界条件"))
    _t(key="is_happy_number", title="快乐数判断", fn="is_happy_number",
       solution="""def is_happy_number(n):
    if n <= 0:
        return False
    seen = set()
    while n != 1 and n not in seen:
        seen.add(n)
        n = sum(int(c) ** 2 for c in str(n))
    return n == 1
""",
       description="不断将数字替换为各位数字平方和，若最终变为 1 则为快乐数，陷入循环则不是。",
       public=[[19], [2]],
       hidden=[[1], [7], [100], [0], [-1], [4]],
       topic="循环与数学", tags=("循环", "集合", "数学"))
    _t(key="fibonacci_list", title="生成前 n 个斐波那契数", fn="fibonacci_list",
       solution="""def fibonacci_list(n):
    result = []
    a, b = 0, 1
    for _ in range(n):
        result.append(a)
        a, b = b, a + b
    return result
""",
       description="返回包含斐波那契数列前 n 项（从 0, 1 开始）的列表；n<=0 返回空列表。",
       public=[[5], [0]],
       hidden=[[1], [2], [10], [-1]],
       topic="循环与数学", tags=("循环", "递推", "列表"))
    _t(key="pascal_row", title="杨辉三角第 n 行", fn="pascal_row",
       solution="""def pascal_row(n):
    if n < 0:
        return []
    row = [1]
    for _ in range(n):
        row = [1] + [row[i] + row[i + 1] for i in range(len(row) - 1)] + [1]
    return row
""",
       description="返回杨辉三角第 n 行（第 0 行为 [1]）；n<0 返回空列表。",
       public=[[3], [0]],
       hidden=[[1], [4], [-1], [6]],
       topic="数学", tags=("递推", "列表", "数学"))
    _t(key="max_profit_stock", title="股票买卖最大利润", fn="max_profit_stock",
       solution="""def max_profit_stock(prices):
    if len(prices) < 2:
        return 0
    lowest = prices[0]
    best = 0
    for price in prices[1:]:
        if price - lowest > best:
            best = price - lowest
        if price < lowest:
            lowest = price
    return best
""",
       description="给定每日价格列表，只能先买后卖一次，返回可获得的最大利润；不能获利返回 0。",
       public=[[[7, 1, 5, 3, 6, 4]], [[7, 6, 4, 3, 1]]],
       hidden=[[[]], [[5]], [[1, 2]], [[3, 2, 1]], [[2, 4, 1, 8]]],
       topic="贪心算法", tags=("贪心", "数组", "边界条件"))
    _t(key="remove_adjacent_duplicates", title="删除相邻重复字符", fn="remove_adjacent_duplicates",
       solution="""def remove_adjacent_duplicates(text):
    result = []
    for c in text:
        if not result or result[-1] != c:
            result.append(c)
    return "".join(result)
""",
       description="删除字符串中相邻且相同的重复字符，只保留一个；不同位置的重复字符保留。",
       public=[["aabbcc"], ["abba"]],
       hidden=[[""], ["a"], ["aaaa"], ["AaA"], ["abccba"]],
       topic="字符串", tags=("字符串", "栈", "去重"))
    _t(key="longest_common_prefix", title="最长公共前缀", fn="longest_common_prefix",
       solution="""def longest_common_prefix(words):
    if not words:
        return ""
    prefix = words[0]
    for word in words[1:]:
        while not word.startswith(prefix):
            prefix = prefix[:-1]
            if not prefix:
                return ""
    return prefix
""",
       description="返回字符串列表中所有字符串的最长公共前缀；空列表返回空字符串。",
       public=[[["flower", "flow", "flight"]], [["dog", "racecar", "car"]]],
       hidden=[[[]], [["single"]], [["a"]], [["", "abc"]], [["abc", "abc"]]],
       topic="字符串", tags=("字符串", "遍历", "边界条件"))
    _t(key="group_by_parity", title="按奇偶分组", fn="group_by_parity",
       solution="""def group_by_parity(values):
    even = [x for x in values if x % 2 == 0]
    odd = [x for x in values if x % 2 != 0]
    return {"even": even, "odd": odd}
""",
       description="将整数列表按奇偶分成两组，返回字典 {'even': [...], 'odd': [...]}，保持原顺序。",
       public=[[[1, 2, 3, 4]], [[]]],
       hidden=[[[0, -2]], [[1, 3, 5]], [[-1, 2, -3, 4]]],
       topic="字典", tags=("字典", "列表", "分组"))
    _t(key="mean_rounded_2", title="四舍五入到两位小数的均值", fn="mean_rounded_2",
       solution="""def mean_rounded_2(values):
    if not values:
        return None
    return round(sum(values) / len(values) + 1e-9, 2)
""",
       description="返回数值列表平均值并四舍五入到两位小数（空列表返回 None）。",
       public=[[[1, 2, 2]], [[2]]],
       hidden=[[[]], [[0.005, 0.005]], [[1, 2, 3, 4]], [[85, 90, 91]]],
       topic="统计计算", tags=("统计", "精度", "边界条件"))
    _t(key="count_positive_runs", title="统计连续正数段数", fn="count_positive_runs",
       solution="""def count_positive_runs(values):
    runs = 0
    in_run = False
    for x in values:
        if x > 0:
            if not in_run:
                runs += 1
                in_run = True
        else:
            in_run = False
    return runs
""",
       description="统计整数列表中连续正数片段的数量（例如 [1,2,-1,3] 有 2 段）。",
       public=[[[1, 2, -1, 3]], [[0, 0]]],
       hidden=[[[]], [[5]], [[-1, 2, 3, -4, 5, -6, 7, 8, 9]], [[1, -1, 2, -2]]],
       topic="循环与条件", tags=("循环", "状态机", "计数"))
    _t(key="partition_labels_count", title="三段式划分计数", fn="partition_labels_count",
       solution="""def partition_labels_count(values, low, high):
    low_count = mid_count = high_count = 0
    for x in values:
        if x < low:
            low_count += 1
        elif x > high:
            high_count += 1
        else:
            mid_count += 1
    return [low_count, mid_count, high_count]
""",
       description="将列表元素按区间划分为小于 low、位于 [low, high]、大于 high 三类，返回三个类别的数量列表。",
       public=[[[1, 5, 10], 3, 7], [[], 0, 1]],
       hidden=[[[-5, 0, 5, 10], 0, 5], [[1, 1], 1, 1], [[2, 8], 3, 7]],
       topic="循环与条件", tags=("条件判断", "分类", "计数"))
    _t(key="count_char_types", title="字符类型统计", fn="count_char_types",
       solution="""def count_char_types(text):
    letters = digits = spaces = others = 0
    for c in text:
        if c.isalpha():
            letters += 1
        elif c.isdigit():
            digits += 1
        elif c.isspace():
            spaces += 1
        else:
            others += 1
    return [letters, digits, spaces, others]
""",
       description="统计字符串中字母、数字、空白和其他字符的个数，返回 [字母数, 数字数, 空白数, 其他数]。",
       public=[["a1 b!"], [""]],
       hidden=[["   "], ["123"], ["中文A2"], ["\t\n!"]],
       topic="字符串", tags=("字符串", "遍历", "计数"))
    _t(key="min_max_pair_sum", title="排序后首尾配对的最大和", fn="min_max_pair_sum",
       solution="""def min_max_pair_sum(values):
    if not values:
        return 0
    ordered = sorted(values)
    return max(ordered[i] + ordered[-1 - i] for i in range((len(ordered) + 1) // 2))
""",
       description="将列表升序排列后，把第 i 小与第 i 大的元素配对（最多配到中间），返回所有配对和中的最大值。",
       public=[[[1, 2, 3, 4]], [[5, 1, 9]]],
       hidden=[[[]], [[7]], [[-1, 0, 1, 2]], [[4, 4, 4, 4]]],
       topic="列表", tags=("排序", "双指针", "数学"))
    _t(key="frequency_top_two", title="出现次数最多的两个元素差值", fn="frequency_top_two",
       solution="""def frequency_top_two(values):
    if not values:
        return None
    counts = {}
    for x in values:
        counts[x] = counts.get(x, 0) + 1
    ordered = sorted(counts.items(), key=lambda item: (-item[1], item[0]))
    if len(ordered) < 2:
        return None
    return ordered[1][1] - ordered[0][1]
""",
       description="返回出现次数第二多与第一多元素的次数之差（次数相同按元素升序）；不足两个不同元素返回 None。",
       public=[[[1, 1, 2, 3]], [[5, 5]]],
       hidden=[[[]], [[1, 1, 1, 2, 2, 3]], [["a", "b", "b", "c", "c"]], [[7, 8, 9]]],
       topic="哈希", tags=("哈希", "排序", "边界条件"))
    _t(key="sum_even_odd_diff", title="偶数之和减奇数之和", fn="sum_even_odd_diff",
       solution="""def sum_even_odd_diff(values):
    even = sum(x for x in values if x % 2 == 0)
    odd = sum(x for x in values if x % 2 != 0)
    return even - odd
""",
       description="返回整数列表中偶数之和减去奇数之和的差。",
       public=[[[1, 2, 3, 4]], [[]]],
       hidden=[[[1, 3]], [[-2, -3]], [[0]], [[10, 11, 12]]],
       topic="循环与条件", tags=("循环", "求和", "条件判断"))
    _t(key="is_armstrong", title="水仙花数（自幂数）判断", fn="is_armstrong",
       solution="""def is_armstrong(n):
    if n < 0:
        return False
    s = str(n)
    power = len(s)
    return sum(int(c) ** power for c in s) == n
""",
       description="判断非负整数 n 是否等于其各位数字的位数次幂之和；负数返回 False。",
       public=[[153], [123]],
       hidden=[[0], [1], [370], [9474], [-153]],
       topic="循环与数学", tags=("数学", "数字处理", "边界条件"))
    _t(key="reverse_list_pairs", title="两两交换相邻元素", fn="reverse_list_pairs",
       solution="""def reverse_list_pairs(values):
    result = list(values)
    for i in range(0, len(result) - 1, 2):
        result[i], result[i + 1] = result[i + 1], result[i]
    return result
""",
       description="将列表中相邻两个元素两两交换（下标 0 与 1、2 与 3……），若长度为奇数最后一个不动。",
       public=[[[1, 2, 3, 4]], [[1, 2, 3]]],
       hidden=[[[]], [[1]], [[1, 2]], [["a", "b", "c", "d", "e"]]],
       topic="列表", tags=("列表", "交换", "边界条件"))
    _t(key="two_sum_sorted_exists", title="有序列表中是否存在两数之和为目标值", fn="two_sum_sorted_exists",
       solution="""def two_sum_sorted_exists(values, target):
    left, right = 0, len(values) - 1
    while left < right:
        total = values[left] + values[right]
        if total == target:
            return True
        if total < target:
            left += 1
        else:
            right -= 1
    return False
""",
       description="给定升序整数列表与目标值 target，判断是否存在两个不同下标的元素之和等于 target。",
       public=[[[1, 2, 4, 7], 6], [[1, 2], 5]],
       hidden=[[[], 0], [[1], 1], [[1, 2, 3], 4], [[-3, 0, 3], 0], [[1, 1], 2]],
       topic="双指针", tags=("双指针", "查找", "边界条件"))
    _t(key="reverse_vowels", title="仅反转字符串中的元音字母", fn="reverse_vowels",
       solution="""def reverse_vowels(text):
    chars = list(text)
    vowels = "aeiouAEIOU"
    i, j = 0, len(chars) - 1
    while i < j:
        while i < j and chars[i] not in vowels:
            i += 1
        while i < j and chars[j] not in vowels:
            j -= 1
        chars[i], chars[j] = chars[j], chars[i]
        i += 1
        j -= 1
    return "".join(chars)
""",
       description="只反转字符串中的元音字母（a/e/i/o/u，保留各自大小写位置），辅音位置不变。",
       public=[["hello"], ["leetcode"]],
       hidden=[[""], ["a"], ["bcdf"], ["AaBbEe"], ["aiueo"]],
       topic="字符串", tags=("双指针", "字符串", "边界条件"))
    _t(key="count_k_difference_pairs", title="统计差为 k 的数对个数", fn="count_k_difference_pairs",
       solution="""def count_k_difference_pairs(values, k):
    if k < 0:
        return 0
    freq = {}
    for x in values:
        freq[x] = freq.get(x, 0) + 1
    count = 0
    for x in freq:
        if k == 0:
            count += freq[x] * (freq[x] - 1) // 2
        elif x + k in freq:
            count += freq[x] * freq[x + k]
    return count
""",
       description="统计列表中满足 |a-b|=k 的不同下标数对个数（相同值可配对，计数按下标对）。",
       public=[[[1, 2, 2, 1], 1], [[1, 3, 5], 2]],
       hidden=[[[], 1], [[1, 1, 1], 0], [[1, 2, 3], -1], [[1, 2, 3, 4], 2], [[0, 0], 0]],
       topic="哈希", tags=("哈希", "计数", "边界条件"))
    _t(key="validate_student_no", title="校验学号格式", fn="validate_student_no",
       solution="""def validate_student_no(value):
    if len(value) != 10 or not value.isdigit():
        return False
    year = int(value[:4])
    return 2000 <= year <= 2100
""",
       description="校验学号是否为 10 位数字且前 4 位表示 2000 到 2100 之间的年份。",
       public=[["2026010101"], ["2026A10101"]],
       hidden=[[""], ["20260101"], ["20260101011"], ["1999010101"], ["2100010101"]],
       topic="字符串", tags=("字符串", "校验", "边界条件"))
    _t(key="format_score_report", title="格式化单科成绩行", fn="format_score_report",
       solution="""def format_score_report(name, score):
    if score < 0 or score > 100:
        return "无效成绩"
    return f"{name}:{score:.1f}" + ("(不及格)" if score < 60 else "")
""",
       description="返回形如 '姓名:85.0' 的成绩文本；低于 60 分末尾追加 '(不及格)'；分数超出 0-100 返回 '无效成绩'。",
       public=[["张三", 85], ["李四", 59]],
       hidden=[["王五", 0], ["赵六", 100], ["钱七", -1], ["孙八", 101], ["周九", 60]],
       topic="字符串", tags=("字符串", "格式化", "边界条件"))
    _t(key="sort_by_absolute", title="按绝对值排序", fn="sort_by_absolute",
       solution="""def sort_by_absolute(values):
    return sorted(values, key=lambda x: (abs(x), x))
""",
       description="按元素绝对值升序排列；绝对值相同时负数在前，返回新列表。",
       public=[[[3, -2, 1]], [[-5, 5]]],
       hidden=[[[]], [[0]], [[-1, -2, -3]], [[2, -2, 1]]],
       topic="排序算法", tags=("排序", "自定义键", "边界条件"))
    _t(key="second_smallest", title="第二小的不同元素", fn="second_smallest",
       solution="""def second_smallest(values):
    unique = sorted(set(values))
    return unique[1] if len(unique) >= 2 else None
""",
       description="返回列表中第二小的不同元素；不存在返回 None。",
       public=[[[4, 1, 3, 1, 2]], [[5, 5]]],
       hidden=[[[]], [[7]], [[1, 2, 2, 3]], [[-3, -1, -2]], [[10, 20]]],
       topic="列表", tags=("列表", "排序", "边界条件"))
    _t(key="sum_digits_until_single", title="数位和归约到一位数", fn="sum_digits_until_single",
       solution="""def sum_digits_until_single(n):
    n = abs(n)
    while n >= 10:
        n = sum(int(c) for c in str(n))
    return n
""",
       description="反复计算各位数字之和直到结果小于 10，返回最终的一位数（负数先取绝对值）。",
       public=[[38], [0]],
       hidden=[[9], [10], [999], [-123], [123456]],
       topic="循环与数学", tags=("循环", "数字处理", "数学"))
    _t(key="matrix_multiply", title="矩阵乘法", fn="matrix_multiply",
       solution="""def matrix_multiply(a, b):
    if not a or not b or len(a[0]) != len(b):
        return None
    rows, cols, inner = len(a), len(b[0]), len(b)
    return [[sum(a[i][k] * b[k][j] for k in range(inner)) for j in range(cols)] for i in range(rows)]
""",
       description="计算二维矩阵乘法 A×B；维度不匹配或空矩阵返回 None。",
       public=[[[[1, 2], [3, 4]], [[5, 6], [7, 8]]], [[[], []], [[1]]]],
       hidden=[[[[1, 2, 3]], [[1], [2], [3]]], [[[1, 2], [3, 4]], [[1, 1, 1], [2, 2, 2]]], [[[1, 0], [0, 1]], [[-1, 2], [3, -4]]], [[[1]], [[1]]]],
       topic="矩阵", tags=("矩阵", "线性代数", "边界条件"))
    _t(key="normalize_list_l2", title="L2 归一化向量", fn="normalize_list_l2",
       solution="""def normalize_list_l2(values):
    if not values:
        return []
    norm = sum(x * x for x in values) ** 0.5
    if norm == 0:
        return [0.0 for _ in values]
    return [round(x / norm, 4) for x in values]
""",
       description="将数值向量按其 L2 范数归一化，结果保留 4 位小数；零向量返回全 0。",
       public=[[[3, 4]], [[0, 0]]],
       hidden=[[[]], [[5]], [[-3, -4]], [[1, 2, 2]]],
       topic="向量计算", tags=("向量", "归一化", "边界条件"))
    _t(key="mode_sorted", title="按出现次数排序元素", fn="mode_sorted",
       solution="""def mode_sorted(values):
    counts = {}
    for x in values:
        counts[x] = counts.get(x, 0) + 1
    return [x for x, _ in sorted(counts.items(), key=lambda item: (-item[1], item[0]))]
""",
       description="返回列表中所有不同元素，按出现次数降序排列；次数相同的按元素升序排列。",
       public=[[[1, 1, 2, 3, 3, 3]], [[]]],
       hidden=[[[5]], [["b", "a", "b", "a", "c"]], [[2, 2, 1, 1]]],
       topic="哈希", tags=("字典", "排序", "计数"))
    _t(key="count_weekday_sessions", title="统计连续达标天数", fn="count_weekday_sessions",
       solution="""def count_weekday_sessions(active_days):
    days = sorted(set(active_days))
    if not days:
        return 0
    best = current = 1
    for i in range(1, len(days)):
        if days[i] - days[i - 1] == 1:
            current += 1
        else:
            current = 1
        if current > best:
            best = current
    return best
""",
       description="给定活动日期序号列表（整数），返回最长连续递增天数（每天加 1 视为连续）。",
       public=[[[1, 2, 3, 5, 6]], [[1, 3, 5]]],
       hidden=[[[]], [[10]], [[1, 1, 2]], [[5, 4, 3]], [[1, 2, 4, 5, 6, 7]]],
       topic="算法", tags=("排序", "连续区间", "统计"))
    _t(key="score_to_grade", title="百分制转五级等级", fn="score_to_grade",
       solution="""def score_to_grade(score):
    if score < 0 or score > 100:
        return "无效"
    if score >= 90:
        return "A"
    if score >= 80:
        return "B"
    if score >= 70:
        return "C"
    if score >= 60:
        return "D"
    return "F"
""",
       description="按 90/80/70/60 分界将成绩转换为 A/B/C/D/F 等级；超出 0-100 返回 '无效'。",
       public=[[95], [59]],
       hidden=[[90], [89.9], [80], [70], [60], [-1], [101]],
       topic="条件判断", tags=("条件判断", "边界条件", "成绩转换"))
    _t(key="weighted_score", title="总评成绩计算", fn="weighted_score",
       solution="""def weighted_score(homework, lab, exam):
    return round(homework * 0.4 + lab * 0.3 + exam * 0.3, 2)
""",
       description="按平时作业 40%、实验 30%、期末 30% 计算总评成绩，保留 2 位小数。",
       public=[[80, 90, 70], [60, 60, 60]],
       hidden=[[0, 0, 0], [100, 100, 100], [55.5, 66.5, 77.5], [59, 61, 60]],
       topic="成绩统计", tags=("加权计算", "浮点", "成绩"))
    for ch in ("a", "e", "o", "1"):
        _t(key=f"count_specific_char_{ch}", title=f"统计字符 '{ch}' 出现次数", fn="count_specific_char",
           solution=f"""def count_specific_char(text):
    return text.count("{ch}")
""",
           description=f"统计字符串中字符 '{ch}' 出现的次数（区分大小写）。",
           public=[["banana" if ch == "a" else "hello world"], [""]],
           hidden=[["aaaa" if ch == "a" else "test string 123"], ["xyz"], ["AaAa"], ["不包含目标字符"]],
           topic="字符串", tags=("字符串", "计数", "遍历"))
    for step in (2, 3, 5):
        _t(key=f"sum_indices_step_{step}", title=f"每隔 {step} 个取一个并求和", fn="sum_indices_step",
           solution=f"""def sum_indices_step(values):
    return sum(values[::{step}])
""",
           description=f"从下标 0 开始每隔 {step} 个取一个元素并求和（下标 0, {step}, {2 * step}, ...）。",
           public=[[[1, 2, 3, 4, 5, 6]], [[]]],
           hidden=[[[5]], [[10, 20, 30]], [[-1, 2, -3, 4, -5]], [[1, 1, 1, 1, 1, 1]]],
           topic="列表", tags=("列表", "切片", "求和"))
    for k in (2, 3, 4):
        _t(key=f"take_last_k_{k}", title=f"取列表最后 {k} 个元素", fn="take_last_k",
           solution=f"""def take_last_k(values):
    return values[-{k}:] if len(values) >= {k} else list(values)
""",
           description=f"返回列表最后 {k} 个元素组成的新列表；长度不足 {k} 时返回整个列表的副本。",
           public=[[[1, 2, 3, 4, 5]], [[]]],
           hidden=[[[1]], [[1, 2]], [[1, 2, 3, 4, 5, 6]], [["a", "b", "c"]]],
           topic="列表", tags=("列表", "切片", "边界条件"))
    for divisor in (2, 3, 4, 5):
        _t(key=f"count_divisible_{divisor}", title=f"统计能被 {divisor} 整除的个数", fn="count_divisible",
           solution=f"""def count_divisible(values):
    return sum(1 for x in values if x % {divisor} == 0)
""",
           description=f"统计整数列表中能被 {divisor} 整除的元素个数（0 能被任何非零整数整除）。",
           public=[[[1, divisor, divisor * 2, 7]], [[]]],
           hidden=[[[0]], [[1, 2, 3, 4, 5]], [[-divisor, divisor, 1]], [[divisor * 5, divisor * 5 + 1]]],
           topic="循环与条件", tags=("循环", "取余", "计数"))
    for limit in (5, 10, 20):
        _t(key=f"sum_first_n_squares_{limit}", title=f"计算前 {limit} 个正整数的平方和", fn="sum_first_n_squares",
           solution=f"""def sum_first_n_squares():
    return sum(i * i for i in range(1, {limit + 1}))
""",
           description=f"计算 1^2 + 2^2 + ... + {limit}^2 的值。",
           public=[[]], hidden=[[]],
           topic="循环与数学", tags=("循环", "数学", "求和"))
    for limit in (10, 20, 30):
        _t(key=f"count_primes_up_to_{limit}", title=f"统计不超过 {limit} 的素数个数", fn="count_primes_up_to",
           solution=f"""def count_primes_up_to():
    count = 0
    for n in range(2, {limit + 1}):
        is_prime = True
        d = 2
        while d * d <= n:
            if n % d == 0:
                is_prime = False
                break
            d += 1
        if is_prime:
            count += 1
    return count
""",
           description=f"统计小于等于 {limit} 的正整数中素数的个数。",
           public=[[]], hidden=[[]],
           topic="循环与数学", tags=("数学", "素数", "循环"))
    for title_suffix, fn_name, sort_flag in (("升序", "unique_sorted_asc", False), ("降序", "unique_sorted_desc", True)):
        _t(key=f"unique_sorted_{'desc' if sort_flag else 'asc'}", title=f"去重并{title_suffix}排序", fn=fn_name,
           solution=f"""def {fn_name}(values):
    return sorted(set(values), reverse={sort_flag})
""",
           description=f"返回列表去重后的不同元素，并按{'降序' if sort_flag else '升序'}排列。",
           public=[[[3, 1, 3, 2]], [[]]],
           hidden=[[[5]], [[1, 1, 1]], [[-1, 2, -3]], [["b", "a", "b"]]],
           topic="列表", tags=("列表", "集合", "排序"))
    _t(key="concat_unique", title="拼接两个列表并去重", fn="concat_unique",
       solution="""def concat_unique(a, b):
    result = []
    seen = set()
    for x in list(a) + list(b):
        if x not in seen:
            seen.add(x)
            result.append(x)
    return result
""",
       description="按顺序拼接两个列表并删除重复元素（保留首次出现顺序）。",
       public=[[[1, 2], [2, 3]], [[], [1, 1]]],
       hidden=[[[], []], [[1, 1], [1, 1]], [["a"], ["b", "a"]]],
       topic="列表", tags=("列表", "去重", "拼接"))
    _t(key="intersection_sorted", title="两个列表的交集（升序）", fn="intersection_sorted",
       solution="""def intersection_sorted(a, b):
    return sorted(set(a) & set(b))
""",
       description="返回同时出现在两个列表中的不同元素，按升序排列。",
       public=[[[3, 1, 2], [2, 3, 4]], [[], [1]]],
       hidden=[[[1, 1], [1]], [[5], [6]], [["b", "a"], ["a", "c"]]],
       topic="列表", tags=("列表", "集合", "交集"))
    _t(key="symmetric_difference_sorted", title="两个列表的对称差", fn="symmetric_difference_sorted",
       solution="""def symmetric_difference_sorted(a, b):
    return sorted(set(a) ^ set(b))
""",
       description="返回只出现在其中一个列表中的元素，按升序排列。",
       public=[[[1, 2, 3], [2, 3, 4]], [[], [2]]],
       hidden=[[[], []], [[1, 2], [1, 2]], [[1, 1, 2], [2, 3]]],
       topic="列表", tags=("列表", "集合", "差集"))
    _t(key="count_negative_runs", title="统计连续负数段数", fn="count_negative_runs",
       solution="""def count_negative_runs(values):
    runs = 0
    in_run = False
    for x in values:
        if x < 0:
            if not in_run:
                runs += 1
                in_run = True
        else:
            in_run = False
    return runs
""",
       description="统计整数列表中连续负数片段的数量。",
       public=[[[-1, -2, 1, -3]], [[1, 2]]],
       hidden=[[[]], [[-5]], [[-1, 0, -1, 0, -1]], [[-1, -2, -3]]],
       topic="循环与条件", tags=("循环", "状态机", "计数"))
    _t(key="alternating_sum", title="正负交替求和", fn="alternating_sum",
       solution="""def alternating_sum(values):
    return sum(x if i % 2 == 0 else -x for i, x in enumerate(values))
""",
       description="返回列表元素的正负交替和：第 0 项加、第 1 项减、第 2 项加，依次类推。",
       public=[[[1, 2, 3, 4]], [[]]],
       hidden=[[[5]], [[-1, -2]], [[10, 20, 30]], [[0, 0, 0]]],
       topic="列表", tags=("列表", "求和", "下标"))
    _t(key="cumulative_max", title="前缀最大值列表", fn="cumulative_max",
       solution="""def cumulative_max(values):
    if not values:
        return []
    result = [values[0]]
    for x in values[1:]:
        result.append(max(result[-1], x))
    return result
""",
       description="返回列表的前缀最大值：第 i 项为原列表前 i+1 项中的最大值。",
       public=[[[1, 3, 2, 5, 4]], [[]]],
       hidden=[[[5]], [[-3, -1, -2]], [[2, 2, 2]], [[10, 1, 20]]],
       topic="列表", tags=("列表", "前缀", "最大值"))
    _t(key="replace_none_with_zero", title="缺失值填零", fn="replace_none_with_zero",
       solution="""def replace_none_with_zero(values):
    return [0 if x is None else x for x in values]
""",
       description="将列表中的 None 替换为 0，其余元素保持不变，返回新列表。",
       public=[[[1, None, 3]], [[None, None]]],
       hidden=[[[]], [[0, None]], [[None, -1]], [[5, 5]]],
       topic="数据清洗", tags=("数据清洗", "缺失值", "列表"))
    _t(key="count_none_values", title="统计缺失值个数", fn="count_none_values",
       solution="""def count_none_values(values):
    return sum(1 for x in values if x is None)
""",
       description="统计列表中值为 None 的元素个数。",
       public=[[[1, None, None]], [[]]],
       hidden=[[[0, "", False]], [[None]], [[1, 2, 3]]],
       topic="数据清洗", tags=("数据清洗", "缺失值", "计数"))
    _t(key="clamp_scores", title="成绩截断到 0-100", fn="clamp_scores",
       solution="""def clamp_scores(scores):
    return [max(0, min(100, x)) for x in scores]
""",
       description="将成绩列表中的每个分数截断到 [0, 100] 区间，返回新列表。",
       public=[[[90, 105, -5]], [[]]],
       hidden=[[[0, 100]], [[-0.5, 100.5]], [[50, 49.9, 50.1]]],
       topic="成绩统计", tags=("数据清洗", "边界条件", "成绩"))
    _t(key="pass_rate", title="计算及格率", fn="pass_rate",
       solution="""def pass_rate(scores):
    if not scores:
        return 0.0
    passed = sum(1 for x in scores if x >= 60)
    return round(passed / len(scores), 4)
""",
       description="返回成绩列表中不低于 60 分的比例，保留 4 位小数；空列表返回 0.0。",
       public=[[[60, 59, 80]], [[]]],
       hidden=[[[59, 59]], [[60]], [[100, 0, 60, 0]], [[0, 0, 0, 0]]],
       topic="成绩统计", tags=("统计", "成绩", "边界条件"))
    _t(key="excellent_rate", title="计算优秀率", fn="excellent_rate",
       solution="""def excellent_rate(scores):
    if not scores:
        return 0.0
    excellent = sum(1 for x in scores if x >= 90)
    return round(excellent / len(scores), 4)
""",
       description="返回成绩列表中不低于 90 分的比例，保留 4 位小数；空列表返回 0.0。",
       public=[[[90, 89, 100]], [[]]],
       hidden=[[[89, 89]], [[90]], [[95, 92, 60, 50]], [[0, 0]]],
       topic="成绩统计", tags=("统计", "成绩", "边界条件"))
    _t(key="score_spread", title="最高分与最低分之差", fn="score_spread",
       solution="""def score_spread(scores):
    if not scores:
        return None
    return max(scores) - min(scores)
""",
       description="返回成绩列表的最高分与最低分之差；空列表返回 None。",
       public=[[[90, 75, 100]], [[60]]],
       hidden=[[[]], [[50, 50]], [[0, 100]], [[59, 60, 61]]],
       topic="成绩统计", tags=("统计", "成绩", "边界条件"))
    _t(key="distinct_count", title="不同元素个数", fn="distinct_count",
       solution="""def distinct_count(values):
    return len(set(values))
""",
       description="统计列表中不同元素的个数。",
       public=[[[1, 2, 2, 3]], [[]]],
       hidden=[[[5]], [[1, 1, 1]], [["a", "b", "a"]], [[0, -0, 1]]],
       topic="列表", tags=("集合", "去重", "边界条件"))
    _t(key="count_words_longer_than", title="统计长度超过阈值的单词数", fn="count_words_longer_than",
       solution="""def count_words_longer_than(text, limit):
    return sum(1 for w in text.split() if len(w) > limit)
""",
       description="统计句子中长度严格大于 limit 的单词个数。",
       public=[["a bb ccc dddd", 2], ["", 1]],
       hidden=[["all short", 5], ["one two three", 3], ["  spaced   out  ", 2]],
       topic="字符串", tags=("字符串", "分割", "条件判断"))
    _t(key="reverse_sentence_chars", title="逐词反转每个单词", fn="reverse_sentence_chars",
       solution="""def reverse_sentence_chars(text):
    return " ".join(w[::-1] for w in text.split())
""",
       description="将句子中每个单词各自反转（单词顺序不变），用单个空格连接。",
       public=[["abc def"], ["hello world"]],
       hidden=[[""], ["a"], ["  ab   cd  "], ["中文 测试"]],
       topic="字符串", tags=("字符串", "分割", "反转"))
    _t(key="is_subsequence", title="判断子序列", fn="is_subsequence",
       solution="""def is_subsequence(s, t):
    it = iter(t)
    return all(ch in it for ch in s)
""",
       description="判断字符串 s 是否为 t 的子序列（不要求连续，但保持相对顺序）。",
       public=[["abc", "ahbgdc"], ["axc", "ahbgdc"]],
       hidden=[["", ""], ["", "abc"], ["a", ""], ["a", "a"], ["ace", "abcde"]],
       topic="双指针", tags=("双指针", "字符串", "边界条件"))
    _t(key="majority_char", title="出现次数最多的字符", fn="majority_char",
       solution="""def majority_char(text):
    if not text:
        return ""
    counts = {}
    for c in text:
        if c.isspace():
            continue
        counts[c] = counts.get(c, 0) + 1
    if not counts:
        return ""
    best_count = max(counts.values())
    return min(c for c, n in counts.items() if n == best_count)
""",
       description="返回字符串中出现次数最多的非空格字符；并列时返回字符编码最小的；无有效字符返回空字符串。",
       public=[["abracadabra"], [""]],
       hidden=[["   "], ["a"], ["bbaa"], ["Hello World"]],
       topic="哈希", tags=("字典", "字符串", "计数"))
    _t(key="sum_two_largest", title="最大两个不同元素之和", fn="sum_two_largest",
       solution="""def sum_two_largest(values):
    unique = sorted(set(values), reverse=True)
    return sum(unique[:2]) if len(unique) >= 2 else None
""",
       description="返回列表中最大的两个不同元素之和；不足两个不同元素返回 None。",
       public=[[[5, 1, 5, 3]], [[7, 7]]],
       hidden=[[[]], [[1]], [[-1, -2, -3]], [[10, 10, 9, 8]]],
       topic="列表", tags=("列表", "排序", "边界条件"))
    _t(key="min_max_normalize_rounded", title="区间缩放到 0-100 分", fn="min_max_normalize_rounded",
       solution="""def min_max_normalize_rounded(values):
    if not values:
        return []
    lo, hi = min(values), max(values)
    if hi == lo:
        return [0.0 for _ in values]
    return [round((x - lo) / (hi - lo) * 100, 2) for x in values]
""",
       description="将数值列表线性缩放到 [0, 100]，结果保留 2 位小数；所有值相同时返回全 0.0。",
       public=[[[0, 5, 10]], [[3, 3]]],
       hidden=[[[]], [[10]], [[-10, 0, 10]], [[1, 2, 4]]],
       topic="数据预处理", tags=("归一化", "浮点", "边界条件"))
    _t(key="unique_in_order_count", title="去重后元素平均值", fn="unique_in_order_count",
       solution="""def unique_in_order_count(values):
    if not values:
        return None
    unique = list(dict.fromkeys(values))
    return round(sum(unique) / len(unique), 4)
""",
       description="对数值列表去重（保留首次出现）后计算平均值，保留 4 位小数；空列表返回 None。",
       public=[[[1, 2, 2, 3]], [[]]],
       hidden=[[[5]], [[2, 2, 2]], [[-1, 1, -1]], [[10, 20, 30, 20]]],
       topic="统计计算", tags=("统计", "去重", "边界条件"))
    _t(key="truncate_list", title="截断列表到指定长度", fn="truncate_list",
       solution="""def truncate_list(values, limit):
    if limit <= 0:
        return []
    return list(values[:limit])
""",
       description="返回列表前 limit 个元素的新列表；limit<=0 返回空列表。",
       public=[[[1, 2, 3, 4], 2], [[1, 2], 5]],
       hidden=[[[], 3], [[1, 2], 0], [[1, 2], -1], [[1, 2, 3], 3]],
       topic="列表", tags=("列表", "切片", "边界条件"))
    _t(key="count_words_starting_with", title="统计以指定字母开头的单词", fn="count_words_starting_with",
       solution="""def count_words_starting_with(text, letter):
    return sum(1 for w in text.split() if w and w[0].lower() == letter.lower())
""",
       description="统计句子中以指定字母开头的单词个数（不区分大小写）。",
       public=[["Apple banana apricot", "a"], ["", "a"]],
       hidden=[["Ant ant bee", "A"], ["one two three", "t"], ["   ", "x"]],
       topic="字符串", tags=("字符串", "分割", "条件判断"))
    _t(key="merge_sorted_unique", title="合并两个有序列表并去重", fn="merge_sorted_unique",
       solution="""def merge_sorted_unique(a, b):
    return sorted(set(a) | set(b))
""",
       description="合并两个升序列表，返回去重且升序排列的新列表。",
       public=[[[1, 3, 5], [2, 3, 6]], [[], [1, 1]]],
       hidden=[[[], []], [[1, 2], [2, 3]], [[-2, 0], [-1, 0]]],
       topic="列表", tags=("列表", "集合", "合并"))
    _t(key="array_difference_abs", title="相邻元素差的绝对值之和", fn="array_difference_abs",
       solution="""def array_difference_abs(values):
    return sum(abs(values[i] - values[i - 1]) for i in range(1, len(values)))
""",
       description="返回列表中相邻元素之差的绝对值之和；空列表或单元素返回 0。",
       public=[[[1, 4, 2, 5]], [[]]],
       hidden=[[[7]], [[-1, -3]], [[5, 5, 5]], [[10, 20, 30]]],
       topic="列表", tags=("列表", "遍历", "数学"))
    _t(key="count_increasing_triplets", title="严格递增的相邻三元组个数", fn="count_increasing_triplets",
       solution="""def count_increasing_triplets(values):
    return sum(1 for i in range(2, len(values)) if values[i - 2] < values[i - 1] < values[i])
""",
       description="统计列表中有多少个连续三个元素严格递增的三元组。",
       public=[[[1, 2, 3, 4, 2, 3]], [[3, 2, 1]]],
       hidden=[[[]], [[1, 2]], [[1, 2, 3]], [[1, 2, 2, 3]], [[-1, 0, 1, 2]]],
       topic="列表", tags=("列表", "遍历", "计数"))
    _t(key="median_filter_single", title="中位数平滑（窗口 3）", fn="median_filter_single",
       solution="""def median_filter_single(values):
    if not values:
        return []
    result = []
    n = len(values)
    for i in range(n):
        window = values[max(0, i - 1): min(n, i + 2)]
        result.append(sorted(window)[len(window) // 2])
    return result
""",
       description="对数值列表做窗口为 3 的中位数平滑（边界处使用实际可用元素），返回同长度列表。",
       public=[[[1, 100, 2, 3]], [[]]],
       hidden=[[[5]], [[1, 2]], [[3, 1, 2, 10, 5]], [[9, 9, 9, 9]]],
       topic="数据处理", tags=("平滑", "滑动窗口", "中位数"))
    _t(key="cumulative_product", title="前缀乘积", fn="cumulative_product",
       solution="""def cumulative_product(values):
    if not values:
        return []
    result = [values[0]]
    for x in values[1:]:
        result.append(result[-1] * x)
    return result
""",
       description="返回列表的前缀乘积：第 i 项为原列表前 i+1 项的乘积。",
       public=[[[1, 2, 3, 4]], [[]]],
       hidden=[[[5]], [[2, 0, 3]], [[-1, -2, 3]], [[1, 1, 1]]],
       topic="列表", tags=("列表", "前缀", "数学"))
    _t(key="mode_count", title="众数出现次数", fn="mode_count",
       solution="""def mode_count(values):
    if not values:
        return 0
    counts = {}
    for x in values:
        counts[x] = counts.get(x, 0) + 1
    return max(counts.values())
""",
       description="返回列表中出现次数最多的元素出现的次数；空列表返回 0。",
       public=[[[1, 2, 2, 3]], [[]]],
       hidden=[[[5]], [[1, 1, 1]], [["a", "b", "a"]]],
       topic="统计计算", tags=("统计", "字典", "边界条件"))
    _t(key="zip_sum_lists", title="等长列表逐项求和", fn="zip_sum_lists",
       solution="""def zip_sum_lists(a, b):
    if len(a) != len(b):
        return None
    return [x + y for x, y in zip(a, b)]
""",
       description="将两个等长数值列表逐项相加返回新列表；长度不一致返回 None。",
       public=[[[1, 2], [3, 4]], [[], []]],
       hidden=[[[1], [2, 3]], [[-1, 0], [1, 0]], [[0.5, 1.5], [1.5, 2.5]]],
       topic="列表", tags=("列表", "边界条件", "向量"))
    _t(key="closest_to_zero", title="最接近 0 的元素", fn="closest_to_zero",
       solution="""def closest_to_zero(values):
    if not values:
        return None
    return min(values, key=lambda x: (abs(x), -x))
""",
       description="返回列表中绝对值最小的元素；绝对值相同时返回较大的那个；空列表返回 None。",
       public=[[[3, -1, 2]], [[-5, 5]]],
       hidden=[[[]], [[0]], [[-10, 7, -2]], [[-3, -2, 2, 3]]],
       topic="列表", tags=("排序", "绝对值", "边界条件"))
    _t(key="repeat_string_list", title="重复字符串 n 次", fn="repeat_string_list",
       solution="""def repeat_string_list(text, n):
    if n <= 0:
        return []
    return [text] * n
""",
       description="返回包含 n 个重复文本的列表；n<=0 返回空列表。",
       public=[["ab", 3], ["x", 0]],
       hidden=[["a", 1], ["", 2], ["hello", -1]],
       topic="字符串", tags=("字符串", "列表", "边界条件"))
    _t(key="join_with_separator", title="用分隔符连接非空字符串", fn="join_with_separator",
       solution="""def join_with_separator(parts, sep):
    return sep.join(p for p in parts if p)
""",
       description="忽略空字符串后，用分隔符 sep 连接剩余字符串。",
       public=[[["a", "", "b", "c"], "-"], [[], ","]],
       hidden=[[["", ""], "/"], [["x"], "|"], [["a", "b"], ""]],
       topic="字符串", tags=("字符串", "连接", "过滤"))
    _t(key="extract_digits", title="提取字符串中的数字字符", fn="extract_digits",
       solution="""def extract_digits(text):
    return "".join(c for c in text if c.isdigit())
""",
       description="按原顺序拼接字符串中的所有数字字符，返回新字符串。",
       public=[["a1b2c3"], ["no digits"]],
       hidden=[[""], ["2026-12-23"], ["A0B0"], ["第3章第2节"]],
       topic="字符串", tags=("字符串", "过滤", "数字"))
    _t(key="count_upper_lower_diff", title="大写字母数减小写字母数", fn="count_upper_lower_diff",
       solution="""def count_upper_lower_diff(text):
    upper = sum(1 for c in text if "A" <= c <= "Z")
    lower = sum(1 for c in text if "a" <= c <= "z")
    return upper - lower
""",
       description="返回字符串中大写英文字母个数减去小写英文字母个数的差。",
       public=[["AbC"], ["abc"]],
       hidden=[[""], ["ABC"], ["aBcD"], ["123中文"]],
       topic="字符串", tags=("字符串", "计数", "条件判断"))
