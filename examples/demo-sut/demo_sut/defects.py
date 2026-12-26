"""demo SUT 的 8 个缺陷注入开关（G0-5）。

每个开关模拟一个真实缺陷，与 PRD-142 的验收标准对应；默认全部关闭。
开关可在启动时用 `--defects` / `DEMO_SUT_DEFECTS` 打开，也可运行时通过 `PUT /__demo/defects` 切换。
"""

from __future__ import annotations

from dataclasses import asdict, dataclass


@dataclass(frozen=True)
class Defect:
    id: str
    label: str
    requirement: str
    effect: str

    def to_json(self) -> dict[str, str]:
        return asdict(self)


CATALOG: tuple[Defect, ...] = (
    Defect(
        id="coupon_stack",
        label="优惠叠加缺陷：同时使用优惠券与会员折扣时忽略优惠券",
        requirement="AC-3",
        effect="默认购物车实付 ¥196.20（应为 ¥169.20）",
    ),
    Defect(
        id="threshold_gt",
        label="优惠券门槛误用严格大于（小计恰为 ¥200.00 被判为不满足）",
        requirement="AC-1",
        effect="小计 ¥200.00 使用 CUT30 时提示「未达到使用门槛」",
    ),
    Defect(
        id="expired_coupon",
        label="过期优惠券仍可使用",
        requirement="AC-2",
        effect="EXPIRED10 过期后仍可抵扣 ¥10.00",
    ),
    Defect(
        id="nonmember_discount",
        label="非会员也可享 9 折会员折扣",
        requirement="AC-2",
        effect="非会员勾选会员折扣后按 9 折计价",
    ),
    Defect(
        id="pay_fail_state",
        label="支付失败仍把订单记为已支付并消耗优惠券",
        requirement="AC-4",
        effect="支付失败后订单状态变「已支付」、券变已使用（余额未扣）",
    ),
    Defect(
        id="double_submit",
        label="重复提交不去重（忽略 Idempotency-Key，按钮不禁用）",
        requirement="§3.4",
        effect="同一幂等键重复提交生成两笔订单",
    ),
    Defect(
        id="amount_format",
        label="金额未保留两位小数",
        requirement="§3.3",
        effect="¥169.20 显示为 ¥169.2、¥218.00 显示为 ¥218",
    ),
    Defect(
        id="invalid_hint",
        label="无效优惠码不显示提示文案",
        requirement="§3.3",
        effect="错码时提示文案为空（无「优惠码无效」）",
    ),
)

DEFECT_IDS: frozenset[str] = frozenset(item.id for item in CATALOG)


def catalog_json() -> list[dict[str, str]]:
    """返回缺陷目录（供 `/__demo/defects` 与 README 使用）。"""
    return [item.to_json() for item in CATALOG]
