# -*- coding: utf-8 -*-
"""学生画像、行为原型与重点人物定义。"""
from __future__ import annotations

# 行为原型：比例取自高校学生自然分布；具体学生在此基准上加入确定性个体差异
ARCHETYPES = {
    "elite": {
        "share": 0.08, "label": "稳定优秀型", "ability": 0.93, "start_ability": 0.90,
        "growth": 0.18, "discipline": 0.93, "procrastination": 0.08, "initiative": 0.92,
        "persistence": 0.85, "practice": 0.72, "theory_bias": 0.0, "exam_stability": 0.93,
        "exam_anxiety": 0.05, "missing_rate": 0.01, "retry": 0.12, "burst": 0.1,
        "early_finish": 0.28, "feedback_reading": 0.92, "appeal_tendency": 0.02,
        "weekday_pref": 0.62, "weekend_pref": 0.38,
    },
    "progress": {
        "share": 0.12, "label": "积极进步型", "ability": 0.66, "start_ability": 0.44,
        "growth": 0.42, "discipline": 0.78, "procrastination": 0.28, "initiative": 0.82,
        "persistence": 0.9, "practice": 0.66, "theory_bias": 0.0, "exam_stability": 0.62,
        "exam_anxiety": 0.25, "missing_rate": 0.04, "retry": 0.55, "burst": 0.25,
        "early_finish": 0.14, "feedback_reading": 0.86, "appeal_tendency": 0.05,
        "weekday_pref": 0.6, "weekend_pref": 0.4,
    },
    "upper_mid": {
        "share": 0.25, "label": "中上水平型", "ability": 0.79, "start_ability": 0.76,
        "growth": 0.12, "discipline": 0.82, "procrastination": 0.24, "initiative": 0.72,
        "persistence": 0.68, "practice": 0.55, "theory_bias": 0.0, "exam_stability": 0.8,
        "exam_anxiety": 0.15, "missing_rate": 0.03, "retry": 0.35, "burst": 0.25,
        "early_finish": 0.18, "feedback_reading": 0.76, "appeal_tendency": 0.04,
        "weekday_pref": 0.61, "weekend_pref": 0.39,
    },
    "steady": {
        "share": 0.24, "label": "普通稳定型", "ability": 0.68, "start_ability": 0.66,
        "growth": 0.06, "discipline": 0.68, "procrastination": 0.36, "initiative": 0.55,
        "persistence": 0.55, "practice": 0.4, "theory_bias": 0.0, "exam_stability": 0.68,
        "exam_anxiety": 0.28, "missing_rate": 0.07, "retry": 0.4, "burst": 0.38,
        "early_finish": 0.12, "feedback_reading": 0.62, "appeal_tendency": 0.05,
        "weekday_pref": 0.58, "weekend_pref": 0.42,
    },
    "biased": {
        "share": 0.10, "label": "偏科型", "ability": 0.72, "start_ability": 0.68,
        "growth": 0.08, "discipline": 0.68, "procrastination": 0.3, "initiative": 0.62,
        "persistence": 0.58, "practice": 0.46, "theory_bias": 0.0, "exam_stability": 0.58,
        "exam_anxiety": 0.32, "missing_rate": 0.07, "retry": 0.42, "burst": 0.3,
        "early_finish": 0.14, "feedback_reading": 0.66, "appeal_tendency": 0.06,
        "weekday_pref": 0.6, "weekend_pref": 0.4,
    },
    "procrastinator": {
        "share": 0.08, "label": "拖延突击型", "ability": 0.70, "start_ability": 0.68,
        "growth": 0.08, "discipline": 0.34, "procrastination": 0.86, "initiative": 0.42,
        "persistence": 0.42, "practice": 0.34, "theory_bias": 0.0, "exam_stability": 0.45,
        "exam_anxiety": 0.5, "missing_rate": 0.14, "retry": 0.35, "burst": 0.92,
        "early_finish": 0.02, "feedback_reading": 0.45, "appeal_tendency": 0.04,
        "weekday_pref": 0.48, "weekend_pref": 0.52,
    },
    "weak_diligent": {
        "share": 0.06, "label": "基础薄弱但认真型", "ability": 0.46, "start_ability": 0.38,
        "growth": 0.24, "discipline": 0.85, "procrastination": 0.16, "initiative": 0.78,
        "persistence": 0.86, "practice": 0.38, "theory_bias": 0.0, "exam_stability": 0.44,
        "exam_anxiety": 0.48, "missing_rate": 0.08, "retry": 0.72, "burst": 0.18,
        "early_finish": 0.10, "feedback_reading": 0.88, "appeal_tendency": 0.06,
        "weekday_pref": 0.62, "weekend_pref": 0.38,
    },
    "low_engagement": {
        "share": 0.04, "label": "低参与度型", "ability": 0.52, "start_ability": 0.54,
        "growth": 0.0, "discipline": 0.24, "procrastination": 0.62, "initiative": 0.14,
        "persistence": 0.24, "practice": 0.08, "theory_bias": 0.0, "exam_stability": 0.36,
        "exam_anxiety": 0.4, "missing_rate": 0.36, "retry": 0.16, "burst": 0.45,
        "early_finish": 0.04, "feedback_reading": 0.2, "appeal_tendency": 0.02,
        "weekday_pref": 0.5, "weekend_pref": 0.5,
    },
    "new_or_transfer": {
        "share": 0.02, "label": "新加入或转入型", "ability": 0.66, "start_ability": 0.62,
        "growth": 0.1, "discipline": 0.68, "procrastination": 0.3, "initiative": 0.62,
        "persistence": 0.58, "practice": 0.3, "theory_bias": 0.0, "exam_stability": 0.6,
        "exam_anxiety": 0.3, "missing_rate": 0.05, "retry": 0.4, "burst": 0.3,
        "early_finish": 0.12, "feedback_reading": 0.7, "appeal_tendency": 0.04,
        "weekday_pref": 0.6, "weekend_pref": 0.4,
    },
    "rare": {
        "share": 0.01, "label": "极少活动或特殊情况型", "ability": 0.6, "start_ability": 0.6,
        "growth": 0.0, "discipline": 0.2, "procrastination": 0.5, "initiative": 0.1,
        "persistence": 0.2, "practice": 0.04, "theory_bias": 0.0, "exam_stability": 0.3,
        "exam_anxiety": 0.4, "missing_rate": 0.5, "retry": 0.1, "burst": 0.4,
        "early_finish": 0.02, "feedback_reading": 0.1, "appeal_tendency": 0.02,
        "weekday_pref": 0.5, "weekend_pref": 0.5,
    },
}

# 重点人物：username, real_name, archetype, entry_year, major_code, nick/特征
# practice 数字为期望的自主练习“尝试题数 / 通过题数”目标（生成器会按真实轨迹逼近）
KEY_PERSONAS = [
    {
        "username": "demo_elite_star", "real_name": "林书瑶", "archetype": "elite",
        "entry_year": 2025, "major": "AI", "practice_attempted": 230, "practice_solved": 212,
        "opt_in": True, "streak_target": 30, "flags": ("all_badges", "top_rank", "gradebook_versions"),
        "bio": "稳定优秀型：课程完成度高、正式成绩优秀，自主练习全部徽章与长连续打卡。",
    },
    {
        "username": "demo_average_zhou", "real_name": "周子涵", "archetype": "steady",
        "entry_year": 2025, "major": "CS", "practice_attempted": 40, "practice_solved": 32,
        "opt_in": False, "streak_target": 4, "flags": ("medium", "unread_mix"),
        "bio": "普通中等型：课程完成度约 75%，少量缺交与未读通知，成绩 70-82 分。",
    },
    {
        "username": "demo_struggling_wang", "real_name": "王雨桐", "archetype": "weak_diligent",
        "entry_year": 2025, "major": "AI", "practice_attempted": 15, "practice_solved": 9,
        "opt_in": False, "streak_target": 0, "flags": ("struggling", "pending_review", "retries", "makeup_candidate"),
        "bio": "基础薄弱但认真型：多次语法/逻辑错误，4-6 次尝试，存在待复核与不及格。",
    },
    {
        "username": "demo_newcomer_zhao", "real_name": "赵晨曦", "archetype": "new_or_transfer",
        "entry_year": 2026, "major": "DS", "practice_attempted": 3, "practice_solved": 1,
        "opt_in": False, "streak_target": 1, "joined_days_ago": 6, "flags": ("newcomer",),
        "bio": "新加入型：最近一周入班，仅少量作业提交与刚开始的自主练习。",
    },
    {
        "username": "demo_progress_li", "real_name": "李思远", "archetype": "progress",
        "entry_year": 2025, "major": "DS", "practice_attempted": 92, "practice_solved": 78,
        "opt_in": True, "streak_target": 12, "flags": ("progress_curve", "recent_improve", "teacher_praise"),
        "bio": "明显进步型：前四周低分，中期提升，最近四周成绩与练习量显著提高。",
    },
    {
        "username": "demo_procrastinator_sun", "real_name": "孙浩然", "archetype": "procrastinator",
        "entry_year": 2024, "major": "SE", "practice_attempted": 26, "practice_solved": 19,
        "opt_in": False, "streak_target": 2, "flags": ("procrastinator", "missed_some", "recent_burst"),
        "bio": "拖延突击型：平时活动少，提交集中在截止前，成绩波动明显。",
    },
    {
        "username": "demo_grinder_qian", "real_name": "钱梓萱", "archetype": "upper_mid",
        "entry_year": 2025, "major": "CS", "practice_attempted": 285, "practice_solved": 252,
        "opt_in": True, "streak_target": 21, "flags": ("practice_grinder", "all_badges", "hard_problems"),
        "bio": "刷题达人型：自主练习 250+ 通过，喜欢反复优化同一题，正式课程成绩中上。",
    },
    {
        "username": "demo_theory_liang", "real_name": "梁知行", "archetype": "biased",
        "entry_year": 2024, "major": "DS", "practice_attempted": 55, "practice_solved": 41,
        "opt_in": False, "streak_target": 5, "flags": ("theory_strong", "hands_weak"),
        "bio": "理论优秀实践薄弱型：选择题/填空题高分，代码题部分通过，实验得分偏低。",
    },
    {
        "username": "demo_practice_xu", "real_name": "许嘉言", "archetype": "biased",
        "entry_year": 2024, "major": "AI", "practice_attempted": 126, "practice_solved": 109,
        "opt_in": True, "streak_target": 9, "flags": ("hands_strong", "theory_weak", "notebook_good"),
        "bio": "实践优秀理论一般型：Notebook 与实验成绩优秀，理论选择题时常失分。",
    },
    {
        "username": "demo_makeup_gui", "real_name": "归若安", "archetype": "steady",
        "entry_year": 2024, "major": "CS", "practice_attempted": 22, "practice_solved": 15,
        "opt_in": False, "streak_target": 0, "flags": ("makeup", "exam_fail_closed"),
        "bio": "补考型：闭学期正考不及格，已参加补考，补考按 capped 规则影响成绩。",
    },
    {
        "username": "demo_retake_duan", "real_name": "段沐阳", "archetype": "progress",
        "entry_year": 2024, "major": "AI", "practice_attempted": 48, "practice_solved": 38,
        "opt_in": False, "streak_target": 6, "flags": ("retake", "closed_term_fail"),
        "bio": "重修型：上学期旗舰课程不及格，当前学期重新修读同一门课程并逐步提升。",
    },
    {
        "username": "demo_appeal_fang", "real_name": "方芷晴", "archetype": "upper_mid",
        "entry_year": 2025, "major": "AI", "practice_attempted": 70, "practice_solved": 58,
        "opt_in": True, "streak_target": 8, "flags": ("appeal_adjusted", "ai_review"),
        "bio": "成绩异议型：对一份已公开 AI 评分提出异议，教师复核后调整分数。",
    },
    {
        "username": "demo_silent_hou", "real_name": "侯可欣", "archetype": "low_engagement",
        "entry_year": 2024, "major": "DS", "practice_attempted": 18, "practice_solved": 12,
        "opt_in": False, "streak_target": 0, "flags": ("low_activity", "stale_practice", "unread_many", "missed_many"),
        "bio": "长期低活跃型：较早历史活动，近数周无学习行为，未读公告多、有缺交，连续打卡归零。",
    },
    {
        "username": "demo_transfer_ma", "real_name": "马亦凡", "archetype": "steady",
        "entry_year": 2025, "major": "SE", "practice_attempted": 30, "practice_solved": 22,
        "opt_in": False, "streak_target": 3, "flags": ("transfer_class", "removed_course"),
        "bio": "跨班转入型：发生过行政班转班与课程移出，旧记录只读、新班级有新任务。",
    },
    {
        "username": "demo_tiebreak_luo", "real_name": "罗一诺", "archetype": "upper_mid",
        "entry_year": 2025, "major": "AI", "practice_attempted": 176, "practice_solved": 163,
        "opt_in": True, "streak_target": 14, "flags": ("tiebreak", "all_badges"),
        "bio": "排名边界型：与另一名学生总分相同，通过题数/达成时间不同，验证并列排序。",
    },
    {
        "username": "demo_tiebreak_twin", "real_name": "骆一帆", "archetype": "upper_mid",
        "entry_year": 2025, "major": "AI", "practice_attempted": 176, "practice_solved": 163,
        "opt_in": True, "streak_target": 14, "flags": ("tiebreak_twin",),
        "bio": "排名并列对照账号：与罗一诺同总分/同通过题数，达成时间不同，用于验证并列排序。",
    },
    {
        "username": "demo_zero_qi", "real_name": "齐景行", "archetype": "rare",
        "entry_year": 2026, "major": "IOT", "practice_attempted": 0, "practice_solved": 0,
        "opt_in": False, "streak_target": 0, "flags": ("zero_activity", "no_course"),
        "bio": "完全零学习记录的新账号：仅账号与行政班归属，不参与任何课程任务。",
    },
    {
        "username": "demo_one_yu", "real_name": "余向晨", "archetype": "new_or_transfer",
        "entry_year": 2026, "major": "IOT", "practice_attempted": 1, "practice_solved": 1,
        "opt_in": False, "streak_target": 1, "joined_days_ago": 12, "flags": ("one_practice",),
        "bio": "仅有一条自主练习记录的账号，用于验证极少量数据页面。",
    },
    {
        "username": "demo_in_exam_chen", "real_name": "陈安然", "archetype": "steady",
        "entry_year": 2025, "major": "AI", "practice_attempted": 24, "practice_solved": 17,
        "opt_in": False, "streak_target": 2, "flags": ("live_exam",),
        "bio": "正在参加开放随堂测验的账号，答卷状态 started 且有真实考试事件。",
    },
    {
        "username": "demo_allbadges_broken_shen", "real_name": "沈舒雅", "archetype": "upper_mid",
        "entry_year": 2024, "major": "DS", "practice_attempted": 160, "practice_solved": 142,
        "opt_in": True, "streak_target": 0, "flags": ("all_badges", "broken_streak", "stale_practice"),
        "bio": "已获得全部徽章但已断签的学生：历史连续 7 天记录保留，当前连续天数为 0。",
    },
    {
        "username": "demo_private_high_xie", "real_name": "谢承泽", "archetype": "upper_mid",
        "entry_year": 2024, "major": "DS", "practice_attempted": 196, "practice_solved": 181,
        "opt_in": False, "streak_target": 10, "flags": ("private_high", "all_badges"),
        "bio": "高分但未选择公开参与平台排行榜的学生：有练习历史，不出现在匿名平台榜。",
    },
    {
        "username": "demo_lab_partial_han", "real_name": "韩乐言", "archetype": "steady",
        "entry_year": 2025, "major": "AI", "practice_attempted": 20, "practice_solved": 13,
        "opt_in": False, "streak_target": 2, "flags": ("multi_unfinished_lab", "staged_partial"),
        "bio": "多个未完成实验与分关学习卡关的学生，用于验证实验目录与分关进度展示。",
    },
]

KPI_NICK_BY_ARCHETYPE = {
    "elite": ("小星", "星河", "知行", "北辰"),
    "progress": ("朝雾", "小满", "麦穗", "拾光"),
    "upper_mid": ("晚风", "清风", "书页", "南风"),
    "steady": ("阿远", "木子", "云杉", "松果"),
    "biased": ("浮光", "听雨", "白露", "半夏"),
    "procrastinator": ("夜猫子", "赶due人", "Leo", "Echo"),
    "weak_diligent": ("慢慢来", "加油鸭", "Nova", "小鹿"),
    "low_engagement": ("潜水", "Zoe", "空白", "Momo"),
    "new_or_transfer": ("新同学", "Iris", "轻舟", "Kiki"),
    "rare": ("访客", "Mia", "未命名", "Kai"),
}

# 成绩/提交行为映射辅助
COURSE_INTEREST_HINTS = {
    "AI": ("机器学习", "Python", "深度学习", "计算机视觉", "人工智能"),
    "CS": ("Python", "数据结构", "算法", "Web", "高级"),
    "SE": ("软件", "Web", "Python", "数据结构", "算法"),
    "DS": ("数据", "统计", "Pandas", "NumPy", "机器学习", "特征"),
    "IS": ("机器学习", "深度学习", "计算机视觉", "神经网络", "人工智能"),
    "IOT": ("Python", "物联网", "网络", "Web", "基础"),
    "NET": ("Web", "网络", "Python", "基础"),
}
