"""Tests for the watcher's on/off decisions.  python3 mac/test_display_watch.py"""
import unittest

import display_watch as dw

dw.say = lambda msg: None  # keep test output quiet


class Rig:
    """A pretend Pi and clock around a Watcher."""

    def __init__(self, tv="on", reply="ok"):
        self.t = 0.0
        self.sent = []
        self.reply = reply
        self.timers = []
        self.w = dw.Watcher(self.send, self.later, clock=lambda: self.t)
        self.w.tv_is(tv)

    def send(self, command):
        self.sent.append(command)
        return self.reply

    def later(self, seconds, fn):
        self.timers.append((self.t + seconds, fn))

    def wait(self, seconds):
        self.t += seconds
        due = [t for t in self.timers if t[0] <= self.t]
        self.timers = [t for t in self.timers if t[0] > self.t]
        for _, fn in due:
            fn()


class WatcherTest(unittest.TestCase):
    def test_display_sleep_turns_tv_off(self):
        r = Rig()
        r.w.display_is("sleep")
        self.assertEqual(r.sent, ["off"])
        self.assertEqual(r.w.tv, "standby")
        self.assertTrue(r.w.standby.is_set())

    def test_display_sleep_with_tv_already_in_standby_does_nothing(self):
        r = Rig(tv="standby")
        r.w.display_is("sleep")
        self.assertEqual(r.sent, [])

    def test_input_in_standby_turns_tv_on(self):
        r = Rig(tv="standby")
        r.w.input_seen(120)
        self.assertEqual(r.sent, ["on"])
        self.assertEqual(r.w.tv, "on")
        self.assertFalse(r.w.standby.is_set())

    def test_input_with_tv_on_does_nothing(self):
        r = Rig()
        r.w.input_seen(120)
        self.assertEqual(r.sent, [])

    def test_remote_standby_then_input_wakes_tv(self):
        r = Rig()
        r.w.tv_is("standby")       # the Pi: TV turned off with its remote
        r.w.input_seen(30)
        self.assertEqual(r.sent, ["on"])

    def test_wake_flicker_does_not_turn_tv_back_off(self):
        # 6 Dec 13:01:26 in the power log: input, display on, then straight
        # back off because the TV is still in standby.
        r = Rig(tv="standby")
        r.w.input_seen(120)
        r.w.display_is("wake")
        r.wait(1)
        r.w.display_is("sleep")
        r.wait(3)
        r.w.display_is("wake")     # the TV comes up and the Mac finds it
        r.wait(dw.WAKE_GRACE)
        self.assertEqual(r.sent, ["on"])

    def test_display_still_asleep_after_grace_turns_tv_off(self):
        r = Rig(tv="standby")
        r.w.input_seen(120)
        r.wait(1)
        r.w.display_is("sleep")
        r.w.display_is("sleep")    # a second announcement: still one recheck
        r.wait(dw.WAKE_GRACE)
        self.assertEqual(r.sent, ["on", "off"])

    def test_failed_on_keeps_watching_for_input(self):
        r = Rig(tv="standby", reply="error no answer over USB")
        r.w.input_seen(120)
        self.assertEqual(r.w.tv, "standby")
        r.w.input_seen(3)
        self.assertEqual(r.sent, ["on", "on"])

    def test_failed_off_leaves_tv_on(self):
        r = Rig(reply="error piCEC USB not connected")
        r.w.display_is("sleep")
        self.assertEqual(r.w.tv, "on")

    def test_other_commands_pass_through_without_changing_state(self):
        r = Rig(reply="ok pwr-state: on (0x00)")
        self.assertEqual(r.w.command("status"), "ok pwr-state: on (0x00)")
        self.assertEqual(r.w.tv, "on")


if __name__ == "__main__":
    unittest.main()
