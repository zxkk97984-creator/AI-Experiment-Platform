# -*- coding: utf-8 -*-
"""仿真题库：生成器自有、可信的编程任务模板。

每个任务包含题面、函数签名、起始代码、参考实现与公开/隐藏用例。
所有期望输出均由生成器自有参考实现（不执行任何外部/学生代码）在构建期计算，
并对每个错误变体真实求值以得到一致的逐例通过/失败结果。
"""
from __future__ import annotations

import copy
import json
import re
from dataclasses import dataclass, field
from typing import Any, Callable

RAW_TASKS: list[dict] = []


def _t(*, key: str, title: str, fn: str, solution: str, description: str,
       public: list[list], hidden: list[list], returns: str = "返回计算结果。",
       params: str = "", difficulty: str = "easy", tags: tuple[str, ...] = (),
       topic: str = "基础", notes: str = "", bugs: list[str] | None = None,
       starter: str | None = None, public_case_ids: list[str] | None = None) -> None:
    if not solution.startswith(f"def {fn}("):
        raise ValueError(f"solution 签名与函数名不一致: {key}")
    sig = solution.splitlines()[0].strip()
    param_text = params or sig[len(f"def {fn}("):-2] if sig.endswith("):") else params
    RAW_TASKS.append({
        "key": key, "title": title, "function_name": fn, "solution": solution.strip() + "\n",
        "starter": starter or (sig + "\n    pass\n"),
        "description": description, "params": param_text, "returns": returns,
        "public_args": public, "hidden_args": hidden, "difficulty": difficulty,
        "tags": list(tags) if tags else [topic, "Python"], "topic": topic, "notes": notes,
        "bugs": list(bugs or []), "signature": sig, "param_text": param_text,
    })


# ═══════════════════════════════════════════════════════════════════
# 基础语法 / 数值 / 条件 / 循环
# ═══════════════════════════════════════════════════════════════════

def _f_count_above():
    for th in (0, 5, 10, -3, 100):
        label = f"大于 {th}" if th >= 0 else f"大于 {th}（含负数）"
        _t(key=f"count_above_{th}", title=f"统计{label}的元素个数", fn="count_above",
           solution=f'''def count_above(values):
    count = 0
    for x in values:
        if x > {th}:
            count += 1
    return count
''',
           description=f"给定整数列表 values，统计其中严格大于 {th} 的元素个数。",
           returns="返回满足条件的元素个数（整数）。",
           public=[[[1, 2, 3]], [[-5, 0, 8, 12]]],
           hidden=[[[]], [[th]], [[th + 1]], [[-10, -1, 0, 1, 5, 9, 101]], [[th - 1, th, th + 1, 1000]]],
           difficulty="easy", topic="循环与条件", tags=("循环", "条件判断", "基础语法"))


def _f_sums():
    _t(key="sum_positive", title="正数求和", fn="sum_positive",
       solution='''def sum_positive(values):
    total = 0
    for x in values:
        if x > 0:
            total += x
    return total
''',
       description="给定整数列表 values，返回其中所有正数的和；没有正数时返回 0。",
       public=[[[1, -2, 3, 4]], [[-1, -5]]],
       hidden=[[[]], [[0, 0]], [[5]], [[-2, 3, 4]], [[-10, 10, 0, 7, 2]]],
       topic="循环与条件", tags=("循环", "条件判断", "求和"))
    _t(key="sum_even", title="偶数求和", fn="sum_even",
       solution='''def sum_even(values):
    return sum(x for x in values if x % 2 == 0)
''',
       description="返回整数列表中所有偶数的和（负数按通常奇偶性判断）。",
       public=[[[1, 2, 3, 4, 6]], [[1, 3, 5]]],
       hidden=[[[]], [[2]], [[-4, 3, 8]], [[0, -2, 5, 7]], [[10, 11, 12, 13]]],
       topic="循环与条件", tags=("循环", "条件判断", "求和"))
    _t(key="sum_squares_positive", title="正数平方和", fn="sum_squares_positive",
       solution='''def sum_squares_positive(values):
    total = 0
    for x in values:
        if x > 0:
            total += x * x
    return total
''',
       description="计算整数列表中所有正数的平方和。",
       public=[[[1, 2, 3]], [[-2, 0, 4]]],
       hidden=[[[]], [[-1, -2]], [[5]], [[0, 2, -3, 4]], [[10, -10, 1]]],
       topic="循环与条件", tags=("循环", "数学", "求和"))
    for d in (2, 3, 5):
        _t(key=f"sum_multiples_{d}", title=f"求 {d} 的倍数之和", fn="sum_multiples",
           solution=f'''def sum_multiples(values):
    total = 0
    for x in values:
        if x % {d} == 0:
            total += x
    return total
''',
           description=f"返回整数列表中所有能被 {d} 整除的元素之和。",
           public=[[[1, d, d * 2, 7]], [[1, 2, 4]]],
           hidden=[[[]], [[d]], [[0, 1, d, d * 3, -d]], [[d - 1, d + 1]], [[-d * 2, d * 2, 3]]],
           topic="循环与条件", tags=("循环", "取余", "求和"))
    _t(key="count_negative", title="统计负数个数", fn="count_negative",
       solution='''def count_negative(values):
    return sum(1 for x in values if x < 0)
''',
       description="统计整数列表中负数的个数。",
       public=[[[-1, 0, 2, -3]], [[1, 2, 3]]],
       hidden=[[[]], [[0]], [[-1]], [[-1, -2, 3, 4]], [[-5, 5, 0, -1, 9]]],
       topic="循环与条件", tags=("循环", "条件判断"))


def _f_numbers():
    _t(key="digit_sum", title="整数各位数字之和", fn="digit_sum",
       solution='''def digit_sum(n):
    n = abs(n)
    total = 0
    while n > 0:
        total += n % 10
        n //= 10
    return total
''',
       description="给定非负整数或负整数 n，返回其各位数字之和（负数先取绝对值）。",
       public=[[123], [0]],
       hidden=[[9], [10], [999], [-105], [100000]],
       topic="循环与数学", tags=("循环", "数字处理"))
    _t(key="count_digits", title="统计整数位数", fn="count_digits",
       solution='''def count_digits(n):
    n = abs(n)
    if n == 0:
        return 1
    count = 0
    while n > 0:
        count += 1
        n //= 10
    return count
''',
       description="返回整数 n 的十进制位数（0 视为 1 位，负数忽略符号）。",
       public=[[123], [0]],
       hidden=[[7], [-98], [1000], [999999], [-1]],
       topic="循环与数学", tags=("循环", "数字处理"))
    _t(key="reverse_integer", title="整数反转", fn="reverse_integer",
       solution='''def reverse_integer(n):
    sign = -1 if n < 0 else 1
    n = abs(n)
    result = 0
    while n > 0:
        result = result * 10 + n % 10
        n //= 10
    return sign * result
''',
       description="将整数 n 的数字顺序反转，负数保留负号，末尾的 0 反转后自然省略。",
       public=[[123], [-120]],
       hidden=[[0], [7], [1000], [12045], [-10], [998877]],
       topic="循环与数学", tags=("循环", "数字处理"))
    _t(key="is_prime", title="判断素数", fn="is_prime",
       solution='''def is_prime(n):
    if n < 2:
        return False
    i = 2
    while i * i <= n:
        if n % i == 0:
            return False
        i += 1
    return True
''',
       description="判断整数 n 是否为素数，返回 True 或 False。",
       public=[[2], [4]],
       hidden=[[0], [1], [3], [9], [17], [97], [100], [-7]],
       topic="循环与数学", tags=("循环", "素数", "边界条件"))
    _t(key="get_factors", title="求正整数的全部因数", fn="get_factors",
       solution='''def get_factors(n):
    result = []
    i = 1
    while i * i <= n:
        if n % i == 0:
            result.append(i)
            if i != n // i:
                result.append(n // i)
        i += 1
    return sorted(result)
''',
       description="返回正整数 n 的所有正因数，按升序排列。",
       public=[[6], [1]],
       hidden=[[12], [16], [25], [36], [7]],
       topic="循环与数学", tags=("循环", "因数", "排序"))
    _t(key="gcd", title="最大公约数", fn="gcd",
       solution='''def gcd(a, b):
    a, b = abs(a), abs(b)
    while b:
        a, b = b, a % b
    return a
''',
       description="使用欧几里得算法计算两个整数的最大公约数（结果非负）。",
       public=[[12, 18], [7, 5]],
       hidden=[[0, 5], [0, 0], [48, 18], [270, 192], [-12, 18]],
       topic="循环与数学", tags=("循环", "数学", "最大公约数"))
    _t(key="lcm", title="最小公倍数", fn="lcm",
       solution='''def lcm(a, b):
    if a == 0 or b == 0:
        return 0
    x, y = abs(a), abs(b)
    while y:
        x, y = y, x % y
    return abs(a * b) // x
''',
       description="计算两个非负整数的最小公倍数；任一参数为 0 时返回 0。",
       public=[[4, 6], [5, 7]],
       hidden=[[0, 9], [8, 12], [21, 6], [13, 17], [1, 1]],
       topic="循环与数学", tags=("循环", "数学", "最小公倍数"))
    _t(key="fibonacci_n", title="斐波那契数列第 n 项", fn="fibonacci_n",
       solution='''def fibonacci_n(n):
    a, b = 0, 1
    for _ in range(n):
        a, b = b, a + b
    return a
''',
       description="斐波那契数列定义为 F(0)=0, F(1)=1, F(n)=F(n-1)+F(n-2)。返回 F(n)。",
       public=[[0], [5]],
       hidden=[[1], [2], [10], [20], [30]],
       topic="循环与数学", tags=("循环", "递推", "斐波那契"))
    _t(key="factorial", title="阶乘计算", fn="factorial",
       solution='''def factorial(n):
    result = 1
    for i in range(2, n + 1):
        result *= i
    return result
''',
       description="计算非负整数 n 的阶乘 n!，约定 0! = 1。",
       public=[[5], [0]],
       hidden=[[1], [3], [10], [12]],
       topic="循环与数学", tags=("循环", "数学"))
    _t(key="factorial_trailing_zeros", title="阶乘末尾零的个数", fn="factorial_trailing_zeros",
       solution='''def factorial_trailing_zeros(n):
    count = 0
    while n > 0:
        n //= 5
        count += n
    return count
''',
       description="返回 n! 的十进制表示末尾连续 0 的个数。请避免直接计算超大阶乘。",
       public=[[5], [10]],
       hidden=[[0], [4], [25], [100], [125]],
       topic="循环与数学", tags=("循环", "数学", "优化"))
    _t(key="is_palindrome_integer", title="回文数判断", fn="is_palindrome_integer",
       solution='''def is_palindrome_integer(n):
    if n < 0:
        return False
    s = str(n)
    return s == s[::-1]
''',
       description="判断非负整数 n 是否为回文数（正读反读相同），负数返回 False。",
       public=[[121], [-121]],
       hidden=[[0], [10], [12321], [1001], [1234]],
       topic="条件判断", tags=("字符串", "数字处理", "回文"))
    _t(key="is_power_of_two", title="判断 2 的幂", fn="is_power_of_two",
       solution='''def is_power_of_two(n):
    return n > 0 and (n & (n - 1)) == 0
''',
       description="判断整数 n 是否为 2 的非负整数次幂。",
       public=[[8], [6]],
       hidden=[[0], [1], [2], [16], [1024], [-8], [3]],
       topic="条件判断", tags=("位运算", "数学", "边界条件"))
    _t(key="count_primes", title="统计不超过 n 的素数个数", fn="count_primes",
       solution='''def count_primes(n):
    if n < 2:
        return 0
    sieve = [True] * (n + 1)
    sieve[0] = sieve[1] = False
    i = 2
    while i * i <= n:
        if sieve[i]:
            for j in range(i * i, n + 1, i):
                sieve[j] = False
        i += 1
    return sum(sieve)
''',
       description="统计小于等于 n 的素数个数（埃氏筛或等价算法）。",
       public=[[10], [2]],
       hidden=[[0], [1], [3], [30], [100], [200]],
       topic="算法", tags=("算法", "素数", "筛法"))


def _f_conditionals():
    for cut in (60, 70, 80):
        _t(key=f"is_pass_score_{cut}", title=f"判断成绩是否达到 {cut} 分", fn="is_pass_score",
           solution=f'''def is_pass_score(score):
    return score >= {cut}
''',
           description=f"当成绩 score 大于等于 {cut} 时返回 True，否则返回 False。",
           public=[[cut], [cut - 1]],
           hidden=[[0], [100], [cut - 0.5], [cut + 0.5], [-5]],
           topic="条件判断", tags=("条件判断", "边界条件"))
    _t(key="leap_year", title="闰年判断", fn="leap_year",
       solution='''def leap_year(year):
    return (year % 4 == 0 and year % 100 != 0) or year % 400 == 0
''',
       description="判断公历年份 year 是否为闰年，返回 True 或 False。",
       public=[[2024], [1900]],
       hidden=[[2000], [2023], [2100], [2400], [4]],
       topic="条件判断", tags=("条件判断", "逻辑运算", "边界条件"))
    _t(key="triangle_type", title="三角形类型判断", fn="triangle_type",
       solution='''def triangle_type(a, b, c):
    if a <= 0 or b <= 0 or c <= 0:
        return "invalid"
    sides = sorted([a, b, c])
    if sides[0] + sides[1] <= sides[2]:
        return "invalid"
    if sides[0] == sides[2]:
        return "equilateral"
    if sides[0] == sides[1] or sides[1] == sides[2]:
        return "isosceles"
    return "scalene"
''',
       description="根据三条边长判断三角形类型：无效返回 'invalid'，等边 'equilateral'，等腰 'isosceles'，一般 'scalene'。",
       public=[[3, 3, 3], [1, 2, 3]],
       hidden=[[3, 4, 5], [5, 5, 8], [0, 4, 5], [2, 2, 3], [-1, 2, 2]],
       topic="条件判断", tags=("条件判断", "分类讨论", "边界条件"))
    _t(key="max_of_three", title="三个数的最大值", fn="max_of_three",
       solution='''def max_of_three(a, b, c):
    result = a
    if b > result:
        result = b
    if c > result:
        result = c
    return result
''',
       description="不使用内置 max 函数，返回三个数中的最大值。",
       public=[[1, 2, 3], [9, 4, 5]],
       hidden=[[-1, -2, -3], [5, 5, 5], [0, -1, 1], [7, 1, 2]],
       topic="条件判断", tags=("条件判断", "逻辑"))
    _t(key="sign_count", title="正数负数零的计数", fn="sign_count",
       solution='''def sign_count(values):
    pos = neg = zero = 0
    for x in values:
        if x > 0:
            pos += 1
        elif x < 0:
            neg += 1
        else:
            zero += 1
    return [pos, neg, zero]
''',
       description="统计整数列表中正数、负数、零的个数，依次返回列表 [正数个数, 负数个数, 零的个数]。",
       public=[[[1, -1, 0]], [[2, 3]]],
       hidden=[[[]], [[0, 0]], [[-5, -2, 1]], [[1, 2, 3, -4, 0, 0, -1]]],
       topic="循环与条件", tags=("循环", "条件判断", "计数"))
    _t(key="clamp", title="数值区间截断", fn="clamp",
       solution='''def clamp(values, low, high):
    result = []
    for x in values:
        if x < low:
            result.append(low)
        elif x > high:
            result.append(high)
        else:
            result.append(x)
    return result
''',
       description="将列表中的每个数截断到 [low, high] 区间内，返回新列表。",
       public=[[[1, 5, 10], 0, 6], [[-3, 0, 3], 0, 2]],
       hidden=[[[], 0, 1], [[5], 5, 5], [[-10, 10], -3, 4], [[1, 2, 3], 0, 10]],
       topic="条件判断", tags=("条件判断", "列表", "边界条件"))


# ═══════════════════════════════════════════════════════════════════
# 字符串
# ═══════════════════════════════════════════════════════════════════

def _f_strings():
    _t(key="count_char", title="统计指定字符出现次数", fn="count_char",
       solution='''def count_char(text, ch):
    count = 0
    for c in text:
        if c == ch:
            count += 1
    return count
''',
       description="统计字符串 text 中字符 ch 出现的次数（区分大小写）。",
       public=[["banana", "a"], ["hello", "z"]],
       hidden=[["", "a"], ["aaaa", "a"], ["Hello World", "l"], ["abcabc", "c"], ["测试abc测试", "测"]],
       topic="字符串", tags=("字符串", "遍历"))
    _t(key="count_vowels", title="统计元音字母个数", fn="count_vowels",
       solution='''def count_vowels(text):
    count = 0
    for c in text.lower():
        if c in "aeiou":
            count += 1
    return count
''',
       description="统计字符串中英文字母元音 a/e/i/o/u 的个数（不区分大小写）。",
       public=[["Hello"], ["rhythm"]],
       hidden=[[""], ["AEIOU"], ["Python Programming"], ["a b c e"], ["xyz"]],
       topic="字符串", tags=("字符串", "遍历", "条件判断"))
    _t(key="count_uppercase", title="统计大写字母个数", fn="count_uppercase",
       solution='''def count_uppercase(text):
    return sum(1 for c in text if "A" <= c <= "Z")
''',
       description="统计字符串中大写英文字母的个数，其他字符忽略。",
       public=[["Hello World"], ["abc"]],
       hidden=[[""], ["ABC"], ["A1b2C"], ["Python3.12"], ["ZZZ"]],
       topic="字符串", tags=("字符串", "遍历"))
    _t(key="reverse_words", title="反转单词顺序", fn="reverse_words",
       solution='''def reverse_words(text):
    return " ".join(reversed(text.split()))
''',
       description="将句子按空白拆分为单词后反转顺序，并用单个空格重新连接。",
       public=[["hello world"], ["a b c"]],
       hidden=[[""], ["single"], ["  multiple   spaces  here "], ["Python is fun"], ["one"]],
       topic="字符串", tags=("字符串", "分割", "边界条件"))
    _t(key="normalize_spaces", title="合并多余空白", fn="normalize_spaces",
       solution='''def normalize_spaces(text):
    return " ".join(text.split())
''',
       description="去除字符串首尾空白，并将中间连续空白压缩为单个空格。",
       public=[["  hello   world  "], ["a b"]],
       hidden=[[""], ["   "], ["a\tb\nc"], ["  leading"], ["trailing  "], ["x  y  z"]],
       topic="字符串", tags=("字符串", "分割", "清洗"))
    _t(key="longest_word", title="最长单词", fn="longest_word",
       solution='''def longest_word(text):
    words = text.split()
    if not words:
        return ""
    best = words[0]
    for word in words[1:]:
        if len(word) > len(best):
            best = word
    return best
''',
       description="返回句子中最长的单词；长度相同时返回最先出现的那个；空句子返回空字符串。",
       public=[["I love programming"], ["a bb cc"]],
       hidden=[[""], ["one"], ["a bb ccc"], ["go python go"], ["  hi   there "]],
       topic="字符串", tags=("字符串", "分割", "边界条件"))
    _t(key="count_substring", title="统计子串出现次数", fn="count_substring",
       solution='''def count_substring(text, sub):
    if not sub:
        return 0
    count = 0
    i = 0
    while True:
        i = text.find(sub, i)
        if i == -1:
            break
        count += 1
        i += 1
    return count
''',
       description="统计子串 sub 在 text 中出现的次数，允许重叠出现；空子串返回 0。",
       public=[["ababa", "aba"], ["hello", "ll"]],
       hidden=[["", "a"], ["aaaa", "aa"], ["abc", ""], ["mississippi", "iss"], ["aaa", "a"]],
       topic="字符串", tags=("字符串", "查找", "边界条件"),
       bugs=['''def count_substring(text, sub):
    return text.count(sub)
'''])
    for shift in (1, 3, 5):
        _t(key=f"caesar_shift_{shift}", title=f"凯撒密码（右移 {shift} 位）", fn="caesar_shift",
           solution=f'''def caesar_shift(text):
    result = []
    for c in text:
        if "a" <= c <= "z":
            result.append(chr((ord(c) - ord("a") + {shift}) % 26 + ord("a")))
        elif "A" <= c <= "Z":
            result.append(chr((ord(c) - ord("A") + {shift}) % 26 + ord("A")))
        else:
            result.append(c)
    return "".join(result)
''',
           description=f"将英文字母循环右移 {shift} 位（z 之后回到 a，保持大小写），非字母字符保持不变。",
           public=[["abc"], ["XYZ"]],
           hidden=[[""], ["z"], ["AzBy"], ["Hello, World!"], ["aZ"]],
           topic="字符串", tags=("字符串", "编码", "循环"))
    _t(key="run_length_encode", title="字符串游程编码", fn="run_length_encode",
       solution='''def run_length_encode(text):
    if not text:
        return ""
    result = []
    count = 1
    for i in range(1, len(text)):
        if text[i] == text[i - 1]:
            count += 1
        else:
            result.append(text[i - 1] + str(count))
            count = 1
    result.append(text[-1] + str(count))
    return "".join(result)
''',
       description="按连续相同字符分组，输出形如 'aaabbc' -> 'a3b2c1' 的游程编码字符串；空串返回空串。",
       public=[["aaabbc"], ["abc"]],
       hidden=[[""], ["a"], ["aaaa"], ["abba"], ["AaAa"]],
       topic="字符串", tags=("字符串", "双指针", "编码"))
    _t(key="is_anagram", title="判断字母异位词", fn="is_anagram",
       solution='''def is_anagram(a, b):
    return sorted(a.replace(" ", "").lower()) == sorted(b.replace(" ", "").lower())
''',
       description="忽略空格与大小写，判断两个字符串是否由相同字母重新排列而成。",
       public=[["listen", "silent"], ["hello", "world"]],
       hidden=[["", ""], ["a", "A"], ["Dormitory", "Dirty room"], ["ab", "aab"], ["a b", "ba"]],
       topic="字符串", tags=("字符串", "排序", "哈希"))
    _t(key="remove_duplicate_chars", title="去除重复字符（保留首次出现）", fn="remove_duplicate_chars",
       solution='''def remove_duplicate_chars(text):
    seen = set()
    result = []
    for c in text:
        if c not in seen:
            seen.add(c)
            result.append(c)
    return "".join(result)
''',
       description="删除字符串中重复出现的字符，只保留每个字符第一次出现的位置。",
       public=[["banana"], ["abracadabra"]],
       hidden=[[""], ["a"], ["aaaa"], ["abcabc"], ["AaAa"]],
       topic="字符串", tags=("字符串", "集合", "去重"))
    _t(key="snake_to_camel", title="蛇形命名转小驼峰", fn="snake_to_camel",
       solution='''def snake_to_camel(text):
    parts = [p for p in text.split("_") if p]
    if not parts:
        return ""
    return parts[0] + "".join(p[:1].upper() + p[1:] for p in parts[1:])
''',
       description="将 snake_case 形式的字符串转换为 camelCase（小驼峰）；连续下划线视为单个分隔符。",
       public=[["user_name"], ["hello_world_test"]],
       hidden=[[""], ["simple"], ["_leading_name"], ["a__b"], ["alreadyCamel"]],
       topic="字符串", tags=("字符串", "分割", "命名转换"))
    _t(key="camel_to_snake", title="小驼峰转蛇形命名", fn="camel_to_snake",
       solution='''def camel_to_snake(text):
    result = []
    for i, c in enumerate(text):
        if c.isupper() and i > 0:
            result.append("_")
        result.append(c.lower())
    return "".join(result)
''',
       description="将 camelCase 字符串转换为 snake_case；大写字母前加下划线并转小写。",
       public=[["userName"], ["helloWorldTest"]],
       hidden=[[""], ["simple"], ["already_snake"], ["URLParser"], ["aB"]],
       topic="字符串", tags=("字符串", "遍历", "命名转换"))
    _t(key="capitalize_words", title="单词首字母大写", fn="capitalize_words",
       solution='''def capitalize_words(text):
    return " ".join(w[:1].upper() + w[1:].lower() for w in text.split())
''',
       description="将句子中每个单词的首字母转换为大写、其余字母小写，并规范单词间单个空格。",
       public=[["hello world"], ["pYTHON is FUN"]],
       hidden=[[""], ["a"], ["  mixed   CASE words "], ["123abc def"], ["one"]],
       topic="字符串", tags=("字符串", "分割", "格式化"))
    _t(key="is_palindrome_text", title="忽略非字母数字判断回文串", fn="is_palindrome_text",
       solution='''def is_palindrome_text(text):
    cleaned = [c.lower() for c in text if c.isalnum()]
    return cleaned == cleaned[::-1]
''',
       description="忽略大小写与非字母数字字符后，判断字符串是否为回文。",
       public=[["A man, a plan, a canal: Panama"], ["race a car"]],
       hidden=[[""], ["0P"], ["ab_a"], ["12321"], ["hello"], ["No lemon, no melon"]],
       topic="字符串", tags=("字符串", "双指针", "回文"))
    _t(key="title_case_ids", title="长标题截断", fn="truncate_title",
       solution='''def truncate_title(title, limit):
    if len(title) <= limit:
        return title
    if limit <= 3:
        return title[:limit]
    return title[: limit - 3] + "..."
''',
       description="当标题长度超过 limit 时截断并以 '...' 结尾（limit<=3 时直接截取前 limit 个字符），否则原样返回。",
       public=[["AI", 5], ["Python与人工智能实验全流程", 10]],
       hidden=[["", 5], ["abcdef", 6], ["abcdef", 2], ["abcdef", 3], ["机器学习基础", 5]],
       topic="字符串", tags=("字符串", "切片", "边界条件"))


# ═══════════════════════════════════════════════════════════════════
# 列表 / 元组 / 字典 / 集合
# ═══════════════════════════════════════════════════════════════════

def _f_lists():
    for suffix, sample, edge in (("整数", [3, 1, 2, 1, 3], [5]), ("字符串", ["b", "a", "b", "c"], ["x"])):
        _t(key=f"dedupe_keep_order_{'int' if suffix == '整数' else 'str'}",
           title=f"{suffix}列表去重（保留首次出现顺序）", fn="dedupe_keep_order",
           solution='''def dedupe_keep_order(values):
    seen = set()
    result = []
    for x in values:
        if x not in seen:
            seen.add(x)
            result.append(x)
    return result
''',
           description="删除列表中的重复元素，并严格保持每个元素首次出现的顺序。",
           public=[[sample]],
           hidden=[[[]], [edge], [[1, 1, 1]], [sample], [["a", "b", "a", "c", "b"]] if suffix == "字符串" else [[5, 3, 5, 2, 3, 1]]],
           topic="列表", tags=("列表", "集合", "去重"),
           bugs=['''def dedupe_keep_order(values):
    return list(set(values))
'''])
    for k in (1, 2, 3):
        _t(key=f"rotate_list_{k}", title=f"列表循环右移 {k} 位", fn="rotate_list",
           solution=f'''def rotate_list(values):
    if not values:
        return []
    k = {k} % len(values)
    if k == 0:
        return list(values)
    return values[-k:] + values[:-k]
''',
           description=f"将列表中的元素整体循环右移 {k} 位，返回新列表，不修改原列表。",
           public=[[[1, 2, 3, 4]], [[1, 2]]],
           hidden=[[[]], [[9]], [[1, 2, 3, 4, 5]], [["a", "b", "c"]]],
           topic="列表", tags=("列表", "切片", "边界条件"))
    _t(key="second_largest", title="第二大元素", fn="second_largest",
       solution='''def second_largest(values):
    unique = sorted(set(values), reverse=True)
    return unique[1] if len(unique) >= 2 else None
''',
       description="返回列表中第二大的不同元素；不存在时返回 None。",
       public=[[[3, 1, 4, 1, 5]], [[7, 7]]],
       hidden=[[[]], [[5]], [[5, 5, 4]], [[-1, -2, -3]], [[10, 20, 20, 15]]],
       topic="列表", tags=("列表", "排序", "边界条件"))
    _t(key="merge_sorted", title="合并两个有序列表", fn="merge_sorted",
       solution='''def merge_sorted(a, b):
    result = []
    i = j = 0
    while i < len(a) and j < len(b):
        if a[i] <= b[j]:
            result.append(a[i]); i += 1
        else:
            result.append(b[j]); j += 1
    result.extend(a[i:])
    result.extend(b[j:])
    return result
''',
       description="将两个升序整数列表合并为一个升序列表（保留重复元素），不使用内置排序。",
       public=[[[1, 3, 5], [2, 4, 6]], [[], [1, 2]]],
       hidden=[[[], []], [[1, 2], []], [[1, 1, 2], [1, 3]], [[-5, 0], [-3, 8]], [[2, 5, 9], [1, 10]]],
       topic="列表", tags=("列表", "双指针", "归并"))
    for k in (2, 3, 4):
        _t(key=f"chunk_list_{k}", title=f"按长度 {k} 分组列表", fn="chunk_list",
           solution=f'''def chunk_list(values):
    size = {k}
    return [values[i:i + size] for i in range(0, len(values), size)]
''',
           description=f"将列表按固定长度 {k} 拆分为若干子列表，最后不足 {k} 个元素的也保留为一组。",
           public=[[[1, 2, 3, 4, 5]], [[1, 2]]],
           hidden=[[[]], [[1]], [[1, 2, 3, 4, 5, 6, 7]], [[9]]],
           topic="列表", tags=("列表", "切片", "分组"))
    _t(key="move_zeros", title="将零移动到末尾", fn="move_zeros",
       solution='''def move_zeros(values):
    non_zero = [x for x in values if x != 0]
    zeros = [x for x in values if x == 0]
    return non_zero + zeros
''',
       description="将列表中所有值为 0 的元素移动到末尾，非零元素相对顺序保持不变，返回新列表。",
       public=[[[0, 1, 0, 3, 12]], [[0, 0]]],
       hidden=[[[]], [[1, 2]], [[0, 0, 1]], [[1, 0, 2, 0, 3]], [[-1, 0, 0, 5]]],
       topic="列表", tags=("列表", "双指针", "稳定性"))
    _t(key="common_elements", title="求两个列表的共同元素", fn="common_elements",
       solution='''def common_elements(a, b):
    set_b = set(b)
    seen = set()
    result = []
    for x in a:
        if x in set_b and x not in seen:
            seen.add(x)
            result.append(x)
    return result
''',
       description="返回同时出现在两个列表中的不同元素，按它们在第一个列表中首次出现的顺序排列。",
       public=[[[1, 2, 3], [2, 3, 4]], [[1, 1], [1]]],
       hidden=[[[], [1, 2]], [[1, 2], []], [[3, 1, 2, 1], [2, 5, 3]], [["a", "b"], ["b", "c"]]],
       topic="列表", tags=("列表", "集合", "去重"))
    for k in (2, 3):
        _t(key=f"max_window_sum_{k}", title=f"长度为 {k} 的连续子列表最大和", fn="max_window_sum",
           solution=f'''def max_window_sum(values):
    k = {k}
    if len(values) < k:
        return None
    current = sum(values[:k])
    best = current
    for i in range(k, len(values)):
        current += values[i] - values[i - k]
        if current > best:
            best = current
    return best
''',
           description=f"在整数列表中找出所有长度为 {k} 的连续子列表，返回其中最大的元素之和；长度不足返回 None。",
           public=[[[1, 4, 2, 10, 2, 3, 1, 0, 20]], [[1]]],
           hidden=[[[]], [[1, 2]], [[-3, -1, -2, -5]], [[2, 2, 2, 2]], [[5, -1, 3, 4, -2]]],
           topic="列表", tags=("列表", "滑动窗口", "边界条件"))
    _t(key="two_sum_indices", title="两数之和返回下标", fn="two_sum_indices",
       solution='''def two_sum_indices(values, target):
    seen = {}
    for i, x in enumerate(values):
        need = target - x
        if need in seen:
            return [seen[need], i]
        if x not in seen:
            seen[x] = i
    return []
''',
       description="在整数列表中找出两个下标 i<j 使 values[i]+values[j]==target，返回 [i, j]；无解返回空列表。",
       public=[[[2, 7, 11, 15], 9], [[3, 2, 4], 6]],
       hidden=[[[], 5], [[1, 2], 10], [[3, 3], 6], [[-1, -2, -3, -4], -7], [[0, 4, 3, 0], 0]],
       topic="列表", tags=("列表", "哈希表", "查找"))
    _t(key="partition_even_odd", title="偶数在前奇数在后", fn="partition_even_odd",
       solution='''def partition_even_odd(values):
    return [x for x in values if x % 2 == 0] + [x for x in values if x % 2 != 0]
''',
       description="将列表中的偶数移到前面、奇数移到后面，各自保持原有相对顺序，返回新列表。",
       public=[[[1, 2, 3, 4, 5]], [[2, 4]]],
       hidden=[[[]], [[1]], [[0, 1, 2, -3]], [[7, 9, 2]], [[0, 0, -2]]],
       topic="列表", tags=("列表", "分区", "稳定性"))
    _t(key="running_sum", title="前缀和列表", fn="running_sum",
       solution='''def running_sum(values):
    result = []
    total = 0
    for x in values:
        total += x
        result.append(total)
    return result
''',
       description="返回列表的前缀和：第 i 项为原列表前 i+1 项之和。",
       public=[[[1, 2, 3, 4]], [[-1, -1]]],
       hidden=[[[]], [[5]], [[1, -2, 3, -4]], [[0, 0, 0]], [[10, 20, 30]]],
       topic="列表", tags=("列表", "前缀和"))
    _t(key="flatten_matrix", title="展开二维列表", fn="flatten_matrix",
       solution='''def flatten_matrix(matrix):
    result = []
    for row in matrix:
        result.extend(row)
    return result
''',
       description="将一个二维列表按行展开为一维列表。",
       public=[[[[1, 2], [3, 4]]], [[]]],
       hidden=[[[[]]], [[[1]]], [[[1, 2, 3]]], [[[1], [2], [3]]], [[[1, 2], [], [3]]]],
       topic="列表", tags=("列表", "二维结构"))
    _t(key="transpose_matrix", title="矩阵转置", fn="transpose_matrix",
       solution='''def transpose_matrix(matrix):
    if not matrix or not matrix[0]:
        return []
    return [list(col) for col in zip(*matrix)]
''',
       description="返回二维列表（矩阵）的转置矩阵；空矩阵返回空列表。",
       public=[[[[1, 2, 3], [4, 5, 6]]], [[[1, 2], [3, 4]]]],
       hidden=[[[]], [[[]]], [[[7]]], [[[1, 2], [3, 4], [5, 6]]], [[[1], [2], [3]]]],
       topic="列表", tags=("矩阵", "转置", "边界条件"))
    _t(key="matrix_diagonal_sum", title="矩阵主对角线元素之和", fn="matrix_diagonal_sum",
       solution='''def matrix_diagonal_sum(matrix):
    total = 0
    for i, row in enumerate(matrix):
        if i < len(row):
            total += row[i]
    return total
''',
       description="计算 n×n 方阵主对角线元素之和；支持非方阵时仅累加存在的对角元素。",
       public=[[[[1, 2], [3, 4]]], [[[5]]]],
       hidden=[[[]], [[[1, 2, 3], [4, 5, 6], [7, 8, 9]]], [[[-1, 2], [3, -4]]], [[[1, 2, 3]]]],
       topic="列表", tags=("矩阵", "二维结构"))
    _t(key="row_sums", title="每行元素之和", fn="row_sums",
       solution='''def row_sums(matrix):
    return [sum(row) for row in matrix]
''',
       description="返回二维列表中每一行元素之和组成的新列表。",
       public=[[[[1, 2], [3, 4]]], [[]]],
       hidden=[[[[]]], [[[5, 5, 5]]], [[[1, -1], [2, -2], [0]]], [[[]]]],
       topic="列表", tags=("列表", "二维结构", "求和"))
    _t(key="remove_element", title="删除列表中所有指定值", fn="remove_element",
       solution='''def remove_element(values, target):
    return [x for x in values if x != target]
''',
       description="返回删除列表中所有等于 target 的元素后的新列表，保持其余元素顺序。",
       public=[[[1, 2, 3, 2, 4], 2], [[], 1]],
       hidden=[[[1, 1, 1], 1], [[5, 6], 10], [[0, -1, 0], 0], [["a", "b", "a"], "a"]],
       topic="列表", tags=("列表", "过滤", "边界条件"))
    _t(key="find_missing_number", title="找出缺失的正整数", fn="find_missing_number",
       solution='''def find_missing_number(values):
    full = set(values)
    candidate = 1
    while candidate in full:
        candidate += 1
    return candidate
''',
       description="给定包含 n 个元素的整数列表（元素来自 1..n+1 且不重复），返回其中缺失的那个正整数。",
       public=[[[1, 2, 4]], [[2, 3, 4, 5]]],
       hidden=[[[2]], [[1]], [[1, 2, 3]], [[3, 1, 5, 2]], [[10, 9, 8, 7, 6, 5, 4, 3, 2]]],
       topic="列表", tags=("列表", "哈希表", "数学"))
    _t(key="majority_element", title="多数元素", fn="majority_element",
       solution='''def majority_element(values):
    if not values:
        return None
    candidate = None
    count = 0
    for x in values:
        if count == 0:
            candidate = x
            count = 1
        elif x == candidate:
            count += 1
        else:
            count -= 1
    return candidate if values.count(candidate) > len(values) / 2 else None
''',
       description="找出列表中出现次数超过一半的元素（多数元素）；不存在时返回 None。",
       public=[[[3, 2, 3]], [[1, 2, 3]]],
       hidden=[[[]], [[7]], [[2, 2, 1, 1, 2]], [[1, 1, 2, 2]], [[5, 5, 5, 1, 2]]],
       topic="列表", tags=("列表", "投票算法", "边界条件"))
    _t(key="merge_intervals", title="合并重叠区间", fn="merge_intervals",
       solution='''def merge_intervals(intervals):
    if not intervals:
        return []
    ordered = sorted([list(x) for x in intervals])
    result = [ordered[0]]
    for start, end in ordered[1:]:
        if start <= result[-1][1]:
            result[-1][1] = max(result[-1][1], end)
        else:
            result.append([start, end])
    return result
''',
       description="给定区间列表 [[start, end], ...]，合并所有重叠或相邻的区间并按起点排序返回。",
       public=[[[[1, 3], [2, 6], [8, 10], [15, 18]]]],
       hidden=[[[]], [[[1, 4]]], [[[1, 4], [4, 5]]], [[[5, 6], [1, 2]]], [[[1, 10], [2, 3], [4, 5]]]],
       topic="列表", tags=("区间", "排序", "合并"))


def _f_dicts():
    _t(key="char_frequency", title="字符频次统计", fn="char_frequency",
       solution='''def char_frequency(text):
    result = {}
    for c in text:
        if c == " ":
            continue
        result[c] = result.get(c, 0) + 1
    return result
''',
       description="统计字符串中每个非空格字符出现的次数，返回字典（键为字符，值为次数）。",
       public=[["abbc"], ["a b a"]],
       hidden=[[""], ["   "], ["abc"], ["AaAa"], ["hello world"]],
       topic="字典", tags=("字典", "字符串", "计数"))
    _t(key="word_count", title="单词出现次数统计", fn="word_count",
       solution='''def word_count(words):
    result = {}
    for word in words:
        result[word] = result.get(word, 0) + 1
    return result
''',
       description="统计单词列表中每个单词出现的次数，返回字典。",
       public=[[["a", "b", "a"]], [[]]],
       hidden=[[["x"]], [["x", "x", "x"]], [["a", "B", "a"]], [["one", "two", "two", "three"]]],
       topic="字典", tags=("字典", "计数", "边界条件"))
    _t(key="invert_dict", title="反转字典键值", fn="invert_dict",
       solution='''def invert_dict(mapping):
    return {v: k for k, v in mapping.items()}
''',
       description="给定键值互不相同的字典，返回键值反转后的新字典。",
       public=[[{"a": 1, "b": 2}], [{}]],
       hidden=[[{"x": "y"}], [{"1": "2", "3": "4"}], [{"a": "10"}]],
       topic="字典", tags=("字典", "推导式"))
    for mode, word in (("sum", "求和"), ("max", "取最大值"), ("min", "取最小值")):
        fn_name = f"merge_dict_{mode}"
        op = {"sum": "a.get(k, 0) + v", "max": "max(a.get(k, v), v)", "min": "min(a.get(k, v), v)"}[mode]
        _t(key=f"merge_dict_{mode}", title=f"字典合并（重复键{word}）", fn=fn_name,
           solution=f'''def {fn_name}(a, b):
    result = dict(a)
    for k, v in b.items():
        result[k] = {op}
    return result
''',
           description=f"合并两个字典；当一个键同时存在时，结果取两个值中的{word}。",
           public=[[{"a": 1, "b": 2}, {"b": 3, "c": 4}], [{}, {"x": 5}]],
           hidden=[[{}, {}], [{"a": -1}, {"a": -5}], [{"k": 2}, {"k": 2}], [{"a": 1}, {"b": 2}]],
           topic="字典", tags=("字典", "合并", "边界条件"))
    _t(key="group_anagrams", title="字母异位词分组", fn="group_anagrams",
       solution='''def group_anagrams(words):
    groups = {}
    for word in words:
        key = "".join(sorted(word))
        groups.setdefault(key, []).append(word)
    return sorted([sorted(g) for g in groups.values()])
''',
       description="将单词列表按字母异位词分组；返回按组内单词排序、组间按字典序排序的分组列表。",
       public=[[["eat", "tea", "tan", "ate", "nat", "bat"]]],
       hidden=[[[]], [["a"]], [["ab", "ba", "abc"]], [["", ""]], [["listen", "silent", "enlist"]]],
       topic="字典", tags=("字典", "哈希", "分组"))
    _t(key="first_unique_char", title="第一个不重复字符", fn="first_unique_char",
       solution='''def first_unique_char(text):
    counts = {}
    for c in text:
        counts[c] = counts.get(c, 0) + 1
    for i, c in enumerate(text):
        if counts[c] == 1:
            return i
    return -1
''',
       description="返回字符串中第一个只出现一次的字符的下标；不存在返回 -1。",
       public=[["leetcode"], ["aabb"]],
       hidden=[[""], ["a"], ["abcabc"], ["aabbccd"], ["z"]],
       topic="字典", tags=("字典", "字符串", "计数"))
    _t(key="longest_consecutive", title="最长连续整数序列长度", fn="longest_consecutive",
       solution='''def longest_consecutive(values):
    numbers = set(values)
    best = 0
    for x in numbers:
        if x - 1 not in numbers:
            length = 1
            while x + length in numbers:
                length += 1
            if length > best:
                best = length
    return best
''',
       description="给定未排序整数列表，返回其中最长连续整数序列的长度（元素不要求在原列表连续）。",
       public=[[[100, 4, 200, 1, 3, 2]], [[1, 2, 0, 1]]],
       hidden=[[[]], [[5]], [[1, 2, 3]], [[10, 5, 12, 3, 55]], [[-1, 0, 1, 2]]],
       topic="集合", tags=("集合", "哈希", "序列"))
    _t(key="subarray_sum_count", title="和为 k 的连续子数组个数", fn="subarray_sum_count",
       solution='''def subarray_sum_count(values, k):
    counts = {0: 1}
    total = 0
    result = 0
    for x in values:
        total += x
        result += counts.get(total - k, 0)
        counts[total] = counts.get(total, 0) + 1
    return result
''',
       description="统计整数列表中元素之和恰好等于 k 的连续子数组个数（元素可为负数）。",
       public=[[[1, 1, 1], 2], [[1, 2, 3], 3]],
       hidden=[[[], 0], [[0, 0, 0], 0], [[-1, -1, 1], 0], [[1, 2, 3, -2, 4], 3], [[5], 5]],
       topic="哈希", tags=("哈希", "前缀和", "计数"))
    _t(key="contains_nearby_duplicate", title="存在距离不超过 k 的重复元素", fn="contains_nearby_duplicate",
       solution='''def contains_nearby_duplicate(values, k):
    last = {}
    for i, x in enumerate(values):
        if x in last and i - last[x] <= k:
            return True
        last[x] = i
    return False
''',
       description="判断整数列表中是否存在两个相同元素，其下标之差不超过 k。",
       public=[[[1, 2, 3, 1], 3], [[1, 2, 3, 1, 2], 2]],
       hidden=[[[], 1], [[1], 0], [[1, 1], 0], [[1, 1], 1], [[1, 2, 3, 1], 2]],
       topic="哈希", tags=("哈希", "滑动窗口", "边界条件"))
    for k in (1, 2, 3):
        _t(key=f"top_k_frequent_{k}", title=f"出现次数最多的前 {k} 个元素", fn="top_k_frequent",
           solution=f'''def top_k_frequent(values):
    counts = {{}}
    for x in values:
        counts[x] = counts.get(x, 0) + 1
    ordered = sorted(counts.items(), key=lambda item: (-item[1], item[0]))
    return [item[0] for item in ordered[:{k}]]
''',
           description=f"返回列表中出现次数最多的前 {k} 个不同元素（按次数降序，次数相同按元素升序）。",
           public=[[["a", "b", "a", "c", "b", "a"]], [[1, 2, 3]]],
           hidden=[[[]], [["x"]], [[1, 1, 2, 2, 3]], [["b", "a", "b", "a"]], [[5, 4, 3, 2, 1]]],
           topic="哈希", tags=("哈希", "排序", "TopK"))
    _t(key="group_sum_records", title="按分组汇总记录", fn="group_sum_records",
       solution='''def group_sum_records(records):
    result = {}
    for row in records:
        group = row.get("group")
        value = row.get("value", 0)
        result[group] = result.get(group, 0) + value
    return result
''',
       description="records 是形如 [{'group': 'A', 'value': 3}, ...] 的记录列表，返回每个 group 对应 value 之和的字典。",
       public=[[[{"group": "A", "value": 2}, {"group": "B", "value": 5}, {"group": "A", "value": 3}]]],
       hidden=[[[]], [[{"group": "X", "value": -1}, {"group": "X", "value": 1}]], [[{"group": "g", "value": 0}]], [[{"group": "A", "value": 10}, {"group": "B", "value": 2}]]],
       topic="数据处理", tags=("字典", "记录", "分组聚合"))
    _t(key="filter_passed_records", title="筛选及格记录", fn="filter_passed_records",
       solution='''def filter_passed_records(records, pass_score=60):
    return [r for r in records if r.get("score", 0) >= pass_score]
''',
       description="records 为包含 name 与 score 的学生记录列表，返回 score 不低于 pass_score（默认 60）的记录，保持原顺序。",
       public=[[[{"name": "甲", "score": 60}, {"name": "乙", "score": 59}]]],
       hidden=[[[], 60], [[{"name": "a", "score": 61}, {"name": "b", "score": 90}], 70], [[{"name": "x", "score": 0}], 0]],
       topic="数据处理", tags=("列表", "记录过滤", "默认参数"))


# ═══════════════════════════════════════════════════════════════════
# 算法：查找 / 排序 / 栈队列 / 递归 / 动态规划
# ═══════════════════════════════════════════════════════════════════

def _f_algorithms():
    _t(key="binary_search", title="二分查找目标值下标", fn="binary_search",
       solution='''def binary_search(values, target):
    left, right = 0, len(values) - 1
    while left <= right:
        mid = (left + right) // 2
        if values[mid] == target:
            return mid
        if values[mid] < target:
            left = mid + 1
        else:
            right = mid - 1
    return -1
''',
       description="在升序整数列表中查找 target，找到返回其下标，否则返回 -1（请使用二分查找）。",
       public=[[[1, 2, 4, 5, 7], 5], [[1, 3, 5], 2]],
       hidden=[[[], 1], [[1], 1], [[1], 2], [[1, 2, 3, 4, 5], 1], [[1, 2, 3, 4, 5], 5], [[-3, -1, 0, 4], -1]],
       topic="查找算法", tags=("二分查找", "算法", "边界条件"),
       bugs=['''def binary_search(values, target):
    left, right = 0, len(values)
    while left < right:
        mid = (left + right) // 2
        if values[mid] < target:
            left = mid + 1
        else:
            right = mid
    return left if left < len(values) and values[left] == target else -1
'''])
    _t(key="lower_bound", title="二分查找第一个大于等于目标的位置", fn="lower_bound",
       solution='''def lower_bound(values, target):
    left, right = 0, len(values)
    while left < right:
        mid = (left + right) // 2
        if values[mid] < target:
            left = mid + 1
        else:
            right = mid
    return left
''',
       description="在升序列表 values 中返回第一个大于等于 target 的元素下标；若不存在返回 len(values)。",
       public=[[[1, 3, 3, 5], 3], [[1, 2], 4]],
       hidden=[[[], 1], [[1, 2], 0], [[2, 2, 2], 2], [[1, 3, 5, 7], 6], [[-5, -1], -3]],
       topic="查找算法", tags=("二分查找", "算法", "边界条件"))
    for k in (1, 2, 3):
        _t(key=f"kth_largest_{k}", title=f"第 {k} 大的元素", fn="kth_largest",
           solution=f'''def kth_largest(values):
    return sorted(values, reverse=True)[{k - 1}]
''',
           description=f"返回整数列表中第 {k} 大（按从大到小排序，计入重复元素）的元素。",
           public=[[[3, 1, 4, 1, 5]], [[9, 8, 7]]],
           hidden=[[[5, 4, 3, 2, 1]], [[2, 2, 2, 1, 0]], [[-1, -2, -3, -4, -5]], [[10, 9, 8, 7, 6]]],
           topic="排序算法", tags=("排序", "TopK", "边界条件"))
    _t(key="insertion_sort", title="插入排序", fn="insertion_sort",
       solution='''def insertion_sort(values):
    arr = list(values)
    for i in range(1, len(arr)):
        key = arr[i]
        j = i - 1
        while j >= 0 and arr[j] > key:
            arr[j + 1] = arr[j]
            j -= 1
        arr[j + 1] = key
    return arr
''',
       description="实现插入排序，返回升序排列的新列表，不修改原列表。",
       public=[[[3, 1, 2]], [[5, 4, 3, 2, 1]]],
       hidden=[[[]], [[1]], [[2, 2, 1]], [[-1, -5, 3, 0]], [[1, 2, 3, 4]]],
       topic="排序算法", tags=("排序", "插入排序", "算法"))
    _t(key="selection_sort", title="选择排序", fn="selection_sort",
       solution='''def selection_sort(values):
    arr = list(values)
    n = len(arr)
    for i in range(n):
        min_index = i
        for j in range(i + 1, n):
            if arr[j] < arr[min_index]:
                min_index = j
        arr[i], arr[min_index] = arr[min_index], arr[i]
    return arr
''',
       description="实现选择排序，返回升序排列的新列表。",
       public=[[[4, 2, 5, 1]], [[]]],
       hidden=[[[1]], [[3, 3, 3]], [[-2, 5, 0, -8]], [[2, 1]]],
       topic="排序算法", tags=("排序", "选择排序", "算法"))
    _t(key="merge_sort", title="归并排序", fn="merge_sort",
       solution='''def merge_sort(values):
    if len(values) <= 1:
        return list(values)
    mid = len(values) // 2
    left = merge_sort(values[:mid])
    right = merge_sort(values[mid:])
    result = []
    i = j = 0
    while i < len(left) and j < len(right):
        if left[i] <= right[j]:
            result.append(left[i]); i += 1
        else:
            result.append(right[j]); j += 1
    result.extend(left[i:])
    result.extend(right[j:])
    return result
''',
       description="实现归并排序，返回升序排列的新列表。",
       public=[[[6, 2, 9, 1]], [[1, 2, 3]]],
       hidden=[[[]], [[5]], [[2, 2, 2]], [[-1, 4, -3, 0]], [[10, 9, 8, 7, 6, 5]]],
       topic="排序算法", tags=("排序", "归并排序", "递归"))
    _t(key="quick_sort", title="快速排序", fn="quick_sort",
       solution='''def quick_sort(values):
    if len(values) <= 1:
        return list(values)
    pivot = values[len(values) // 2]
    less = [x for x in values if x < pivot]
    equal = [x for x in values if x == pivot]
    greater = [x for x in values if x > pivot]
    return quick_sort(less) + equal + quick_sort(greater)
''',
       description="实现快速排序（可用任意划分方式），返回升序排列的新列表。",
       public=[[[3, 6, 1, 8]], [[]]],
       hidden=[[[1]], [[2, 1]], [[5, 5, 5]], [[-1, -3, 2, 0]]],
       topic="排序算法", tags=("排序", "快速排序", "递归"))
    _t(key="is_valid_brackets", title="有效括号匹配", fn="is_valid_brackets",
       solution='''def is_valid_brackets(text):
    pairs = {")": "(", "]": "[", "}": "{"}
    stack = []
    for c in text:
        if c in "([{":
            stack.append(c)
        elif c in pairs:
            if not stack or stack.pop() != pairs[c]:
                return False
    return not stack
''',
       description="判断只包含 ()[]{} 的字符串中括号是否按要求正确配对与嵌套。",
       public=[["()[]{}"], ["(]"]],
       hidden=[[""], ["("], [")"], ["([)]"], ["{[]}"], ["((()))"]],
       topic="栈与队列", tags=("栈", "字符串", "边界条件"))
    _t(key="eval_rpn", title="逆波兰表达式求值", fn="eval_rpn",
       solution='''def eval_rpn(tokens):
    stack = []
    for token in tokens:
        if token in ("+", "-", "*", "/"):
            b = stack.pop()
            a = stack.pop()
            if token == "+":
                stack.append(a + b)
            elif token == "-":
                stack.append(a - b)
            elif token == "*":
                stack.append(a * b)
            else:
                stack.append(int(a / b))
        else:
            stack.append(int(token))
    return stack[-1]
''',
       description="计算逆波兰表达式（tokens 为操作数和 + - * / 字符串列表），除法向零取整。",
       public=[[["2", "1", "+", "3", "*"]], [["4", "2", "/"]]],
       hidden=[[["5"]], [["2", "1", "-"]], [["10", "6", "9", "3", "+", "-11", "*", "/", "*", "17", "+", "5", "+"]], [["-3", "2", "*"]]],
       topic="栈与队列", tags=("栈", "表达式求值", "算法"))
    _t(key="next_greater", title="下一个更大元素", fn="next_greater",
       solution='''def next_greater(values):
    result = [-1] * len(values)
    stack = []
    for i, x in enumerate(values):
        while stack and values[stack[-1]] < x:
            result[stack.pop()] = x
        stack.append(i)
    return result
''',
       description="对列表中每个元素，找到其右侧第一个严格更大的元素；找不到时填 -1。",
       public=[[[2, 1, 2, 4, 3]], [[1, 2, 3]]],
       hidden=[[[]], [[5]], [[3, 2, 1]], [[1, 3, 2, 4]], [[5, 5, 6]]],
       topic="栈与队列", tags=("单调栈", "算法", "边界条件"))
    _t(key="daily_temperatures", title="每日温度等待天数", fn="daily_temperatures",
       solution='''def daily_temperatures(temps):
    result = [0] * len(temps)
    stack = []
    for i, t in enumerate(temps):
        while stack and temps[stack[-1]] < t:
            j = stack.pop()
            result[j] = i - j
        stack.append(i)
    return result
''',
       description="给定每日温度列表，返回每天需要等待多少天才会出现更高温度；之后没有更高温度则为 0。",
       public=[[[73, 74, 75, 71, 69, 72, 76, 73]]],
       hidden=[[[]], [[5]], [[5, 5, 5]], [[30, 40, 50, 60]], [[60, 50, 40]]],
       topic="栈与队列", tags=("单调栈", "算法"))
    _t(key="hanoi_moves", title="汉诺塔最少移动次数", fn="hanoi_moves",
       solution='''def hanoi_moves(n):
    return 2 ** n - 1
''',
       description="计算将 n 个圆盘从一根柱子借助另一根柱子移动到第三根柱子的最少移动次数。",
       public=[[1], [3]],
       hidden=[[0], [2], [10], [20]],
       topic="递归", tags=("递归", "数学", "递推"))
    _t(key="permutation_count", title="不同元素的全排列数", fn="permutation_count",
       solution='''def permutation_count(n):
    result = 1
    for i in range(2, n + 1):
        result *= i
    return result
''',
       description="返回 n 个互不相同元素的全排列个数。",
       public=[[3], [0]],
       hidden=[[1], [5], [8]],
       topic="递归", tags=("递归", "数学", "排列"))
    _t(key="climb_stairs", title="爬楼梯方案数", fn="climb_stairs",
       solution='''def climb_stairs(n):
    if n <= 1:
        return 1
    a, b = 1, 2
    for _ in range(3, n + 1):
        a, b = b, a + b
    return b
''',
       description="每次可以爬 1 级或 2 级台阶，返回爬完 n 级台阶的不同方法数。",
       public=[[2], [3]],
       hidden=[[0], [1], [5], [10], [20]],
       topic="动态规划", tags=("动态规划", "递推", "边界条件"))
    _t(key="max_subarray_sum", title="最大连续子数组和", fn="max_subarray_sum",
       solution='''def max_subarray_sum(values):
    best = current = values[0]
    for x in values[1:]:
        current = max(x, current + x)
        best = max(best, current)
    return best
''',
       description="在非空整数列表中找出和最大的连续子列表，返回该最大和。",
       public=[[[-2, 1, -3, 4, -1, 2, 1, -5, 4]], [[1]]],
       hidden=[[[-1]], [[-5, -2, -8]], [[5, 4, -1, 7, 8]], [[1, -2, 3, 4, -1]]],
       topic="动态规划", tags=("动态规划", "Kadane", "算法"))
    _t(key="coin_change_min", title="最少硬币数", fn="coin_change_min",
       solution='''def coin_change_min(coins, amount):
    inf = amount + 1
    dp = [0] + [inf] * amount
    for x in range(1, amount + 1):
        for coin in coins:
            if coin <= x and dp[x - coin] + 1 < dp[x]:
                dp[x] = dp[x - coin] + 1
    return dp[amount] if dp[amount] <= amount else -1
''',
       description="给定硬币面值列表（每种硬币数量不限）与目标金额 amount，返回凑出金额所需的最少硬币数；无法凑出返回 -1。",
       public=[[[1, 2, 5], 11], [[2], 3]],
       hidden=[[[1], 0], [[5], 0], [[2, 5], 6], [[3, 7], 5], [[1, 3, 4], 6]],
       topic="动态规划", tags=("动态规划", "硬币找零", "边界条件"))
    _t(key="lis_length", title="最长严格递增子序列长度", fn="lis_length",
       solution='''def lis_length(values):
    if not values:
        return 0
    tails = []
    for x in values:
        lo, hi = 0, len(tails)
        while lo < hi:
            mid = (lo + hi) // 2
            if tails[mid] < x:
                lo = mid + 1
            else:
                hi = mid
        if lo == len(tails):
            tails.append(x)
        else:
            tails[lo] = x
    return len(tails)
''',
       description="返回整数列表的最长严格递增子序列长度（子序列不要求连续）。",
       public=[[[10, 9, 2, 5, 3, 7, 101, 18]], [[1, 1, 1]]],
       hidden=[[[]], [[5]], [[7, 7, 7, 7]], [[1, 2, 3, 4]], [[4, 3, 2, 1]], [[3, 1, 2, 5, 4, 6]]],
       topic="动态规划", tags=("动态规划", "子序列", "二分查找"))
    _t(key="knapsack_01", title="0-1 背包最大价值", fn="knapsack_01",
       solution='''def knapsack_01(weights, values, capacity):
    dp = [0] * (capacity + 1)
    for w, v in zip(weights, values):
        for cap in range(capacity, w - 1, -1):
            dp[cap] = max(dp[cap], dp[cap - w] + v)
    return dp[capacity]
''',
       description="给定物品重量 weights、价值 values 与背包容量 capacity，每件物品最多选一次，返回可装下的最大总价值。",
       public=[[[1, 3, 4], [15, 20, 30], 4], [[2], [5], 1]],
       hidden=[[[], [], 10], [[1], [1], 0], [[2, 3, 4], [3, 4, 5], 5], [[5, 4, 6], [10, 40, 30], 8], [[1, 2, 3], [6, 10, 12], 6]],
       topic="动态规划", tags=("动态规划", "背包", "边界条件"))
    _t(key="jump_game", title="跳跃游戏可达性", fn="jump_game",
       solution='''def jump_game(nums):
    reach = 0
    for i, step in enumerate(nums):
        if i > reach:
            return False
        reach = max(reach, i + step)
    return True
''',
       description="从下标 0 出发，每个元素表示在该位置最多可跳跃的步数，判断能否到达最后一个下标。",
       public=[[[2, 3, 1, 1, 4]], [[3, 2, 1, 0, 4]]],
       hidden=[[[0]], [[1]], [[2, 0, 0]], [[1, 0, 1]], [[5, 0, 0, 0, 0, 0]]],
       topic="贪心算法", tags=("贪心", "算法", "边界条件"))
    _t(key="trapping_rain_water", title="接雨水最大容量", fn="trapping_rain_water",
       solution='''def trapping_rain_water(height):
    left, right = 0, len(height) - 1
    left_max = right_max = total = 0
    while left < right:
        if height[left] < height[right]:
            left_max = max(left_max, height[left])
            total += left_max - height[left]
            left += 1
        else:
            right_max = max(right_max, height[right])
            total += right_max - height[right]
            right -= 1
    return total
''',
       description="给定柱子高度列表，计算下雨后这些柱子之间最多能接住多少单位雨水。",
       public=[[[0, 1, 0, 2, 1, 0, 1, 3, 2, 1, 2, 1]], [[1, 2, 3]]],
       hidden=[[[]], [[5]], [[1, 2, 3, 4]], [[4, 3, 2, 1]], [[2, 0, 2]], [[3, 0, 3, 0, 3]]],
       topic="双指针", tags=("双指针", "算法", "边界条件"))
    _t(key="three_sum_count", title="三数之和等于目标的三元组个数", fn="three_sum_count",
       solution='''def three_sum_count(values, target):
    arr = sorted(values)
    n = len(arr)
    count = 0
    for i in range(n - 2):
        if i > 0 and arr[i] == arr[i - 1]:
            continue
        lo, hi = i + 1, n - 1
        while lo < hi:
            s = arr[i] + arr[lo] + arr[hi]
            if s < target:
                lo += 1
            elif s > target:
                hi -= 1
            else:
                count += 1
                while lo < hi and arr[lo] == arr[lo + 1]:
                    lo += 1
                while lo < hi and arr[hi] == arr[hi - 1]:
                    hi -= 1
                lo += 1
                hi -= 1
    return count
''',
       description="统计列表中不重复的三元组（按值，不考虑顺序）的个数，使其元素之和等于 target。",
       public=[[[-1, 0, 1, 2, -1, -4], 0], [[1, 2, 3], 10]],
       hidden=[[[], 0], [[1, 1, 1], 3], [[1, 1, 1, 1], 3], [[0, 0, 0], 0]],
       topic="双指针", tags=("双指针", "排序", "去重"))


# ═══════════════════════════════════════════════════════════════════
# 数学 / 统计 / 向量 / 机器学习指标
# ═══════════════════════════════════════════════════════════════════

def _f_stats():
    _t(key="mean", title="计算平均值", fn="mean",
       solution='''def mean(values):
    if not values:
        return None
    return round(sum(values) / len(values), 4)
''',
       description="返回数值列表的算术平均值，保留 4 位小数；空列表返回 None。",
       public=[[[1, 2, 3, 4]], [[]]],
       hidden=[[[5]], [[-1, 1]], [[2.5, 3.5, 4.0]], [[10, 20, 30, 40, 50]]],
       topic="统计计算", tags=("统计", "列表", "边界条件"))
    _t(key="median", title="计算中位数", fn="median",
       solution='''def median(values):
    if not values:
        return None
    ordered = sorted(values)
    n = len(ordered)
    mid = n // 2
    if n % 2:
        return ordered[mid]
    return (ordered[mid - 1] + ordered[mid]) / 2
''',
       description="返回数值列表的中位数（偶数个元素时取中间两数的平均值）；空列表返回 None。",
       public=[[[1, 3, 2]], [[1, 2, 3, 4]]],
       hidden=[[[]], [[7]], [[5, 1, 3, 3]], [[-2, 0, 2, 4, 6]], [[10, 2]]],
       topic="统计计算", tags=("统计", "排序", "边界条件"))
    _t(key="mode", title="计算众数", fn="mode",
       solution='''def mode(values):
    if not values:
        return None
    counts = {}
    for x in values:
        counts[x] = counts.get(x, 0) + 1
    best_count = max(counts.values())
    return min(x for x, c in counts.items() if c == best_count)
''',
       description="返回出现次数最多的元素；若多个元素并列，返回其中最小的；空列表返回 None。",
       public=[[[1, 2, 2, 3]], [[4, 4, 1, 1]]],
       hidden=[[[]], [[5]], [[3, 1, 2, 3, 1]], [[-1, -1, 0]], [[7, 7, 7]]],
       topic="统计计算", tags=("统计", "字典", "众数"))
    _t(key="variance_population", title="总体方差", fn="variance_population",
       solution='''def variance_population(values):
    if not values:
        return None
    m = sum(values) / len(values)
    return round(sum((x - m) ** 2 for x in values) / len(values), 4)
''',
       description="计算数值列表的总体方差（除以 n），结果保留 4 位小数；空列表返回 None。",
       public=[[[1, 2, 3, 4]], [[5]]],
       hidden=[[[]], [[2, 4]], [[1, 1, 1]], [[-1, 1]], [[10, 12, 14, 16]]],
       topic="统计计算", tags=("统计", "方差", "边界条件"))
    _t(key="std_dev_population", title="总体标准差", fn="std_dev_population",
       solution='''def std_dev_population(values):
    if not values:
        return None
    m = sum(values) / len(values)
    var = sum((x - m) ** 2 for x in values) / len(values)
    return round(var ** 0.5, 4)
''',
       description="计算数值列表的总体标准差（除以 n），结果保留 4 位小数；空列表返回 None。",
       public=[[[1, 2, 3, 4]], [[]]],
       hidden=[[[5]], [[2, 4]], [[1, 1, 1]], [[-1, 1]], [[10, 12, 14, 16]]],
       topic="统计计算", tags=("统计", "标准差", "边界条件"))
    _t(key="correlation", title="皮尔逊相关系数", fn="correlation",
       solution='''def correlation(xs, ys):
    if len(xs) != len(ys) or len(xs) < 2:
        return None
    n = len(xs)
    mx = sum(xs) / n
    my = sum(ys) / n
    cov = sum((x - mx) * (y - my) for x, y in zip(xs, ys))
    vx = sum((x - mx) ** 2 for x in xs)
    vy = sum((y - my) ** 2 for y in ys)
    if vx == 0 or vy == 0:
        return None
    return round(cov / (vx ** 0.5 * vy ** 0.5), 4)
''',
       description="计算两个等长数值列表的皮尔逊相关系数，保留 4 位小数；长度不一致、少于 2 个点或方差为 0 时返回 None。",
       public=[[[1, 2, 3], [2, 4, 6]], [[1, 2, 3], [3, 2, 1]]],
       hidden=[[[], []], [[1], [2]], [[1, 1, 1], [1, 2, 3]], [[1, 2, 3], [1, 2]], [[2, 3, 5, 7], [4, 5, 7, 10]]],
       topic="统计计算", tags=("统计", "相关系数", "边界条件"))
    _t(key="minmax_normalize", title="最小-最大归一化", fn="minmax_normalize",
       solution='''def minmax_normalize(values):
    if not values:
        return []
    lo, hi = min(values), max(values)
    if hi == lo:
        return [0.0 for _ in values]
    return [round((x - lo) / (hi - lo), 4) for x in values]
''',
       description="将数值列表线性归一化到 [0, 1]，结果保留 4 位小数；所有值相同时返回全 0。",
       public=[[[1, 2, 3, 4]], [[5, 5, 5]]],
       hidden=[[[]], [[10, 0]], [[-2, 0, 2]], [[1]], [[0, 5, 10]]],
       topic="数据预处理", tags=("归一化", "列表", "边界条件"))
    _t(key="percentile", title="百分位数（线性插值）", fn="percentile",
       solution='''def percentile(values, p):
    if not values:
        return None
    ordered = sorted(values)
    if len(ordered) == 1:
        return ordered[0]
    rank = (len(ordered) - 1) * p / 100.0
    low = int(rank)
    high = min(low + 1, len(ordered) - 1)
    frac = rank - low
    return round(ordered[low] + (ordered[high] - ordered[low]) * frac, 4)
''',
       description="使用线性插值计算百分位数：位置 rank=(n-1)*p/100，结果保留 4 位小数。",
       public=[[[1, 2, 3, 4], 50], [[10, 20, 30], 25]],
       hidden=[[[], 50], [[5], 90], [[1, 2, 3, 4], 0], [[1, 2, 3, 4], 100], [[5, 1, 3, 2], 75]],
       topic="统计计算", tags=("统计", "百分位数", "边界条件"))
    _t(key="dot_product", title="向量点积", fn="dot_product",
       solution='''def dot_product(a, b):
    if len(a) != len(b):
        return None
    return sum(x * y for x, y in zip(a, b))
''',
       description="计算两个等长数值向量的点积；长度不一致返回 None。",
       public=[[[1, 2, 3], [4, 5, 6]], [[], []]],
       hidden=[[[1, 2], [3]], [[-1, 2], [3, -4]], [[0.5, 2.0], [2.0, 1.0]], [[5], [0]]],
       topic="向量计算", tags=("向量", "点积", "边界条件"))
    _t(key="cosine_similarity", title="余弦相似度", fn="cosine_similarity",
       solution='''def cosine_similarity(a, b):
    if len(a) != len(b) or not a:
        return None
    dot = sum(x * y for x, y in zip(a, b))
    na = sum(x * x for x in a) ** 0.5
    nb = sum(y * y for y in b) ** 0.5
    if na == 0 or nb == 0:
        return None
    return round(dot / (na * nb), 4)
''',
       description="计算两个等长非零数值向量的余弦相似度，保留 4 位小数；非法输入返回 None。",
       public=[[[1, 0], [0, 1]], [[1, 2, 3], [2, 4, 6]]],
       hidden=[[[], []], [[1, 2], [1]], [[0, 0], [1, 2]], [[1, 0], [1, 0]], [[-1, 1], [1, 1]]],
       topic="向量计算", tags=("向量", "余弦相似度", "边界条件"))
    _t(key="euclidean_distance", title="欧氏距离", fn="euclidean_distance",
       solution='''def euclidean_distance(a, b):
    if len(a) != len(b):
        return None
    return round(sum((x - y) ** 2 for x, y in zip(a, b)) ** 0.5, 4)
''',
       description="计算两个等长数值向量的欧氏距离，保留 4 位小数；长度不一致返回 None。",
       public=[[[0, 0], [3, 4]], [[1, 2, 3], [1, 2, 3]]],
       hidden=[[[], []], [[1], [2]], [[-1, -2], [2, 2]], [[1, 2], [1]], [[0.5, 1.5], [1.5, 3.5]]],
       topic="向量计算", tags=("向量", "距离", "KNN"))
    _t(key="manhattan_distance", title="曼哈顿距离", fn="manhattan_distance",
       solution='''def manhattan_distance(a, b):
    if len(a) != len(b):
        return None
    return sum(abs(x - y) for x, y in zip(a, b))
''',
       description="计算两个等长数值向量的曼哈顿距离（各坐标差绝对值之和）；长度不一致返回 None。",
       public=[[[1, 2, 3], [4, 0, 3]], [[0, 0], [2, 3]]],
       hidden=[[[], []], [[5], [5]], [[-1, -2], [2, 2]], [[1, 2], [1]], [[10, 0], [0, 10]]],
       topic="向量计算", tags=("向量", "距离", "KNN"))
    _t(key="vector_add", title="向量相加", fn="vector_add",
       solution='''def vector_add(a, b):
    if len(a) != len(b):
        return None
    return [round(x + y, 4) for x, y in zip(a, b)]
''',
       description="返回两个等长数值向量逐元素相加的新列表（保留 4 位小数）；长度不一致返回 None。",
       public=[[[1, 2], [3, 4]], [[] , []]],
       hidden=[[[1, 2, 3], [4, 5]], [[-1, 0], [1, 0]], [[0.1, 0.2], [0.2, 0.3]], [[7], [8]]],
       topic="向量计算", tags=("向量", "数组运算", "边界条件"))
    _t(key="scalar_multiply", title="向量数乘", fn="scalar_multiply",
       solution='''def scalar_multiply(values, k):
    return [round(x * k, 4) for x in values]
''',
       description="将数值向量每个元素乘以标量 k，返回新列表（保留 4 位小数）。",
       public=[[[1, 2, 3], 2], [[], 5]],
       hidden=[[[1, -2, 0], -3], [[0.5, 1.5], 2], [[5], 0]],
       topic="向量计算", tags=("向量", "数组运算"))
    _t(key="softmax", title="Softmax 概率分布", fn="softmax",
       solution='''def softmax(values):
    if not values:
        return []
    m = max(values)
    exps = [2.718281828459045 ** (x - m) for x in values]
    total = sum(exps)
    return [round(e / total, 4) for e in exps]
''',
       description="对数值列表计算数值稳定的 Softmax（先减去最大值），返回保留 4 位小数的概率列表。",
       public=[[[1.0, 2.0]], [[0.0, 0.0]]],
       hidden=[[[]], [[5.0]], [[1000.0, 1000.0]], [[-1.0, 0.0, 1.0]]],
       topic="机器学习基础", tags=("Softmax", "分类", "数值稳定"))
    _t(key="sigmoid", title="Sigmoid 函数", fn="sigmoid",
       solution='''def sigmoid(x):
    import math
    return round(1 / (1 + math.exp(-x)), 4)
''',
       description="计算 Sigmoid 函数 1/(1+e^(-x)) 的值，保留 4 位小数。",
       public=[[0.0], [2.0]],
       hidden=[[-2.0], [10.0], [-10.0], [0.5]],
       topic="机器学习基础", tags=("Sigmoid", "数学"))
    _t(key="weighted_average", title="加权平均分", fn="weighted_average",
       solution='''def weighted_average(values, weights):
    if not values or len(values) != len(weights):
        return None
    total_weight = sum(weights)
    if total_weight == 0:
        return None
    return round(sum(v * w for v, w in zip(values, weights)) / total_weight, 4)
''',
       description="按权重计算加权平均值，保留 4 位小数；列表为空、长度不一致或权重和为 0 时返回 None。",
       public=[[[80, 90, 100], [0.2, 0.3, 0.5]], [[100, 50], [1, 1]]],
       hidden=[[[], []], [[1, 2], [1]], [[5, 5], [0, 0]], [[90, 60, 75], [0.5, 0.25, 0.25]]],
       topic="成绩统计", tags=("加权平均", "统计", "边界条件"))
    for win in (2, 3, 4):
        _t(key=f"moving_average_{win}", title=f"窗口为 {win} 的移动平均", fn="moving_average",
           solution=f'''def moving_average(values):
    window = {win}
    if len(values) < window:
        return []
    result = []
    for i in range(len(values) - window + 1):
        result.append(round(sum(values[i:i + window]) / window, 4))
    return result
''',
           description=f"计算数值列表窗口大小为 {win} 的简单移动平均，返回长度为 len(values)-{win}+1 的列表（保留 4 位小数）；不足一个窗口返回空列表。",
           public=[[[1, 2, 3, 4, 5]], [[1, 2]]],
           hidden=[[[]], [[1, 2, 3]], [[5, 5, 5, 5, 5]], [[-1, 0, 1, 2, 3, 4]]],
           topic="数据处理", tags=("滑动窗口", "统计", "边界条件"))
    _t(key="linear_slope", title="一元线性回归斜率", fn="linear_slope",
       solution='''def linear_slope(xs, ys):
    if len(xs) != len(ys) or len(xs) < 2:
        return None
    n = len(xs)
    mx = sum(xs) / n
    my = sum(ys) / n
    denom = sum((x - mx) ** 2 for x in xs)
    if denom == 0:
        return None
    return round(sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / denom, 4)
''',
       description="根据最小二乘法计算一元线性回归 y = kx + b 的斜率 k，保留 4 位小数；数据不足或 x 方差为 0 返回 None。",
       public=[[[1, 2, 3], [2, 4, 6]], [[0, 1, 2], [1, 3, 5]]],
       hidden=[[[], []], [[1], [2]], [[1, 1, 1], [1, 2, 3]], [[1, 2, 3], [1, 2]], [[2, 4, 6, 8], [5, 9, 15, 19]]],
       topic="机器学习基础", tags=("线性回归", "统计", "边界条件"))
    _t(key="linear_intercept", title="一元线性回归截距", fn="linear_intercept",
       solution='''def linear_intercept(xs, ys):
    if len(xs) != len(ys) or len(xs) < 2:
        return None
    n = len(xs)
    mx = sum(xs) / n
    my = sum(ys) / n
    denom = sum((x - mx) ** 2 for x in xs)
    if denom == 0:
        return None
    k = sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / denom
    return round(my - k * mx, 4)
''',
       description="计算一元线性回归 y = kx + b 的截距 b，保留 4 位小数；数据不足或 x 方差为 0 返回 None。",
       public=[[[1, 2, 3], [3, 5, 7]], [[0, 1], [1, 2]]],
       hidden=[[[], []], [[1], [1]], [[1, 1], [1, 2]], [[1, 2, 3], [1, 2]], [[2, 4, 6], [3, 6, 9]]],
       topic="机器学习基础", tags=("线性回归", "统计", "边界条件"))
    _t(key="linear_predict", title="一元线性回归预测", fn="linear_predict",
       solution='''def linear_predict(xs, ys, x):
    if len(xs) != len(ys) or len(xs) < 2:
        return None
    n = len(xs)
    mx = sum(xs) / n
    my = sum(ys) / n
    denom = sum((a - mx) ** 2 for a in xs)
    if denom == 0:
        return None
    k = sum((a - mx) * (b - my) for a, b in zip(xs, ys)) / denom
    b = my - k * mx
    return round(k * x + b, 4)
''',
       description="用最小二乘拟合直线 y=kx+b 后预测 x 处的 y 值，保留 4 位小数；非法输入返回 None。",
       public=[[[1, 2, 3], [2, 4, 6], 4], [[0, 1], [1, 3], 2]],
       hidden=[[[], [], 1], [[1], [2], 3], [[2, 2], [1, 3], 5], [[1, 2, 3], [1, 2], 4], [[1, 2, 3], [2, 4, 7], 10]],
       topic="机器学习基础", tags=("线性回归", "预测", "边界条件"))
    _t(key="r2_score", title="决定系数 R²", fn="r2_score",
       solution='''def r2_score(y_true, y_pred):
    if len(y_true) != len(y_pred) or not y_true:
        return None
    mean_y = sum(y_true) / len(y_true)
    ss_tot = sum((y - mean_y) ** 2 for y in y_true)
    ss_res = sum((y - p) ** 2 for y, p in zip(y_true, y_pred))
    if ss_tot == 0:
        return 1.0 if ss_res == 0 else None
    return round(1 - ss_res / ss_tot, 4)
''',
       description="计算回归模型的决定系数 R² = 1 - SS_res/SS_tot，保留 4 位小数；长度不一致或空列表返回 None。",
       public=[[[3, 5, 7], [3, 5, 7]], [[3, 5, 7], [4, 5, 6]]],
       hidden=[[[], []], [[1, 2], [1]], [[5, 5], [5, 5]], [[5, 5], [4, 5]], [[1, 2, 3], [2, 2, 2]]],
       topic="机器学习基础", tags=("模型评估", "回归", "边界条件"))


def _f_ml_metrics():
    _t(key="accuracy_score", title="分类准确率", fn="accuracy_score",
       solution='''def accuracy_score(y_true, y_pred):
    if len(y_true) != len(y_pred):
        return None
    if not y_true:
        return 0.0
    correct = sum(1 for a, b in zip(y_true, y_pred) if a == b)
    return round(correct / len(y_true), 4)
''',
       description="返回分类预测准确率（预测正确的样本占比），保留 4 位小数；空列表返回 0.0，长度不一致返回 None。",
       public=[[["cat", "dog", "cat"], ["cat", "cat", "cat"]], [[1, 1], [1, 1]]],
       hidden=[[[], []], [[1, 2], [1]], [[1, 2, 3, 4], [1, 2, 3, 5]], [[0, 0, 0], [1, 1, 1]]],
       topic="模型评估", tags=("分类", "准确率", "指标"))
    _t(key="confusion_counts", title="二分类混淆矩阵计数", fn="confusion_counts",
       solution='''def confusion_counts(y_true, y_pred):
    tp = fp = tn = fn = 0
    for t, p in zip(y_true, y_pred):
        if t == 1 and p == 1:
            tp += 1
        elif t == 0 and p == 1:
            fp += 1
        elif t == 0 and p == 0:
            tn += 1
        elif t == 1 and p == 0:
            fn += 1
    return [tp, fp, tn, fn]
''',
       description="给定真实标签与预测标签（0/1），返回 [TP, FP, TN, FN] 列表。",
       public=[[[1, 0, 1, 0], [1, 0, 0, 0]], [[1, 1], [1, 1]]],
       hidden=[[[], []], [[0, 0], [1, 1]], [[1, 0], [0, 1]], [[1, 1, 0, 0, 1], [1, 0, 0, 1, 1]]],
       topic="模型评估", tags=("分类", "混淆矩阵", "指标"))
    _t(key="precision_score", title="精确率 Precision", fn="precision_score",
       solution='''def precision_score(y_true, y_pred):
    tp = sum(1 for t, p in zip(y_true, y_pred) if t == 1 and p == 1)
    fp = sum(1 for t, p in zip(y_true, y_pred) if t == 0 and p == 1)
    if tp + fp == 0:
        return 0.0
    return round(tp / (tp + fp), 4)
''',
       description="计算二分类精确率 TP/(TP+FP)，保留 4 位小数；没有预测为正类的样本时返回 0.0。",
       public=[[[1, 0, 1, 0], [1, 0, 0, 1]], [[1, 0], [0, 0]]],
       hidden=[[[], []], [[0, 0], [1, 1]], [[1, 1, 0], [1, 1, 0]], [[1, 0, 0, 0], [1, 1, 0, 0]]],
       topic="模型评估", tags=("分类", "精确率", "指标"))
    _t(key="recall_score", title="召回率 Recall", fn="recall_score",
       solution='''def recall_score(y_true, y_pred):
    tp = sum(1 for t, p in zip(y_true, y_pred) if t == 1 and p == 1)
    fn = sum(1 for t, p in zip(y_true, y_pred) if t == 1 and p == 0)
    if tp + fn == 0:
        return 0.0
    return round(tp / (tp + fn), 4)
''',
       description="计算二分类召回率 TP/(TP+FN)，保留 4 位小数；没有真实正类样本时返回 0.0。",
       public=[[[1, 0, 1, 0], [1, 0, 0, 1]], [[0, 0], [1, 0]]],
       hidden=[[[], []], [[1, 1], [0, 0]], [[1, 1, 0], [1, 0, 0]], [[0, 1, 1, 1], [0, 1, 1, 0]]],
       topic="模型评估", tags=("分类", "召回率", "指标"))
    _t(key="f1_score_binary", title="F1 分数", fn="f1_score_binary",
       solution='''def f1_score_binary(y_true, y_pred):
    tp = sum(1 for t, p in zip(y_true, y_pred) if t == 1 and p == 1)
    fp = sum(1 for t, p in zip(y_true, y_pred) if t == 0 and p == 1)
    fn = sum(1 for t, p in zip(y_true, y_pred) if t == 1 and p == 0)
    denom = 2 * tp + fp + fn
    if denom == 0:
        return 0.0
    return round(2 * tp / denom, 4)
''',
       description="计算二分类 F1 分数 2TP/(2TP+FP+FN)，保留 4 位小数；分母为 0 时返回 0.0。",
       public=[[[1, 0, 1, 0], [1, 0, 0, 1]], [[1, 1], [1, 1]]],
       hidden=[[[], []], [[0, 0], [1, 1]], [[1, 0, 0], [1, 0, 0]], [[1, 1, 0, 0], [1, 0, 1, 0]]],
       topic="模型评估", tags=("分类", "F1", "指标"))
    _t(key="mse", title="均方误差 MSE", fn="mse",
       solution='''def mse(y_true, y_pred):
    if len(y_true) != len(y_pred) or not y_true:
        return None
    return round(sum((t - p) ** 2 for t, p in zip(y_true, y_pred)) / len(y_true), 4)
''',
       description="计算回归均方误差 MSE，保留 4 位小数；空列表或长度不一致返回 None。",
       public=[[[3, 5, 7], [2, 5, 8]], [[1, 2], [1, 2]]],
       hidden=[[[], []], [[1, 2], [1]], [[5], [2]], [[-1, 0, 1], [0, 0, 1]]],
       topic="模型评估", tags=("回归", "MSE", "指标"))
    _t(key="rmse", title="均方根误差 RMSE", fn="rmse",
       solution='''def rmse(y_true, y_pred):
    if len(y_true) != len(y_pred) or not y_true:
        return None
    value = sum((t - p) ** 2 for t, p in zip(y_true, y_pred)) / len(y_true)
    return round(value ** 0.5, 4)
''',
       description="计算回归均方根误差 RMSE，保留 4 位小数；空列表或长度不一致返回 None。",
       public=[[[3, 5, 7], [2, 5, 8]], [[1, 2], [1, 2]]],
       hidden=[[[], []], [[1, 2], [1]], [[5], [2]], [[-1, 0, 1], [0, 0, 1]]],
       topic="模型评估", tags=("回归", "RMSE", "指标"))
    _t(key="mae", title="平均绝对误差 MAE", fn="mae",
       solution='''def mae(y_true, y_pred):
    if len(y_true) != len(y_pred) or not y_true:
        return None
    return round(sum(abs(t - p) for t, p in zip(y_true, y_pred)) / len(y_true), 4)
''',
       description="计算回归平均绝对误差 MAE，保留 4 位小数；空列表或长度不一致返回 None。",
       public=[[[3, 5, 7], [2, 5, 8]], [[1, 2], [1, 2]]],
       hidden=[[[], []], [[1, 2], [1]], [[5], [2]], [[-1, 0, 1], [0, 0, 1]]],
       topic="模型评估", tags=("回归", "MAE", "指标"))
    _t(key="threshold_predict", title="阈值二分类预测", fn="threshold_predict",
       solution='''def threshold_predict(probabilities, threshold=0.5):
    return [1 if p >= threshold else 0 for p in probabilities]
''',
       description="将概率列表按阈值转换为 0/1 预测列表：p 大于等于 threshold 预测为 1，否则为 0。",
       public=[[[0.2, 0.5, 0.9]]], hidden=[[[], 0.5], [[0.49, 0.51], 0.5], [[0.7, 0.8], 0.75], [[0.0], 0.0]],
       topic="机器学习基础", tags=("分类", "阈值", "边界条件"))
    _t(key="argmax", title="返回最大值下标", fn="argmax",
       solution='''def argmax(values):
    if not values:
        return -1
    best_index = 0
    for i in range(1, len(values)):
        if values[i] > values[best_index]:
            best_index = i
    return best_index
''',
       description="返回列表中最大元素的下标；若有多个最大值返回第一个下标；空列表返回 -1。",
       public=[[[1, 3, 2]], [[5, 5, 1]]],
       hidden=[[[]], [[7]], [[-1, -5, -2]], [[1, 2, 3, 4]], [[2, 1, 2]]],
       topic="机器学习基础", tags=("列表", "最大值", "边界条件"))
    _t(key="knn_majority_vote", title="KNN 多数投票", fn="knn_majority_vote",
       solution='''def knn_majority_vote(labels):
    if not labels:
        return None
    counts = {}
    for label in labels:
        counts[label] = counts.get(label, 0) + 1
    best = max(counts.values())
    winners = [label for label, c in counts.items() if c == best]
    return sorted(winners)[0] if all(isinstance(x, (int, float)) for x in winners) else min(winners)
''',
       description="给定邻居标签列表，返回出现次数最多的标签；票数并列时返回字典序最小（数值取最小）的标签；空列表返回 None。",
       public=[[["cat", "dog", "cat"]], [["b", "a"]]],
       hidden=[[[]], [["x"]], [["a", "b", "b", "a"]], [[2, 1, 1]], [["dog", "cat", "dog", "cat", "dog"]]],
       topic="机器学习基础", tags=("KNN", "分类", "投票"))
    _t(key="nearest_index", title="最近邻样本下标", fn="nearest_index",
       solution='''def nearest_index(points, target):
    if not points:
        return -1
    best = 0
    best_dist = None
    for i, point in enumerate(points):
        dist = sum((a - b) ** 2 for a, b in zip(point, target))
        if best_dist is None or dist < best_dist:
            best_dist = dist
            best = i
    return best
''',
       description="points 为二维坐标列表，返回与 target 欧氏距离平方最小的点下标；距离相同取最小下标；空列表返回 -1。",
       public=[[[[0, 0], [3, 4], [1, 1]], [2, 2]], [[[1, 1], [2, 2]], [0, 0]]],
       hidden=[[[], [1, 1]], [[[5, 5]], [0, 0]], [[[1, 0], [0, 1]], [0, 0]], [[[2, 2], [1, 1], [3, 3]], [2, 2]]],
       topic="机器学习基础", tags=("KNN", "距离", "边界条件"))


def _f_data_processing():
    _t(key="clean_scores", title="清理缺失成绩", fn="clean_scores",
       solution='''def clean_scores(values):
    return [x for x in values if x is not None]
''',
       description="去除成绩列表中为 None 的缺失项，保留 0 分等合法值，保持原顺序。",
       public=[[[90, None, 0, 75]], [[None, None]]],
       hidden=[[[]], [[0]], [[100, None]], [[None, 60, None, 60]], [[85.5, 0.0]]],
       topic="数据清洗", tags=("数据清洗", "缺失值", "列表"))
    _t(key="fill_missing_mean", title="均值填充缺失值", fn="fill_missing_mean",
       solution='''def fill_missing_mean(values):
    present = [x for x in values if x is not None]
    if not present:
        return [0.0 for _ in values]
    avg = round(sum(present) / len(present), 2)
    return [avg if x is None else x for x in values]
''',
       description="将列表中的 None 用非空数值的平均值（保留 2 位小数）填充；全部缺失时填 0.0。",
       public=[[[80, None, 100]], [[None, None]]],
       hidden=[[[]], [[60, 60]], [[None, 10, 20]], [[0, None, 0, 0]], [[85, 95, None]]],
       topic="数据清洗", tags=("数据清洗", "缺失值", "均值"))
    _t(key="remove_outliers_iqr", title="IQR 法剔除异常值", fn="remove_outliers_iqr",
       solution='''def remove_outliers_iqr(values):
    if len(values) < 4:
        return list(values)
    ordered = sorted(values)
    def quantile(p):
        rank = (len(ordered) - 1) * p
        low = int(rank)
        high = min(low + 1, len(ordered) - 1)
        return ordered[low] + (ordered[high] - ordered[low]) * (rank - low)
    q1 = quantile(0.25)
    q3 = quantile(0.75)
    iqr = q3 - q1
    low = q1 - 1.5 * iqr
    high = q3 + 1.5 * iqr
    return [x for x in values if low <= x <= high]
''',
       description="使用四分位距（线性插值分位数）剔除小于 Q1-1.5*IQR 或大于 Q3+1.5*IQR 的异常值，元素不足 4 个时原样返回。",
       public=[[[1, 2, 3, 4, 5, 100]], [[10, 10, 10, 10]]],
       hidden=[[[]], [[1, 2, 3]], [[1, 1, 1, 1, 1, 99]], [[-5, -1, 0, 1, 5]], [[2, 4, 6, 8, 10]]],
       topic="数据清洗", tags=("数据清洗", "异常值", "IQR"))
    _t(key="parse_csv_line", title="解析简单 CSV 行", fn="parse_csv_line",
       solution='''def parse_csv_line(line):
    if not line:
        return []
    return [part.strip() for part in line.split(",")]
''',
       description="将逗号分隔的一行文本拆分为字段列表，并去除每个字段首尾空白；空行返回空列表。",
       public=[["a, b, c"], ["1,2"]],
       hidden=[[""], ["single"], [" a , b ,c "], ["x,,z"], ["  "]],
       topic="数据处理", tags=("CSV", "字符串", "清洗"))
    _t(key="dedupe_records", title="按字段去重记录", fn="dedupe_records",
       solution='''def dedupe_records(records, key):
    seen = set()
    result = []
    for row in records:
        value = row.get(key)
        if value not in seen:
            seen.add(value)
            result.append(row)
    return result
''',
       description="records 为字典列表，按字段 key 的值去重，保留该键首次出现的记录，保持顺序。",
       public=[[[{"id": 1, "n": "a"}, {"id": 2, "n": "b"}, {"id": 1, "n": "c"}], "id"]],
       hidden=[[[], "id"], [[{"id": 1, "n": "a"}, {"id": 1, "n": "b"}], "id"], [[{"k": "x"}, {"k": "y"}], "k"], [[{"id": None}, {"id": None}], "id"]],
       topic="数据处理", tags=("记录去重", "列表", "字典"))
    _t(key="sort_records_multi", title="记录多字段排序", fn="sort_records_multi",
       solution='''def sort_records_multi(records):
    return sorted(records, key=lambda r: (r.get("score", 0), r.get("name", "")), reverse=True)
''',
       description="按 score 降序排序记录；score 相同时按 name 降序。返回新列表。",
       public=[[[{"name": "A", "score": 80}, {"name": "B", "score": 90}]]],
       hidden=[[[]], [[{"name": "甲", "score": 70}]], [[{"name": "A", "score": 80}, {"name": "C", "score": 80}, {"name": "B", "score": 80}]], [[{"name": "x", "score": 0}, {"name": "y", "score": -1}]]],
       topic="数据处理", tags=("排序", "记录", "多字段"))
    _t(key="count_missing", title="统计缺失值比例", fn="count_missing",
       solution='''def count_missing(records, fields):
    if not records:
        return 0.0
    total = 0
    missing = 0
    for row in records:
        for field in fields:
            total += 1
            if row.get(field) in (None, ""):
                missing += 1
    if total == 0:
        return 0.0
    return round(missing / total, 4)
''',
       description="records 为字典记录列表，统计指定字段中缺失（None 或空字符串）的比例，保留 4 位小数。",
       public=[[[{"a": 1, "b": ""}, {"a": None, "b": 2}], ["a", "b"]]],
       hidden=[[[], ["a"]], [[{"a": 1}], ["a"]], [[{"x": None, "y": None}], ["x", "y"]], [[{"a": 0, "b": " "}], ["a", "b"]]],
       topic="数据清洗", tags=("缺失值", "记录", "统计"))
    _t(key="scale_column", title="列标准化 Z-Score", fn="scale_column",
       solution='''def scale_column(values):
    if not values:
        return []
    m = sum(values) / len(values)
    var = sum((x - m) ** 2 for x in values) / len(values)
    if var == 0:
        return [0.0 for _ in values]
    std = var ** 0.5
    return [round((x - m) / std, 4) for x in values]
''',
       description="对数值列做 Z-Score 标准化（使用总体标准差），保留 4 位小数；方差为 0 时返回全 0。",
       public=[[[1, 2, 3]], [[4, 4]]],
       hidden=[[[]], [[5]], [[-1, 1]], [[10, 20, 30]], [[2, 4, 6, 8]]],
       topic="数据预处理", tags=("标准化", "统计", "特征工程"))
    _t(key="hamming_distance", title="等长字符串汉明距离", fn="hamming_distance",
       solution='''def hamming_distance(a, b):
    if len(a) != len(b):
        return None
    return sum(1 for x, y in zip(a, b) if x != y)
''',
       description="返回两个等长字符串在相同位置上不同字符的个数；长度不一致返回 None。",
       public=[["karolin", "kathrin"], ["abc", "abc"]],
       hidden=[["", ""], ["a", "b"], ["1011101", "1001001"], ["abc", "abcd"]],
       topic="数据处理", tags=("字符串", "距离", "边界条件"))


# ═══════════════════════════════════════════════════════════════════
# 题库构建与变体求值
# ═══════════════════════════════════════════════════════════════════

for _factory in (
    _f_count_above, _f_sums, _f_numbers, _f_conditionals, _f_strings,
    _f_lists, _f_dicts, _f_algorithms, _f_stats, _f_ml_metrics,
    _f_data_processing,
):
    _factory()

from . import tasks_extra as _tasks_extra  # noqa: E402

_tasks_extra.register(_t)


def _infer_difficulty(raw: dict) -> str:
    if raw.get("difficulty") in ("medium", "hard"):
        return raw["difficulty"]
    haystack = (raw["topic"] + " " + " ".join(raw["tags"]) + " " + raw["key"]).lower()
    hard_markers = ("动态规划", "算法", "贪心算法", "栈与队列", "双指针", "单调栈", "快速排序",
                    "归并排序", "knapsack", "lis_", "trapping", "three_sum", "merge_intervals",
                    "group_anagrams", "next_greater", "daily_temperatures", "coin_change",
                    "subarray_sum_count", "matrix_multiply", "missing_number", "majority_element",
                    "longest_consecutive", "word_break", "jump_game", "rain")
    medium_markers = ("列表", "字符串", "字典", "集合", "哈希", "统计计算", "模型评估", "机器学习基础",
                      "向量计算", "数据预处理", "数据清洗", "数据处理", "成绩统计", "查找算法",
                      "排序算法", "递归", "矩阵", "矩阵", "区间", "knn", "线性回归")
    if any(marker in haystack for marker in hard_markers):
        return "hard"
    if any(marker in haystack for marker in medium_markers):
        return "medium"
    return "easy"


def _jsonable(value):
    if isinstance(value, tuple):
        return [_jsonable(v) for v in value]
    if isinstance(value, list):
        return [_jsonable(v) for v in value]
    if isinstance(value, dict):
        return {str(k): _jsonable(v) for k, v in value.items()}
    if isinstance(value, (str, int, bool)) or value is None:
        return value
    if isinstance(value, float):
        if value != value or value in (float("inf"), float("-inf")):
            raise ValueError("题库期望值不能是 NaN/Inf")
        return round(value, 6)
    raise TypeError(f"不支持的期望值类型: {type(value).__name__}")


def _equal(actual, expected) -> bool:
    if isinstance(actual, bool) != isinstance(expected, bool):
        return False
    if isinstance(expected, float) or isinstance(actual, float):
        if isinstance(actual, (int, float)) and not isinstance(actual, bool) and isinstance(expected, (int, float)) and not isinstance(expected, bool):
            return abs(float(actual) - float(expected)) <= 1e-4
        return False
    if isinstance(expected, list) and isinstance(actual, (list, tuple)):
        return len(actual) == len(expected) and all(_equal(a, b) for a, b in zip(actual, expected))
    if isinstance(expected, dict) and isinstance(actual, dict):
        return set(actual.keys()) == set(expected.keys()) and all(_equal(actual[k], expected[k]) for k in expected)
    return actual == expected


def _exec_trusted(code: str, function_name: str):
    """仅执行生成器自带的静态参考/错误变体，绝不接收外部或学生输入。"""
    namespace = {"__builtins__": __builtins__}
    try:
        exec(compile(code, f"<realistic-task:{function_name}>", "exec"), namespace)
    except SyntaxError as exc:
        return None, "SyntaxError", str(exc)
    except Exception as exc:  # pragma: no cover
        return None, type(exc).__name__, str(exc)
    fn = namespace.get(function_name)
    if not callable(fn):
        return None, "NameError", f"未定义函数 {function_name}"
    return fn, None, None


def _evaluate_variant(code: str, function_name: str, cases: list[dict]) -> dict:
    fn, err_type, err_msg = _exec_trusted(code, function_name)
    total = len(cases)
    if fn is None:
        return {
            "code": code, "kind": "compile_error", "error_type": err_type or "SyntaxError",
            "error_message": (err_msg or "")[:300], "passed": 0, "total": total,
            "outcomes": [{"outcome": "error", "error": err_type or "SyntaxError"} for _ in cases],
        }
    outcomes = []
    passed = 0
    error_types: list[str] = []
    for case in cases:
        try:
            value = fn(*case["args"])
        except Exception as exc:  # 运行时异常：保留真实类型
            outcomes.append({"outcome": "error", "error": type(exc).__name__})
            error_types.append(type(exc).__name__)
            continue
        if _equal(value, case["expected"]):
            outcomes.append({"outcome": "passed"})
            passed += 1
        else:
            outcomes.append({"outcome": "wrong", "error": "wrong_answer"})
    if passed == total:
        kind, error_type = "accepted", None
    elif passed == 0 and error_types:
        kind, error_type = "runtime_error", error_types[0]
    else:
        kind, error_type = "wrong_answer", (error_types[0] if error_types else "部分用例未通过")
    return {
        "code": code, "kind": kind, "error_type": error_type,
        "error_message": None, "passed": passed, "total": total, "outcomes": outcomes,
    }


def _edge_guard_variant(raw: dict) -> str | None:
    lines = raw["solution"].splitlines()
    if not lines:
        return None
    first_line = lines[0]
    body = lines[1:]
    params = [p.split("=")[0].strip() for p in raw["param_text"].split(",") if p.strip()]
    if not params or not params[0].isidentifier():
        return None
    first = params[0]
    guard = [f"    if not {first}:", "        return None"]
    return "\n".join([first_line] + guard + body) + "\n"


def _build_tasks() -> list[dict]:
    built: list[dict] = []
    seen_keys: set[str] = set()
    for raw in RAW_TASKS:
        key = raw["key"]
        if key in seen_keys:
            raise ValueError(f"重复题目 key: {key}")
        seen_keys.add(key)
        if not raw["hidden_args"]:
            raise ValueError(f"题目缺少隐藏用例: {key}")
        fn, err, msg = _exec_trusted(raw["solution"], raw["function_name"])
        if fn is None:
            raise ValueError(f"参考实现无法执行 {key}: {err} {msg}")
        public_cases = []
        for i, args in enumerate(raw["public_args"]):
            if not isinstance(args, list):
                raise ValueError(f"public_args 必须是参数列表: {key}")
            try:
                expected = _jsonable(fn(*args))
            except Exception as exc:
                raise ValueError(f"题目 {key} public#{i} 参数 {args!r} 无法求值: {type(exc).__name__}: {exc}") from exc
            public_cases.append({"id": f"p{i + 1}", "args": _jsonable(args), "expected": expected})
        hidden_cases = []
        for i, args in enumerate(raw["hidden_args"]):
            if not isinstance(args, list):
                raise ValueError(f"hidden_args 必须是参数列表: {key} #{i}")
            try:
                expected = _jsonable(fn(*args))
            except Exception as exc:
                raise ValueError(f"题目 {key} hidden#{i} 参数 {args!r} 无法求值: {type(exc).__name__}: {exc}") from exc
            hidden_cases.append({"id": f"h{i + 1}", "args": _jsonable(args), "expected": expected})
        # 基础任务必须由参考实现全部通过
        correct_profile = _evaluate_variant(raw["solution"], raw["function_name"], hidden_cases)
        if correct_profile["kind"] != "accepted":
            raise ValueError(f"参考实现未通过全部隐藏用例 {key}: {correct_profile}")
        # 构建错误变体（去重，最多 7 个）
        candidates: list[str] = []
        for bug in raw["bugs"]:
            candidates.append(bug.strip() + "\n")
        edge = _edge_guard_variant(raw)
        if edge:
            candidates.append(edge)
        first_expected = repr(public_cases[0]["expected"])
        candidates.append(f"def {raw['function_name']}(*args, **kwargs):\n    return {first_expected}  # 仅处理公开样例\n")
        candidates.append(f"def {raw['function_name']}(*args, **kwargs):\n    return (\n")
        explicit_runtime = (
            "def " + raw["function_name"] + "(*args, **kwargs):\n"
            "    data = args[0]\n"
            "    return data[0]  # 未处理非法输入\n"
        )
        if hidden_cases and isinstance(hidden_cases[0]["args"][0] if hidden_cases[0]["args"] else None, (list, str, dict)):
            candidates.append(explicit_runtime)
        variants = [correct_profile]
        seen_codes = {raw["solution"].strip()}
        for code in candidates:
            normalized = code.strip()
            if normalized in seen_codes:
                continue
            seen_codes.add(normalized)
            variants.append(_evaluate_variant(code, raw["function_name"], hidden_cases))
            if len(variants) >= 7:
                break
        task = {
            "key": key,
            "title": raw["title"],
            "function_name": raw["function_name"],
            "signature": raw["signature"],
            "param_text": raw["param_text"],
            "starter_code": raw["starter"],
            "solution": raw["solution"],
            "description": raw["description"],
            "params": raw["params"],
            "returns": raw["returns"],
            "topic": raw["topic"],
            "difficulty": _infer_difficulty(raw),
            "tags": list(raw["tags"]),
            "notes": raw["notes"],
            "public_cases": public_cases,
            "hidden_cases": hidden_cases,
            "variants": variants,
        }
        task["prompt"] = render_prompt(task)
        built.append(task)
    # 统一难度分布：约 hard 15% / medium 40% / easy 45%（按题目复杂度确定性排序）
    n = len(built)
    hard_target = max(1, round(n * 0.15))
    medium_target = round(n * 0.40)
    hard_markers = ("动态规划", "算法", "贪心算法", "栈与队列", "双指针", "单调栈", "快速排序",
                    "归并排序", "knapsack", "lis_", "trapping", "three_sum", "merge_intervals",
                    "group_anagrams", "next_greater", "daily_temperatures", "coin_change",
                    "subarray_sum_count", "matrix_multiply", "longest_consecutive", "jump_game")
    def complexity(t):
        text = t["solution"] + " " + " ".join(t["tags"]) + " " + t["key"]
        score = len(t["solution"].splitlines()) * 0.4
        for marker in ("for ", "while ", "sorted(", "set(", "dict", ".get(", "边界", "递归", "return [", "lambda"):
            if marker in text:
                score += 1.0
        for marker in hard_markers:
            if marker in text:
                score += 8.0
        return score
    ordered = sorted(built, key=lambda t: (-complexity(t), t["key"]))
    hard_keys = {t["key"] for t in ordered[:hard_target]}
    rest = [t for t in ordered if t["key"] not in hard_keys]
    medium_keys = {t["key"] for t in rest[:medium_target]}
    for t in built:
        if t["key"] in hard_keys:
            t["difficulty"] = "hard"
        elif t["key"] in medium_keys:
            t["difficulty"] = "medium"
        else:
            t["difficulty"] = "easy"
    return built


def render_prompt(task: dict) -> str:
    lines = [f"## 题目描述", task["description"], ""]
    lines += ["## 函数签名", "```python", task["signature"], "```", ""]
    if task.get("params"):
        lines += ["## 参数说明", task["params"], ""]
    lines += ["## 返回值", task["returns"], ""]
    lines += ["## 示例", ""]
    for case in task["public_cases"]:
        call = f"{task['function_name']}({', '.join(repr(a) for a in case['args'])})"
        lines += ["```python", f"{call}  # -> {case['expected']!r}", "```"]
    lines += ["", "## 说明", task["notes"] or "请保证函数对边界输入（空列表、单元素、重复值、负数等）同样正确。"]
    lines += ["", f"知识点：{task['topic']}；难度：{task['difficulty']}。"]
    return "\n".join(lines)


TASKS: list[dict] = _build_tasks()
TASKS_BY_KEY: dict[str, dict] = {task["key"]: task for task in TASKS}


def tasks_for_course(keywords: tuple[str, ...], *, difficulty: str | None = None,
                     exclude: set[str] | None = None, limit: int = 12) -> list[dict]:
    """按课程知识点关键字挑选任务（确定性顺序）。"""
    exclude = exclude or set()
    words = [w.lower() for w in keywords]
    scored = []
    for idx, task in enumerate(TASKS):
        if task["key"] in exclude:
            continue
        haystack = (task["title"] + " " + task["topic"] + " " + " ".join(task["tags"]) + " " + task["description"]).lower()
        score = sum(1 for w in words if w in haystack)
        if difficulty and task["difficulty"] == difficulty:
            score += 2
        if score > 0:
            scored.append((-score, idx, task))
    scored.sort(key=lambda x: (x[0], x[1]))
    return [item[2] for item in scored[:limit]]


__all__ = ["RAW_TASKS", "_t", "TASKS", "TASKS_BY_KEY", "tasks_for_course", "render_prompt"]
