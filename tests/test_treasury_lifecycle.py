import unittest

from sana_core.treasury import resolve_check_transition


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


if __name__ == "__main__":
    unittest.main()
