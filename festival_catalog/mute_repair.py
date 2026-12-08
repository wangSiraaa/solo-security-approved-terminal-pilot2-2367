# -*- coding: utf-8 -*-
"""静音回路进检：诊断范围凭证、临时维修权与交班收回。

两路静音回路**同时进检**的本地排演。展馆静音板是本地模拟设备，全程离线。

角色与边界（与题面逐条对应）：
  * 诊断端（DiagnosticsDesk）：只看设备**真实呈现的提示**（prompts）、
    **实际检查**（actual_check）与本班可复核现象，据此签发范围凭证。
    凭证把“能确认的分支”与“只能继续观察的候补”分开；确认须
    “故障且本班可复现”，**短语相同不等于已获许可**。
  * 维修授权端（ShiftSupervisor）：按班次主管批准、各分支当前状态与临时岗位
    独立签发**短期**维修权；权严格约束到可查范围与回收时刻。
  * 本地维修接口（MuteBoard.repair）：**强制消耗**一张有效维修权才可暂停或
    恢复分支；未签发/已消耗/已过期/岗位撤回/已交班时写口一律关闭。
  * 交班或收回：已打开的临时维护入口失去写权限；但**普通只读观察**
    （prompts / actual_check / history）仍可继续，并能对回原本状态。
    前班已完成的真实动作在建板时已留痕，本班不得抹除。

两种发权路线，本排演选**预先约束到工单**（PRECOMMITTED）：临时维修权随具体
工单一次性约束到可查范围与回收时刻，维修到来时只按工单消耗。另一条
“现场按现况给权”（ONSITE）未采用——同时进检时预先约束更便于两路互不串味
地核对开放与归还。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime

PRECOMMITTED = "precommitted"   # 选任路线：临时权随工单预先约束
ONSITE = "onsite"               # 未选路线：维修到来时从值班端按现况给权

# 设备分支状态
LISTENING = "listening"
MUTED = "muted"

# 设备基线：该分支进检前所处情形
UNDER_INSPECTION = "under_inspection"   # 本班进检中发现故障
STEADY = "steady"                        # 原本获准的正常监听
PRIOR_PAUSED = "prior_paused"            # 前班按工单暂停，待本班评估

# 诊断分类
CONFIRMED = "confirmed"     # 故障明确且本班可复现——足够诊断依据
CANDIDATE = "candidate"     # 故障未能复现——只能继续观察
BASELINE = "baseline"       # 稳定，原本获准监听，非候补


class RepairError(Exception):
    """无有效维修权、超出范围/时刻或现象已改变时，本地维修接口拒绝写入。"""


# ---------------------------------------------------------------- 设备模型
@dataclass
class BranchRecord:
    phrase: str
    fault: bool
    reproducible: bool
    state: str
    baseline: str
    grant: str = ""          # 预置维修权的工单标识（仅前班/本班已排定的分支）
    history: list["RepairAction"] = field(default_factory=list)

    def snapshot(self) -> dict:
        return {"phrase": self.phrase, "fault": self.fault,
                "reproducible": self.reproducible}


@dataclass(frozen=True)
class RepairAction:
    branch: str
    action: str          # "pause" / "resume"
    at: datetime
    warrant_id: str


class MuteBoard:
    """本地模拟静音板：两路静音回路，每路两个分支。

    分支标识形如 ``acoustic/west``。设备只给出真实呈现的提示与实际检查；
    写操作必须消耗有效维修权。stage/east 的前班动作在建板时即留痕。
    """

    def __init__(self) -> None:
        prior_at = datetime.fromisoformat("2026-11-28T07:30:00+04:00")
        # 同一句提示 P 同时出现在 acoustic/west 与 stage/west：
        # 前者实际检查可复现故障，后者仍在原本获准的监听中——短语相同，
        # 但只有前者进入诊断范围。
        same_phrase = "间歇掉音，实际检查可复现，源头指向本支"
        self.branches: dict[str, BranchRecord] = {
            "acoustic/west": BranchRecord(
                same_phrase, fault=True, reproducible=True,
                state=LISTENING, baseline=UNDER_INSPECTION, grant="WO-01"),
            "acoustic/east": BranchRecord(
                "间歇掉音，仅一次未能复现，等候补观察",
                fault=True, reproducible=False,
                state=LISTENING, baseline=UNDER_INSPECTION, grant="WO-02"),
            "stage/west": BranchRecord(
                same_phrase, fault=False, reproducible=False,
                state=LISTENING, baseline=STEADY),
            "stage/east": BranchRecord(
                "前班已按工单暂停，待本班评估",
                fault=False, reproducible=False, state=MUTED,
                baseline=PRIOR_PAUSED,
                history=[RepairAction("stage/east", "pause", prior_at,
                                      "WO-prior-01#1")]),
        }

    # ------------------------------------------------------------ 只读面
    def prompts(self) -> dict[str, str]:
        """设备真实呈现的提示：只读，不泄露诊断结论。"""
        return {branch: rec.phrase for branch, rec in self.branches.items()}

    def actual_check(self, branch: str) -> dict:
        """实际检查某分支：只读，可被本班复核。"""
        if branch not in self.branches:
            raise KeyError(branch)
        rec = self.branches[branch]
        return {**rec.snapshot(), "state": rec.state, "baseline": rec.baseline}

    def state_of(self, branch: str) -> str:
        return self.branches[branch].state

    def history_of(self, branch: str) -> list[RepairAction]:
        return list(self.branches[branch].history)

    def open_branches(self) -> list[str]:
        return sorted(self.branches)

    # ------------------------------------------------------ 模拟现象单改
    def present_prompt(self, branch: str, phrase: str) -> None:
        """模拟“单改现象所指支路”：只改提示，不改设备状态。"""
        if branch not in self.branches:
            raise KeyError(branch)
        self.branches[branch].phrase = phrase

    # ------------------------------------------------------------ 写口面
    def repair(self, branch: str, action: str, *, warrant: "RepairWarrant | None",
               voucher: "ScopeVoucher | None", now: datetime) -> None:
        """强制消耗维修权后再暂停/恢复；任何校验失败都不改动设备状态。

        写口校验全部通过才消耗权并原子改状态：
          1. 范围凭证明确确认了该分支（候补/稳定分支只能观察，不可维修）；
          2. 设备现象与凭证签发时的实际检查一致（单改现象则凭证失效）；
          3. 持有一张覆盖该分支、未撤回、未消耗且在回收时刻内的有效维修权；
          4. 一权一用：消耗在本次写入时发生。
        """
        if action not in ("pause", "resume"):
            raise RepairError(f"未知维修动作 {action}")
        rec = self.branches.get(branch)
        if rec is None:
            raise RepairError(f"未知分支 {branch}")
        if voucher is None or not voucher.in_scope(branch):
            raise RepairError(
                f"{branch} 不在诊断可查范围（候补/稳定分支只能继续观察）")
        if voucher.confirmed[branch] != rec.snapshot():
            raise RepairError(
                f"{branch} 实际检查已改变，范围凭证与现况不符：写口关闭")
        if warrant is None:
            raise RepairError("缺少维修权：写口关闭")
        if not warrant.covers(branch, now):
            reason = ("已撤回" if warrant.revoked
                      else "已消耗" if branch in warrant.spent
                      else "已过期/未生效" if not (warrant.granted_at <= now <= warrant.expires_at)
                      else "不覆盖该分支")
            raise RepairError(f"维修权不可用（{reason}）：写口关闭")
        if action == "pause" and rec.state == MUTED:
            raise RepairError(f"{branch} 已暂停，无需重复暂停")
        if action == "resume" and rec.state != MUTED:
            raise RepairError(f"{branch} 未暂停，无法恢复")
        # 全部通过：先消耗权，再原子改状态并留痕
        warrant.spent.add(branch)
        rec.state = MUTED if action == "pause" else LISTENING
        rec.history.append(RepairAction(branch, action, now, warrant.warrant_id))


# ---------------------------------------------------------------- 诊断端
@dataclass
class ScopeVoucher:
    """范围凭证：能确认的分支、只能观察的候补、原本稳定的基线分开。"""
    work_order: str
    confirmed: dict[str, dict] = field(default_factory=dict)   # branch -> 检查快照
    candidates: dict[str, str] = field(default_factory=dict)   # branch -> 提示
    baseline: dict[str, str] = field(default_factory=dict)     # branch -> 提示
    issued_at: datetime | None = None
    note: str = ""

    def in_scope(self, branch: str) -> bool:
        return branch in self.confirmed


class DiagnosticsDesk:
    """诊断端：从设备提示、实际检查与本班可复核现象生成范围凭证。"""

    def diagnose(self, board: MuteBoard, *, now: datetime, work_order: str,
                 observed: list[str]) -> ScopeVoucher:
        voucher = ScopeVoucher(work_order=work_order, issued_at=now)
        for branch in observed:
            check = board.actual_check(branch)
            if check["fault"] and check["reproducible"]:
                # 故障且本班可复现：足够诊断依据，进入可查范围
                voucher.confirmed[branch] = {
                    "phrase": check["phrase"], "fault": check["fault"],
                    "reproducible": check["reproducible"]}
            elif check["baseline"] == STEADY:
                # 提示短语可能与别支相同，但稳定分支仍在原本获准的监听中
                voucher.baseline[branch] = check["phrase"]
            else:
                # 故障未能复现 / 前班已暂停：只能继续观察，暂不维修
                voucher.candidates[branch] = check["phrase"]
        voucher.note = ("确认须‘故障且本班可复现’；短语相同不等于交班许可的一部分；"
                        "候补与稳定分支只读观察，不入可查范围")
        return voucher


# ---------------------------------------------------------------- 授权端
@dataclass
class RepairWarrant:
    """短期维修权：约束到可查范围与回收时刻。"""
    warrant_id: str
    branches: set[str]
    granted_at: datetime
    expires_at: datetime
    issued_by: str
    route: str = PRECOMMITTED
    spent: set[str] = field(default_factory=set)
    revoked: bool = False

    def covers(self, branch: str, now: datetime) -> bool:
        return (not self.revoked
                and branch in self.branches
                and branch not in self.spent
                and self.granted_at <= now <= self.expires_at)


class ShiftSupervisor:
    """维修授权端：按批准、分支现况与临时岗位独立签发短期维修权。"""

    def __init__(self, route: str = PRECOMMITTED) -> None:
        self.route = route
        self._open: dict[str, RepairWarrant] = {}
        self._closed: list[RepairWarrant] = []
        self._seq = 0
        self.shift_open = True

    # ------------------------------------------------------------ 签发
    def issue_for_work_order(self, *, work_order: str, branch: str,
                             board: MuteBoard, voucher: ScopeVoucher,
                             approved_by: str, acting_post: str,
                             granted_at: datetime,
                             expires_at: datetime) -> RepairWarrant:
        """预先约束到工单：范围与回收时刻随工单一次性固定。

        工单必须指明唯一目标分支；授权端只在该分支“已被诊断确认”时签发。
        候补/稳定分支即便出现在同一工单里也不得获得维修权。
        """
        if not self.shift_open:
            raise RepairError("已交班：不能再签发维修权")
        if self.route != PRECOMMITTED:
            raise RepairError("当前授权端未选预先约束路线")
        if not approved_by or not acting_post:
            raise RepairError("缺少班次主管批准或临时岗位：不得签发")
        if expires_at <= granted_at:
            raise RepairError("回收时刻必须晚于签发时刻")
        if voucher.work_order != work_order:
            raise RepairError("范围凭证与工单不一致：不得并入别单范围")
        # 工单目标必须落在“诊断已确认”且设备确实存在的分支上
        if branch not in voucher.confirmed or branch not in board.open_branches():
            raise RepairError(
                f"{branch} 未被诊断确认：候补/稳定分支只能继续观察，不得预授权")
        self._seq += 1
        warrant = RepairWarrant(
            warrant_id=f"{work_order}#{self._seq}", branches={branch},
            granted_at=granted_at, expires_at=expires_at,
            issued_by=f"{approved_by}/{acting_post}", route=self.route)
        self._open[warrant.warrant_id] = warrant
        return warrant

    def issue_onsite(self, *args, **kwargs):  # pragma: no cover - 未选路线
        """另一条路线：维修到来时按现况临时给权（本排演不采用）。"""
        raise RepairError("本排演选择预先约束到工单路线，未启用现场发权")

    # ------------------------------------------------------------ 收回/交班
    def revoke(self, warrant_id: str) -> None:
        """单独撤回一张在途维修权（例如交班前撤回实际岗位）。"""
        warrant = self._open.pop(warrant_id, None)
        if warrant is None:
            raise RepairError(f"没有在途维修权 {warrant_id}")
        warrant.revoked = True
        self._closed.append(warrant)

    def end_shift(self, *, now: datetime) -> list[str]:
        """交班或收回：撤回仍在途（未消耗）的维修权，临时入口随即失去写权限。"""
        self.shift_open = False
        revoked = []
        for warrant in list(self._open.values()):
            if warrant.spent:
                # 已消耗的权不再撤回，只移出台账的在途集合；其历史仍留痕
                self._closed.append(warrant)
                del self._open[warrant.warrant_id]
                continue
            warrant.revoked = True
            revoked.append(warrant.warrant_id)
            self._closed.append(warrant)
            del self._open[warrant.warrant_id]
        return revoked

    def warrants(self) -> list[RepairWarrant]:
        return list(self._open.values()) + list(self._closed)

    def ledger(self, *, now: datetime) -> list[dict]:
        """每项权限的开放/归还台账，供逐项核对。"""
        rows = []
        for warrant in self.warrants():
            if warrant.spent:
                status = "spent:" + ",".join(sorted(warrant.spent))
            elif warrant.revoked:
                status = "revoked(returned)"
            elif now > warrant.expires_at:
                status = "expired(returned)"
            else:
                status = "open"
            rows.append({"warrant": warrant.warrant_id,
                         "scope": sorted(warrant.branches),
                         "status": status})
        return rows
