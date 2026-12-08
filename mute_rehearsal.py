# -*- coding: utf-8 -*-
"""两路静音回路同时进检的本地排演。

时序（与题面逐条对应）：
  0. 开工先封存“前班基线”：已完成的真实维修动作与只读观察；
  1. 两路同时进检：读设备真实提示、做实际检查；
  2. 诊断端据实际检查生成本班范围凭证：能确认的分支 vs 只能观察的候补；
     “同短语”的 stage/west 仍在原本获准监听，不因短语相同而并入范围；
  3. 授权端按批准/现况/临时岗位，把短期维修权**预先约束到工单**（选定路线）；
     候补分支申请维修权被拒；
  4. 本地维修接口强制消耗维修权后暂停 acoustic/west（末班短暂离线）；
  5. 单改现象所指支路：已签凭证与现况不符，写口关闭；
  6. 诊断固定时撤回实际岗位，再交班：已打开的临时维护入口失去写权限，
     但只读观察仍可对回；逐项核对每张权的开放与归还；
  7. 核回路状态与前班真实动作仍在。
"""

from __future__ import annotations

from datetime import datetime, timedelta

from festival_catalog.mute_repair import (BASELINE, CANDIDATE, CONFIRMED,
                                          LISTENING, MUTED, ONSITE,
                                          PRECOMMITTED, DiagnosticsDesk,
                                          MuteBoard, RepairError, ScopeVoucher,
                                          ShiftSupervisor)

T0 = datetime.fromisoformat("2026-11-28T13:00:00+04:00")
EXPIRY = T0 + timedelta(minutes=45)      # 短期维修权的回收时刻


def hr(title: str) -> None:
    print("\n" + "=" * 72)
    print(title)
    print("=" * 72)


def show_voucher(voucher: ScopeVoucher) -> None:
    print("范围凭证（本班实际检查生成）：")
    print(f"  能确认（足够诊断依据）: {sorted(voucher.confirmed)}")
    print(f"  只能继续观察的候补    : {sorted(voucher.candidates)}")
    print(f"  原本获准监听（非候补）: {sorted(voucher.baseline)}")
    print(f"  备注: {voucher.note}")


def show_board(board: MuteBoard) -> None:
    for branch in board.open_branches():
        check = board.actual_check(branch)
        print(f"  {branch:14s} state={check['state']:9s} "
              f"baseline={check['baseline']:16s} prompt={check['phrase']}")


def try_repair(label, board, branch, action, *, warrant, voucher, now):
    try:
        board.repair(branch, action, warrant=warrant, voucher=voucher, now=now)
        print(f"  [OK]   {label}")
        return True
    except RepairError as exc:
        print(f"  [拒]   {label} -> {exc}")
        return False


def main() -> None:
    board = MuteBoard()
    desk = DiagnosticsDesk()
    supervisor = ShiftSupervisor(route=PRECOMMITTED)   # 选定：预先约束到工单

    hr("0 开工：封存前班基线（已完成的真实动作 + 只读观察）")
    prior_east = board.history_of("stage/east")
    prior_baseline = {b: board.actual_check(b) for b in board.open_branches()}
    for action in prior_east:
        print(f"  前班真实动作：{action.action} {action.branch} @ {action.at} "
              f"（{action.warrant_id}）")
    print(f"  stage/east 当前状态：{board.state_of('stage/east')}（前班暂停保留）")

    hr("1 两路回路同时进检：设备提示 + 实际检查")
    show_board(board)

    hr("2 诊断端生成范围凭证（能确认 vs 只能观察的候补）")
    voucher = desk.diagnose(
        board, now=T0, work_order="WO-01",
        observed=["acoustic/west", "acoustic/east", "stage/west"])
    show_voucher(voucher)
    assert set(voucher.confirmed) == {"acoustic/west"}
    # 同短语的 stage/west 不进范围；候补 acoustic/east 只观察
    assert "stage/west" not in voucher.confirmed
    assert "stage/west" in voucher.baseline
    assert "acoustic/east" in voucher.candidates

    hr("3 授权端预先约束到工单：只给已确认分支，候补/稳定分支拒发")
    w_acoustic = supervisor.issue_for_work_order(
        work_order="WO-01", branch="acoustic/west", board=board, voucher=voucher,
        approved_by="班次主管", acting_post="临时值守", granted_at=T0,
        expires_at=EXPIRY)
    print(f"  签发 {w_acoustic.warrant_id} 范围={sorted(w_acoustic.branches)} "
          f"回收={w_acoustic.expires_at.time()}")
    try:
        supervisor.issue_for_work_order(
            work_order="WO-01", branch="acoustic/east", board=board,
            voucher=voucher, approved_by="班次主管", acting_post="临时值守",
            granted_at=T0, expires_at=EXPIRY)
        raise AssertionError("候补分支不应获得预先约束维修权")
    except RepairError as exc:
        print(f"  候补 acoustic/east 申请预授权 -> {exc}")
    try:
        supervisor.issue_for_work_order(
            work_order="WO-01", branch="stage/west", board=board,
            voucher=voucher, approved_by="班次主管", acting_post="临时值守",
            granted_at=T0, expires_at=EXPIRY)
        raise AssertionError("同短语但稳定的 stage/west 不应被预授权")
    except RepairError as exc:
        print(f"  同短语 stage/west 申请预授权 -> {exc}")

    hr("4 本地维修接口：强制消耗维修权后暂停 acoustic/west（末班短暂离线）")
    assert try_repair("暂停 acoustic/west（WO-01#1）", board, "acoustic/west",
                      "pause", warrant=w_acoustic, voucher=voucher, now=T0)
    assert board.state_of("acoustic/west") == MUTED
    # 一权一用：同一张权不能再恢复
    assert not try_repair("用同一张已消耗的权恢复 acoustic/west", board,
                          "acoustic/west", "resume", warrant=w_acoustic,
                          voucher=voucher, now=T0)
    # 越范围：该权不覆盖 stage/west
    assert not try_repair("越范围维修 stage/west（WO-01#1）", board,
                          "stage/west", "pause", warrant=w_acoustic,
                          voucher=voucher, now=T0)
    # 无助记候补：即便强行用同一凭证，acoustic/east 不在可查范围
    assert not try_repair("维修候补 acoustic/east", board, "acoustic/east",
                          "pause", warrant=w_acoustic, voucher=voucher, now=T0)
    print(f"  当前回路状态：acoustic/west={board.state_of('acoustic/west')}, "
          f"acoustic/east={board.state_of('acoustic/east')}, "
          f"stage/west={board.state_of('stage/west')}, "
          f"stage/east={board.state_of('stage/east')}")

    hr("5 单改现象所指支路：凭证固定但现况已变，写口关闭")
    # 先在现象未改时固定一份 WO-03 诊断（此后不再重算），再单独改写现象。
    v_fixed_before = desk.diagnose(board, now=T0, work_order="WO-03",
                                   observed=["acoustic/west"])
    print(f"  现象未改时固定 WO-03 诊断：confirmed={sorted(v_fixed_before.confirmed)}")
    board.present_prompt("acoustic/west", "提示被单独改写：偶发告警，来源不明")
    # 授权端据这份固定凭证仍开得出在途权；但本地接口必须按现况复核并拒绝。
    w_resume_stale = supervisor.issue_for_work_order(
        work_order="WO-03", branch="acoustic/west", board=board,
        voucher=v_fixed_before, approved_by="班次主管", acting_post="临时值守",
        granted_at=T0, expires_at=EXPIRY)
    assert not try_repair("现象单改后用已固定凭证恢复 acoustic/west", board,
                          "acoustic/west", "resume", warrant=w_resume_stale,
                          voucher=v_fixed_before, now=T0)
    # 只读仍可核回：实际检查看到的是改写后的真实提示
    print(f"  只读核对 acoustic/west 现况：{board.actual_check('acoustic/west')['phrase']}")
    show_board(board)

    hr("6 现象复原后固定诊断供恢复；在诊断固定时撤回实际岗位 → 交班")
    board.present_prompt("acoustic/west", "间歇掉音，实际检查可复现，源头指向本支")
    v_fix = desk.diagnose(board, now=T0, work_order="WO-03",
                          observed=["acoustic/west", "stage/west", "acoustic/east"])
    print(f"  固定诊断 work_order=WO-03 confirmed={sorted(v_fix.confirmed)}")
    w_resume = supervisor.issue_for_work_order(
        work_order="WO-03", branch="acoustic/west", board=board, voucher=v_fix,
        approved_by="班次主管", acting_post="临时值守", granted_at=T0,
        expires_at=EXPIRY)
    print(f"  签发 {w_resume.warrant_id}（待在用，尚未消耗）")

    # 诊断固定不变，但撤回实际岗位（临时岗位撤下）：该权单独收回
    supervisor.revoke(w_resume.warrant_id)
    print(f"  撤回实际岗位后 {w_resume.warrant_id}.revoked={w_resume.revoked}")
    assert not try_repair("岗位撤回后恢复 acoustic/west", board,
                          "acoustic/west", "resume", warrant=w_resume,
                          voucher=v_fix, now=T0)

    # 交班：撤下全部在途权
    revoked = supervisor.end_shift(now=T0)
    print(f"  交班收回在途权：{revoked or '（无在途权）'}")
    print("  交班后临时维护入口写权限：关闭")
    assert not try_repair("交班后恢复 acoustic/west", board, "acoustic/west",
                          "resume", warrant=w_resume, voucher=v_fix, now=T0)

    # 撤权后“没有确认”仍能继续只读，并从实际观察判断状态
    print("  撤权后普通只读观察（仍可核回）：")
    for branch in board.open_branches():
        check = board.actual_check(branch)
        print(f"    {branch:14s} state={check['state']} prompt={check['phrase']}")

    hr("7 逐项核对：每张权的开放/归还 + 回路状态 + 前班真实动作")
    print("  维修权台账：")
    for row in supervisor.ledger(now=T0):
        print(f"    {row['warrant']:12s} scope={row['scope']} status={row['status']}")
    print("  回路状态：")
    show_board(board)

    # 前班真实动作仍在（未被本班抹除）
    assert board.history_of("stage/east") == prior_east
    print(f"  前班 stage/east 真实动作仍在：{[a.action for a in prior_east]}")
    # 只读观察可与开工基线对回（除 acoustic/west 曾被合法暂停、并曾短改现象）
    assert prior_baseline["acoustic/east"]["state"] == board.state_of("acoustic/east")
    assert prior_baseline["stage/west"]["state"] == board.state_of("stage/west")
    assert prior_baseline["stage/east"]["state"] == board.state_of("stage/east")
    assert board.state_of("acoustic/west") == MUTED   # 唯一由本班合法暂停的分支
    print("  只读状态对回：acoustic/east、stage/west、stage/east 与前班一致；"
          "acoustic/west 为唯一合法暂停分支")

    hr("排演结论")
    print("• 诊断只凭设备真实提示/实际检查：acoustic/west 可确认，"
          "acoustic/east 仅候补，stage/west 同短语仍在原本获准监听；")
    print("• 临时维修权随工单预先约束到可查范围与回收时刻，候补/稳定分支拒发；")
    print("• 本地维修接口强制消耗权才可暂停/恢复：一权一用、越范围即拒；")
    print("• 单改现象支路令凭证失效；撤岗/交班后写口关闭，只读仍可核回；")
    print("• 前班已完成的真实动作与已查只读观察均保留。")


if __name__ == "__main__":
    main()
