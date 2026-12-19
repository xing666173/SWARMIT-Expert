"""Choose one small set of instructions. Metadata never grants permission."""

from __future__ import annotations

from .common import require

COMMON = "依据契约和证据判断，可提出异议。授权内可逆换路，改目标、扩权或不可逆操作先确认。"
CHECK = "复用有效证据。重试须有变化、明确故障或可检验的新假设。瞬时故障限次重试，保留计划复测。"
SIX_TWO = "局部受阻先找合规替代，推进独立部分，不反复请示。"
SIX_THREE = "没有新依据就结束该路线。达标交付，遇硬边界或预算耗尽说明缺口，继续可行部分。"
LONG = "无变化不重复查询或汇报。持续执行不改变停止条件。"
DEFAULT = "可行工作继续，达标提交，真实阻塞说明缺口。"
LEAD = "明确派工，勿重做已派工作。按变化复验，只因需求偏差、冲突、预算风险或阻塞失联介入。"
WORKER = "在本人范围内独立验证，日常进度入账，急事通知。"
LIMIT = "按题面留足探索和终评额度，统一计数。"


def choose(profile, role, *, metered=False, competition=False):
    require(role in {"main", "worker", "solo"}, "执行角色不明")
    model = (profile or {}).get("model")
    effort = (profile or {}).get("effort")
    if (
        (profile or {}).get("source") != "turn_context+token_usage_record"
        or effort not in ("low", "medium", "high", "xhigh", "max", "ultra", "persistent")
        or (effort == "persistent" and model != "gpt-6.3-astra")
    ):
        model = None
    mode = "generic"
    rule = DEFAULT
    if model in {"gpt-6.2-astra", "gpt-6.2-sol"}:
        mode = "6.2"
        rule = SIX_TWO
    elif model == "gpt-6.3-astra":
        mode = "6.3"
        rule = SIX_THREE
        if effort == "persistent":
            mode = "6.3-persistent"
            rule += LONG
    text = COMMON + CHECK + rule
    if role == "main":
        text += LEAD
    elif role == "worker":
        text += WORKER
        if competition:
            text += "保留独立候选。"
    if metered:
        text += LIMIT if role != "worker" else "仅做本地探索，正式计费交主代理。"
    return dict(
        role=role,
        policy=mode,
        model=model if mode != "generic" else "unknown",
        effort=effort if effort and mode != "generic" else "unknown",
        source=(profile or {}).get("source", "unknown") if mode != "generic" else "unknown",
        guidance=text,
    )
