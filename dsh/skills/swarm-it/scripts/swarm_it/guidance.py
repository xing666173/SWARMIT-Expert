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
DSH_FLASH = "按检查点小步推进，先核实工具参数与返回值。局部受阻可换路，避免重复请示。"
DSH_PRO = "先验证代价最低的关键假设。无新依据就换路，达标或预算到限即停止该路线。"
DSH_MAX = "按需回读变化，保留独立复核，避免重复推演。"

# Match observed IDs only. A rolling API alias cannot identify a dated snapshot.
FLASH_IDS = (
    "deepseek-flash",
    "deepseek-v4-flash",
    "deepseek-v4-flash-vision-exp",
    "deepseek-v4.1-flash-1214",
)
PRO_IDS = ("deepseek-v4-pro", "deepseek-v4-pro-0813")


def choose(profile, role, *, metered=False, competition=False):
    require(role in {"main", "worker", "solo"}, "执行角色不明")
    profile = profile if isinstance(profile, dict) else {}
    source = profile.get("source")
    model = profile.get("model")
    effort = profile.get("effort")
    mode = "generic"
    rule = DEFAULT
    if source == "dsh" and isinstance(model, str):
        model_id = model.lower().removeprefix("deepseek-official/")
        if model_id in FLASH_IDS:
            mode, rule = "dsh-flash", DSH_FLASH
        elif model_id in PRO_IDS:
            mode, rule = "dsh-v4-pro", DSH_PRO
        if effort not in ("none", "low", "high", "max"):
            effort = None
        if mode != "generic" and effort == "max":
            rule += DSH_MAX
    elif source == "turn_context+token_usage_record" and effort in (
        "low",
        "medium",
        "high",
        "xhigh",
        "max",
        "ultra",
        "persistent",
    ):
        if model in ("gpt-6.2-astra", "gpt-6.2-sol") and effort != "persistent":
            mode, rule = "6.2", SIX_TWO
        elif model == "gpt-6.3-astra":
            mode, rule = "6.3", SIX_THREE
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
        source=source if mode != "generic" else "unknown",
        guidance=text,
    )
