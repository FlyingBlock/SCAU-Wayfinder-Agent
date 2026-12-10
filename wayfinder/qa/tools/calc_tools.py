"""确定性学业计算与已核验赛事名录工具（直接调用 wayfinder/calc/ 引擎，零幻觉）。"""
from __future__ import annotations

from typing import Any

from .base import ToolContext, ToolOutput, ToolSpec


def _handle_search_competition_registry(ctx: ToolContext, args: dict[str, Any]) -> ToolOutput:
    calc = ctx.calculator
    if calc is None:
        return ToolOutput(text="计算器服务未就绪。", summary="计算器不可用", ok=False)

    query = str(args.get("query") or "").strip()
    kind = str(args.get("kind") or "").strip()
    category = str(args.get("category") or "").strip()
    level = str(args.get("level") or "").strip()
    limit = max(1, min(int(args.get("limit") or 10), 25))

    page = calc.activities_page(
        kind=kind, category=category, level=level, scored=False, q=query
    )
    items = page.get("items") or []
    if not items:
        return ToolOutput(
            text=f"在已核验赛事与加分名录中未找到匹配「{query or category or level}」的项目（名录共 {page.get('total', 0)} 项）。",
            summary="名录无匹配项",
        )

    lines = [
        f"华南农业大学已核验赛事/加分名录检索结果（共命中 {page.get('filtered', len(items))} 项，展示前 {min(limit, len(items))} 项）：\n"
    ]
    for i, it in enumerate(items[:limit], 1):
        extra = it.get("extra") or {}
        tier = extra.get("tier_label") or extra.get("tier") or ""
        best = it.get("best") or {}
        achieves = best.get("achieves") or []
        score_bits: list[str] = []
        for a in achieves[:3]:
            parts = []
            if a.get("zongce"):
                parts.append(f"综测+{a['zongce']}")
            if a.get("tuimian"):
                parts.append(f"推免+{a['tuimian']}")
            for k, v in (a.get("other") or {}).items():
                parts.append(f"{k}+{v}")
            if parts:
                score_bits.append(f"{a.get('achieve','')}({'/'.join(parts)})")
        score_str = "；".join(score_bits) if score_bits else "详见校/院细则"
        lines.append(
            f"{i}. [{it.get('id')}] {it.get('name')}"
            + (f"（{tier}）" if tier else "")
            + f" · {it.get('level') or ''} · {it.get('category') or ''}\n"
            f"   加分参考（最高几档）：{score_str}\n"
            + (f"   说明：{it.get('note')}\n" if it.get("note") else "")
            + (f"   出处：{extra.get('appendix_title') or it.get('source') or ''}" if (extra.get("appendix_title") or it.get("source")) else "")
        )
    return ToolOutput(
        text="\n".join(lines),
        summary=f"名录命中 {page.get('filtered', len(items))} 项赛事/加分",
        data={"filtered": page.get("filtered", 0), "shown": min(limit, len(items))},
    )


def _handle_evaluate_academic_plan(ctx: ToolContext, args: dict[str, Any]) -> ToolOutput:
    calc = ctx.calculator
    if calc is None:
        return ToolOutput(text="计算器服务未就绪。", summary="计算器不可用", ok=False)

    # 以用户前端传来的计算器快照作为默认底稿，再覆盖本次假设参数
    snap = ctx.calc_context or {}
    profile = {
        "major_id": args.get("major_id") or snap.get("major_id") or (calc.majors[0].id if calc.majors else ""),
        "grade": args.get("grade") or snap.get("grade") or "",
        "cohort_size": int(args.get("cohort_size") if args.get("cohort_size") is not None else (snap.get("cohort_size") or 0)),
        "rank": int(args.get("rank") if args.get("rank") is not None else (snap.get("rank") or 0)),
        "scores": dict(snap.get("scores") or {}),
        "retakes": list(snap.get("retakes") or []),
        "metrics": dict(snap.get("metrics") or {}),
    }
    if isinstance(args.get("scores"), dict):
        profile["scores"].update(args["scores"])
    if isinstance(args.get("metrics"), dict):
        profile["metrics"].update(args["metrics"])

    basket = list(snap.get("basket") or [])
    if isinstance(args.get("extra_activities"), list):
        basket.extend(args["extra_activities"])
    if isinstance(args.get("basket"), list):
        basket = list(args["basket"])

    res = calc.evaluate_dict({"profile": profile, "basket": basket}).as_dict()
    gpa = res.get("gpa") or {}
    comp = res.get("comprehensive") or {}
    bk = res.get("basket") or {}
    goals = res.get("goals") or []
    major = res.get("major") or {}

    lines = [
        f"【学业计算引擎结果】（专业：{major.get('name') or profile['major_id']}，完全由本地确定性规则计算）",
        f"- 平均学分绩点（GPA）：{float(gpa.get('gpa') or 0):.3f}｜排名绩点：{float(gpa.get('ranking_gpa') or 0):.3f}"
        f"（已评学分 {gpa.get('credits_graded', 0)}，已获学分 {gpa.get('credits_earned', 0)}，剩余 {gpa.get('credits_remaining', 0)}，挂科 {gpa.get('failed_count', 0)} 门）",
        f"- 综测测算：{float(comp.get('total') or 0):.2f}（{comp.get('formula_text') or '按学院综测权重合成'}；直接加分 {float(comp.get('direct_bonus') or 0):.2f}）",
        f"- 活动篮通道加分：{bk.get('channel_totals') or {}}（共 {len(basket)} 项活动）",
        "",
        "【目标门槛对照】",
    ]
    for g in goals:
        name = g.get("name") or g.get("goal_id") or ""
        summary = g.get("summary") or ("硬门槛已满足" if g.get("hard_passed") else "未满足/待补")
        failed = []
        for c in g.get("checks") or []:
            if c.get("passed") is False:
                lbl = c.get("label") or c.get("metric")
                gap = c.get("gap")
                failed.append(f"{lbl}（要求 {c.get('op','')}{c.get('required')}，当前 {c.get('actual')}）" if gap is not None else str(lbl))
            elif c.get("passed") is None:
                failed.append(f"{c.get('label') or c.get('metric')}（待补数据）")
        note = f"｜未达标/待补：{'；'.join(failed[:4])}" if failed else ""
        lines.append(f"  · {name}：{summary}{note}")

    if res.get("warnings"):
        lines.append("\n注意事项：" + "；".join(str(w) for w in res["warnings"][:4]))

    return ToolOutput(
        text="\n".join(lines),
        summary=f"学业计算：GPA {float(gpa.get('gpa') or 0):.2f} / 综测 {float(comp.get('total') or 0):.1f}",
        data={"gpa": gpa.get("gpa", 0), "comprehensive": comp.get("total", 0)},
    )


def _handle_calc_target_gpa(ctx: ToolContext, args: dict[str, Any]) -> ToolOutput:
    calc = ctx.calculator
    if calc is None:
        return ToolOutput(text="计算器服务未就绪。", summary="计算器不可用", ok=False)

    snap = ctx.calc_context or {}
    try:
        target_gpa = float(args.get("target_gpa") or 0)
    except (TypeError, ValueError):
        target_gpa = 0.0
    if target_gpa <= 0 or target_gpa > 5.0:
        return ToolOutput(text="请提供合理的目标 GPA（例如 3.2、3.5、3.8）。", summary="目标 GPA 无效", ok=False)

    major_id = str(args.get("major_id") or snap.get("major_id") or (calc.majors[0].id if calc.majors else ""))
    scores = dict(snap.get("scores") or {})
    if isinstance(args.get("scores"), dict):
        scores.update(args["scores"])

    res = calc.target_for_course(major_id, scores, target_gpa)
    if res.get("error"):
        return ToolOutput(text=f"目标 GPA 反推失败：{res['error']}", summary="反推失败", ok=False)
    lines = [
        f"【目标 GPA 反推】（专业：{major_id}，目标 GPA：{target_gpa:.2f}）",
        f"- 可行性：{'可达标' if res.get('achievable', True) else '按剩余学分难以达到'}",
        f"- 当前 GPA：{res.get('current_gpa', 0)}｜理论最高 GPA：{res.get('max_possible_gpa', '')}",
        f"- 剩余计绩点学分：{res.get('remaining_credits', 0)}",
        f"- 剩余课程需均绩点：{res.get('required_remaining_gpa', '')}｜折合约卷面分：{res.get('required_remaining_score', '')}",
    ]
    if res.get("message"):
        lines.append(f"- 说明：{res['message']}")
    return ToolOutput(
        text="\n".join(lines),
        summary=f"目标 GPA {target_gpa:.2f} 反推完成",
        data=res if isinstance(res, dict) else {},
    )


def build_calc_tools() -> list[ToolSpec]:
    return [
        ToolSpec(
            name="search_competition_registry",
            label="查已核验赛事名录",
            description=(
                "查询华南农业大学《学生竞赛奖励办法》已核验的 110+ 项具体赛事名录与通用加分项，"
                "获取精确类别（A/B/C/D 类）、综测与推免加分档位。禁止凭记忆编造加分值。"
            ),
            parameters={
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "赛事名称或关键词，如：挑战杯、互联网+、生命科学竞赛、蓝桥杯、外研社"},
                    "kind": {"type": "string", "description": "可选：competition（具体赛事名录）或 general（通用加分项）"},
                    "category": {"type": "string", "description": "可选赛事类别"},
                    "level": {"type": "string", "description": "可选级别：国家级 / 省级 / 校级"},
                    "limit": {"type": "integer", "description": "返回条数（默认 10）"},
                },
            },
            handler=_handle_search_competition_registry,
        ),
        ToolSpec(
            name="evaluate_academic_plan",
            label="计算绩点与保研门槛",
            description=(
                "调用本地确定性学业计算引擎，根据用户成绩、排名和活动篮（或假设新增的竞赛获奖）"
                "计算平均学分绩点（GPA）、综测总分及保研/考研/奖学金门槛对照结果。"
            ),
            parameters={
                "type": "object",
                "properties": {
                    "major_id": {"type": "string", "description": "专业 ID（留空则自动使用用户当前选定专业）"},
                    "cohort_size": {"type": "integer", "description": "专业总人数（可选）"},
                    "rank": {"type": "integer", "description": "当前专业排名（可选）"},
                    "scores": {"type": "object", "description": "可选覆盖课程成绩字典，如 {\"C3001\": 88}"},
                    "extra_activities": {
                        "type": "array",
                        "description": "可选假设新增的活动/竞赛项列表，每项形如 {\"activity_id\": \"...\", \"achieve\": \"国家级一等奖\", \"quantity\": 1}",
                        "items": {"type": "object"},
                    },
                },
            },
            handler=_handle_evaluate_academic_plan,
        ),
        ToolSpec(
            name="calc_target_gpa",
            label="反推目标绩点分数",
            description="反推达到目标 GPA 时，剩余未修课程平均需要达到多少绩点与卷面分。",
            parameters={
                "type": "object",
                "properties": {
                    "target_gpa": {"type": "number", "description": "目标平均学分绩点，如 3.2、3.5、3.8"},
                    "major_id": {"type": "string", "description": "可选专业 ID"},
                    "scores": {"type": "object", "description": "可选已修课程成绩字典"},
                },
                "required": ["target_gpa"],
            },
            handler=_handle_calc_target_gpa,
        ),
    ]
