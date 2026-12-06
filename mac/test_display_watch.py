"""Tests for the display watcher's on/off logic.  python3 mac/test_display_watch.py"""
import unittest

import display_watch as dw

dw.say = lambda msg: None  # keep test output quiet


class Mac:
    """A pretend Mac: a clock, the display state, and input."""

    def __init__(self):
        self.t = 0.0
        self.display = True
        self.last_input = 0.0
        self.sent = []
        self.tv_power = "on"   # what the Pi knows about the TV
        self.asked = 0

    def ask(self):
        self.asked += 1
        return self.tv_power

    def idle(self):
        return self.t - self.last_input

    def touch(self):
        self.last_input = self.t

    def watcher(self, tv):
        w = dw.Watcher(lambda: self.display, self.idle, self.sent.append, self.ask,
                       clock=lambda: self.t)
        w.tv, w.last_idle = tv, self.idle()
        self.w = w
        return w

    def run(self, seconds):
        end = self.t + seconds
        while self.t < end:
            self.t += self.w.step()


class WatcherTest(unittest.TestCase):
    def test_display_sleep_turns_tv_off(self):
        mac = Mac()
        mac.watcher("on")
        mac.run(30)
        self.assertEqual(mac.sent, [])
        mac.display = False
        mac.run(10)
        self.assertEqual(mac.sent, ["off"])

    def test_brief_asleep_reading_is_ignored(self):
        mac = Mac()
        w = mac.watcher("on")
        mac.display = False
        mac.t += w.step()
        mac.display = True
        mac.run(30)
        self.assertEqual(mac.sent, [])

    def test_input_wakes_tv_within_a_second(self):
        mac = Mac()
        mac.watcher("off")
        mac.display = False
        mac.run(600)
        self.assertEqual(mac.sent, [])
        mac.touch()
        start = mac.t
        while True:
            wait = mac.w.step()   # the check happens now, at mac.t
            if mac.sent:
                break
            mac.t += wait
        self.assertEqual(mac.sent, ["on"])
        self.assertLessEqual(mac.t - start, dw.OFF_POLL)

    def test_wake_flicker_from_log_still_wakes_tv(self):
        # 6 Dec 13:01:26 in the power log: input, display on, then straight
        # back off because the TV is in standby. The old watcher sent "off".
        mac = Mac()
        mac.watcher("off")
        mac.display = False
        mac.run(120)
        mac.touch()
        mac.display = True
        mac.run(0.5)
        mac.display = False   # macOS gives up: no screen
        mac.run(5)
        self.assertEqual(mac.sent, ["on"])
        mac.display = True    # TV comes up, the Mac finds it
        mac.run(120)
        self.assertEqual(mac.sent, ["on"])

    def test_no_off_during_wake_grace(self):
        mac = Mac()
        mac.watcher("off")
        mac.display = False
        mac.run(10)
        mac.touch()
        mac.run(dw.WAKE_GRACE - 5)   # display still reads asleep throughout
        self.assertEqual(mac.sent, ["on"])

    def test_failed_wake_gives_up_and_next_input_retries(self):
        mac = Mac()
        mac.watcher("off")
        mac.display = False
        mac.run(10)
        mac.touch()
        mac.run(dw.WAKE_GRACE + 10)  # display never came on
        self.assertEqual(mac.sent, ["on", "off"])
        mac.touch()
        mac.run(1)
        self.assertEqual(mac.sent, ["on", "off", "on"])

    def test_hot_corner_movement_does_not_wake(self):
        # Mouse moves into the hot corner, then stops; the display sleeps.
        mac = Mac()
        mac.watcher("on")
        mac.touch()
        mac.display = False
        mac.run(30)
        self.assertEqual(mac.sent, ["off"])

    def test_unreadable_display_state_keeps_tv_on(self):
        mac = Mac()
        w = dw.Watcher(lambda: None, mac.idle, mac.sent.append, clock=lambda: mac.t)
        w.tv = "on"
        mac.w = w
        mac.run(60)
        self.assertEqual(mac.sent, [])

    # --- TV turned off with its remote while the display is on ---

    def test_coming_back_after_remote_standby_wakes_tv(self):
        mac = Mac()
        mac.watcher("on")
        mac.tv_power = "standby"   # TV remote
        mac.run(60)                # you walk away; display stays on
        mac.touch()
        start = mac.t
        while True:
            wait = mac.w.step()
            if mac.sent:
                break
            mac.t += wait
        self.assertEqual(mac.sent, ["on"])
        self.assertLessEqual(mac.t - start, dw.ON_TICK)

    def test_working_without_pauses_does_not_ask_the_pi(self):
        mac = Mac()
        mac.watcher("on")
        for _ in range(120):       # input every second for 2 minutes
            mac.touch()
            mac.run(1)
        self.assertEqual(mac.asked, 0)
        self.assertEqual(mac.sent, [])

    def test_coming_back_with_tv_on_asks_once_and_does_nothing(self):
        mac = Mac()
        mac.watcher("on")
        mac.run(30)
        mac.touch()
        mac.run(5)
        self.assertEqual(mac.asked, 1)
        self.assertEqual(mac.sent, [])

    def test_pi_unreachable_does_nothing(self):
        mac = Mac()
        mac.watcher("on")
        mac.tv_power = None
        mac.run(30)
        mac.touch()
        mac.run(5)
        self.assertEqual(mac.sent, [])

    def test_short_pause_does_not_count_as_coming_back(self):
        mac = Mac()
        mac.watcher("on")
        mac.tv_power = "standby"
        mac.touch()
        mac.run(dw.RETURN_IDLE - 2)
        mac.touch()
        mac.run(1)
        self.assertEqual(mac.asked, 0)


if __name__ == "__main__":
    unittest.main()
