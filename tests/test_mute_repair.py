# -*- coding: utf-8 -*-
"""静音回路进检：诊断范围凭证、临时维修权与交班收回的单元测试。"""

import unittest
from datetime import datetime, timedelta

from festival_catalog.mute_repair import (BASELINE, CANDIDATE, CONFIRMED, LISTENING,
                                          MUTED, ONSITE, PRECOMMITTED, STEADY,
                                          DiagnosticsDesk, MuteBoard, RepairError,
                                          ShiftSupervisor)

T0 = datetime.fromisoformat("2026-11-28T13:00:00+04:00")
EXPIRY = T0 + timedelta(minutes=45)
LATER = T0 + timedelta(hours=2)


def _fix_diagnosis(board, work_order="WO-01", observed=None):
    desk = DiagnosticsDesk()
    observed = observed or ["acoustic/west", "acoustic/east", "stage/west"]
    return desk.diagnose(board, now=T0, work_order=work_order, observed=observed)


class DiagnosisTests(unittest.TestCase):
    def test_same_phrase_does_not_equal_approved_scope(self):
        board = MuteBoard()
        voucher = _fix_diagnosis(board)
        # 同短语：可复现故障的 acoustic/west 确认；稳定的 stage/west 只是基线
        self.assertEqual(board.prompts()["acoustic/west"],
                         board.prompts()["stage/west"])
        self.assertIn("acoustic/west", voucher.confirmed)
        self.assertNotIn("stage/west", voucher.confirmed)
        self.assertIn("stage/west", voucher.baseline)

    def test_candidate_is_only_observed(self):
        board = MuteBoard()
        voucher = _fix_diagnosis(board)
        self.assertIn("acoustic/east", voucher.candidates)
        self.assertNotIn("acoustic/east", voucher.confirmed)

    def test_diagnosis_only_trusts_reproducible_fault(self):
        board = MuteBoard()
        check = board.actual_check("acoustic/east")
        self.assertTrue(check["fault"])
        self.assertFalse(check["reproducible"])
        voucher = _fix_diagnosis(board)
        self.assertNotIn("acoustic/east", voucher.confirmed)


class AuthorizationTests(unittest.TestCase):
    def setUp(self):
        self.board = MuteBoard()
        self.voucher = _fix_diagnosis(self.board)
        self.supervisor = ShiftSupervisor(route=PRECOMMITTED)

    def test_warning_only_for_confirmed_branch(self):
        w = self.supervisor.issue_for_work_order(
            work_order="WO-01", branch="acoustic/west", board=self.board,
            voucher=self.voucher, approved_by="班次主管",
            acting_post="临时值守", granted_at=T0, expires_at=EXPIRY)
        self.assertEqual(w.branches, {"acoustic/west"})
        for branch in ("acoustic/east", "stage/west", "stage/east"):
            with self.assertRaises(RepairError):
                self.supervisor.issue_for_work_order(
                    work_order="WO-01", branch=branch, board=self.board,
                    voucher=self.voucher, approved_by="班次主管",
                    acting_post="临时值守", granted_at=T0, expires_at=EXPIRY)

    def test_requires_approval_post_and_valid_window(self):
        with self.assertRaises(RepairError):
            self.supervisor.issue_for_work_order(
                work_order="WO-01", branch="acoustic/west", board=self.board,
                voucher=self.voucher, approved_by="", acting_post="临时值守",
                granted_at=T0, expires_at=EXPIRY)
        with self.assertRaises(RepairError):
            self.supervisor.issue_for_work_order(
                work_order="WO-01", branch="acoustic/west", board=self.board,
                voucher=self.voucher, approved_by="班次主管", acting_post="",
                granted_at=T0, expires_at=EXPIRY)
        with self.assertRaises(RepairError):
            self.supervisor.issue_for_work_order(
                work_order="WO-01", branch="acoustic/west", board=self.board,
                voucher=self.voucher, approved_by="班次主管",
                acting_post="临时值守", granted_at=T0, expires_at=T0)

    def test_wrong_work_order_voucher_is_rejected(self):
        with self.assertRaises(RepairError):
            self.supervisor.issue_for_work_order(
                work_order="WO-99", branch="acoustic/west", board=self.board,
                voucher=self.voucher, approved_by="班次主管",
                acting_post="临时值守", granted_at=T0, expires_at=EXPIRY)

    def test_onsite_route_not_selected(self):
        sup = ShiftSupervisor(route=ONSITE)
        with self.assertRaises(RepairError):
            sup.issue_for_work_order(
                work_order="WO-01", branch="acoustic/west", board=self.board,
                voucher=self.voucher, approved_by="班次主管",
                acting_post="临时值守", granted_at=T0, expires_at=EXPIRY)


class RepairWriteGateTests(unittest.TestCase):
    def setUp(self):
        self.board = MuteBoard()
        self.voucher = _fix_diagnosis(self.board)
        self.supervisor = ShiftSupervisor(route=PRECOMMITTED)
        self.w = self.supervisor.issue_for_work_order(
            work_order="WO-01", branch="acoustic/west", board=self.board,
            voucher=self.voucher, approved_by="班次主管",
            acting_post="临时值守", granted_at=T0, expires_at=EXPIRY)

    def test_pause_consumes_warrant_and_is_single_use(self):
        self.board.repair("acoustic/west", "pause", warrant=self.w,
                          voucher=self.voucher, now=T0)
        self.assertEqual(self.board.state_of("acoustic/west"), MUTED)
        self.assertIn("acoustic/west", self.w.spent)
        with self.assertRaises(RepairError):
            self.board.repair("acoustic/west", "resume", warrant=self.w,
                              voucher=self.voucher, now=T0)

    def test_no_warrant_closes_write(self):
        with self.assertRaises(RepairError):
            self.board.repair("acoustic/west", "pause", warrant=None,
                              voucher=self.voucher, now=T0)
        self.assertEqual(self.board.state_of("acoustic/west"), LISTENING)

    def test_out_of_scope_and_expired_writes_are_rejected(self):
        with self.assertRaises(RepairError):
            self.board.repair("stage/west", "pause", warrant=self.w,
                              voucher=self.voucher, now=T0)
        with self.assertRaises(RepairError):
            self.board.repair("acoustic/west", "pause", warrant=self.w,
                              voucher=self.voucher, now=LATER)
        self.assertEqual(self.board.state_of("acoustic/west"), LISTENING)

    def test_tampered_phrase_invalidates_fixed_voucher(self):
        self.board.present_prompt("acoustic/west", "现象被单改：来源不明")
        with self.assertRaises(RepairError):
            self.board.repair("acoustic/west", "pause", warrant=self.w,
                              voucher=self.voucher, now=T0)
        self.assertEqual(self.board.state_of("acoustic/west"), LISTENING)

    def test_revoked_post_cannot_write(self):
        self.supervisor.revoke(self.w.warrant_id)
        with self.assertRaises(RepairError):
            self.board.repair("acoustic/west", "pause", warrant=self.w,
                              voucher=self.voucher, now=T0)
        self.assertEqual(self.board.state_of("acoustic/west"), LISTENING)


class HandoverTests(unittest.TestCase):
    def setUp(self):
        self.board = MuteBoard()
        self.voucher = _fix_diagnosis(self.board)
        self.supervisor = ShiftSupervisor(route=PRECOMMITTED)

    def test_handover_closes_write_keeps_readonly_and_prior_actions(self):
        prior = self.board.history_of("stage/east")
        # 交班前本班已查的普通只读观察
        observed_before = {b: self.board.actual_check(b)
                           for b in self.board.open_branches()}
        w = self.supervisor.issue_for_work_order(
            work_order="WO-01", branch="acoustic/west", board=self.board,
            voucher=self.voucher, approved_by="班次主管",
            acting_post="临时值守", granted_at=T0, expires_at=EXPIRY)
        self.supervisor.end_shift(now=T0)
        # 写口关闭
        with self.assertRaises(RepairError):
            self.board.repair("acoustic/west", "pause", warrant=w,
                              voucher=self.voucher, now=T0)
        # 只读仍可核回：逐支对回交班前的实际观察
        for branch in self.board.open_branches():
            self.assertEqual(self.board.actual_check(branch), observed_before[branch])
        self.assertEqual(self.board.history_of("stage/east"), prior)
        self.assertEqual(self.board.state_of("stage/east"), MUTED)

    def test_cannot_issue_after_shift_end(self):
        self.supervisor.end_shift(now=T0)
        with self.assertRaises(RepairError):
            self.supervisor.issue_for_work_order(
                work_order="WO-02", branch="acoustic/west", board=self.board,
                voucher=_fix_diagnosis(self.board, "WO-02"),
                approved_by="班次主管", acting_post="临时值守",
                granted_at=T0, expires_at=EXPIRY)

    def test_ledger_tracks_open_spent_revoked(self):
        w1 = self.supervisor.issue_for_work_order(
            work_order="WO-01", branch="acoustic/west", board=self.board,
            voucher=self.voucher, approved_by="班次主管",
            acting_post="临时值守", granted_at=T0, expires_at=EXPIRY)
        self.board.repair("acoustic/west", "pause", warrant=w1,
                          voucher=self.voucher, now=T0)
        w2 = self.supervisor.issue_for_work_order(
            work_order="WO-02", branch="acoustic/west",
            board=self.board,
            voucher=_fix_diagnosis(self.board, "WO-02"),
            approved_by="班次主管", acting_post="临时值守",
            granted_at=T0, expires_at=EXPIRY)
        self.supervisor.revoke(w2.warrant_id)
        rows = {r["warrant"]: r["status"] for r in self.supervisor.ledger(now=T0)}
        self.assertEqual(rows[w1.warrant_id], "spent:acoustic/west")
        self.assertEqual(rows[w2.warrant_id], "revoked(returned)")


if __name__ == "__main__":
    unittest.main(verbosity=2)
