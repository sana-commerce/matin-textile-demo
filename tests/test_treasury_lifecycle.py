import unittest

from sana_core.treasury import resolve_check_transition, resolve_issued_check_transition


class TreasuryCheckLifecycleTests(unittest.TestCase):
    def test_deposit_then_clear(self):
        self.assertEqual(resolve_check_transition("in_custody", "deposit"), "deposited")
        self.assertEqual(resolve_check_transition("deposited", "clear"), "cleared")

    def test_bounced_check_can_be_redeposited(self):
        self.assertEqual(resolve_check_transition("deposited", "bounce"), "bounced")
        self.assertEqual(resolve_check_transition("bounced", "redeposit"), "deposited")

    def test_return_is_supported_from_custody_deposit_or_bounce(self):
        for status in ("in_custody", "deposited", "bounced"):
            self.assertEqual(resolve_check_transition(status, "return"), "returned")

    def test_clear_requires_prior_deposit(self):
        with self.assertRaises(ValueError):
            resolve_check_transition("in_custody", "clear")

    def test_returned_check_cannot_be_deposited_again(self):
        with self.assertRaises(ValueError):
            resolve_check_transition("returned", "deposit")

    def test_unknown_action_is_rejected(self):
        with self.assertRaises(ValueError):
            resolve_check_transition("in_custody", "delete")

    def test_issued_check_can_be_issued_presented_and_cleared(self):
        self.assertEqual(resolve_issued_check_transition("prepared", "issue"), ("issued", "beneficiary"))
        self.assertEqual(resolve_issued_check_transition("issued", "present"), ("presented", "bank"))
        self.assertEqual(resolve_issued_check_transition("presented", "clear"), ("cleared", "bank"))

    def test_prepared_issued_check_can_be_voided_but_not_after_issue(self):
        self.assertEqual(resolve_issued_check_transition("prepared", "void"), ("voided", "business_custody"))
        with self.assertRaises(ValueError):
            resolve_issued_check_transition("presented", "void")

    def test_issued_check_can_be_stopped_before_presentation(self):
        self.assertEqual(resolve_issued_check_transition("issued", "stop_payment"), ("stopped", "beneficiary"))
        with self.assertRaises(ValueError):
            resolve_issued_check_transition("presented", "stop_payment")


if __name__ == "__main__":
    unittest.main()
