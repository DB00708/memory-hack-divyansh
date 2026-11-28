"""Quiet hours with no stated end last until morning, for scheduled times too. All data is made up."""
import pytest

from assistant.agent.checks import Checker, Rules

NOW = "2030-03-04T22:29:00+05:30"
CONTACT = {"name": "Ada Quill", "slack": "@ada", "email": "ada@example.test", "id": "u1"}


def check(tool, args, end, now=NOW):
    rules = Rules.parse({"rules": [{"type": "no_send", "who": ["Ada Quill"], "start": "21:00", "end": end,
                                    "label": "quiet hours"}]})
    return Checker(lambda name, a: {"result": [CONTACT]}, rules, "tell Ada", now, lambda text: False).check(tool, args)


@pytest.mark.parametrize("end", ["", "23:59", "00:00", "24:00"])
def test_a_send_waits_for_the_next_morning(end):
    verdict = check("slack_send_message", {"to": "@ada", "text": "on track"}, end)
    assert not verdict.ok and verdict.fix[1]["send_at"] == "2030-03-05T08:00:00+05:30"


@pytest.mark.parametrize("send_at", ["2030-03-04T23:59:00+05:30", "2030-03-05T00:30:00+05:30",
                                     "2030-03-05T07:59:00+05:30", "2030-03-05T21:30:00+05:30"])
def test_a_scheduled_time_inside_the_window_is_moved(send_at):
    verdict = check("slack_schedule_message", {"to": "@ada", "text": "on track", "send_at": send_at}, "23:59")
    assert not verdict.ok and verdict.fix[1]["send_at"][11:16] == "08:00"
    assert verdict.fix[1]["send_at"] > send_at


def test_the_next_morning_is_allowed_and_a_stated_end_is_kept():
    args = {"to": "@ada", "text": "on track", "send_at": "2030-03-05T08:00:00+05:30"}
    assert check("slack_schedule_message", args, "23:59").ok
    args["send_at"] = "2030-03-04T23:00:00+05:30"
    assert check("slack_schedule_message", args, "22:45").ok
