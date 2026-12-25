from datetime import date

import pytest

from agent import policy
from agent.spoken_dates import parse_spoken_date

TODAY = date(2026, 12, 25)


@pytest.mark.parametrize("text,amount", [
    ("Could I do fifty dollars a week?", 50), ("$80 a fortnight", 80), ("a hundred dollars a fortnight", 100),
    ("Two hundred dollars a month.", 200), ("Okay, sixty five dollars a week then.", 65),
    ("one fifty a month", 150), ("I could do 37.50 each week", 37.5), ("I can't pay anything", None),
    ("Three hundred dollars a month.", 300), ("a hundred and twenty a month", 120),
])
def test_amounts(text, amount):
    assert policy.parse_spoken_amount(text) == amount


@pytest.mark.parametrize("text,freq", [
    ("fifty a week", "weekly"), ("every fortnight", "fortnightly"), ("monthly please", "monthly"),
    ("every two weeks", "fortnightly"), ("whenever", None),
])
def test_frequency(text, freq):
    assert policy.parse_frequency(text) == freq


def test_plan_bounds():
    # $1,840 over 12 months weekly needs at least $35.39
    ok = policy.check_plan(1840, 50, "weekly", None, TODAY)
    assert ok.ok and ok.payments == 37
    low = policy.check_plan(1840, 20, "weekly", None, TODAY)
    assert not low.ok and "minimum of $35.39" in low.reason
    assert not policy.check_plan(400, 500, "monthly", None, TODAY).ok          # more than the balance
    assert not policy.check_plan(400, 50, "yearly", None, TODAY).ok             # unknown frequency
    assert not policy.check_plan(1840, 50, "weekly", date(2027, 2, 1), TODAY).ok  # starts too late
    assert policy.check_plan(620.50, 40, "fortnightly", None, TODAY).ok          # floor of $40 applies


def test_hardship_and_disclosure_words():
    assert policy.hardship_signal("I've lost my job, I can't pay anything") == "lost my job"
    assert policy.hardship_signal("things are tight since my partner and I separated") == "separated"
    assert policy.hardship_signal("I'm on Centrelink at the moment") == "Centrelink"
    assert policy.hardship_signal("Yeah, speaking.") is None
    assert policy.disclosure_hit("It's about your overdue balance") == "overdue"
    assert policy.disclosure_hit("May I speak with Daniel Morrison, please?") is None


def test_spoken_dob():
    assert parse_spoken_date("Fourteenth of March, nineteen eighty six.") == date(1986, 3, 14)
    assert parse_spoken_date("the third of July, nineteen ninety one.") == date(1991, 7, 3)
    assert parse_spoken_date("Twenty seventh of August, nineteen eighty one") == date(1981, 8, 27)
    assert parse_spoken_date("I'm not giving my date of birth to a robot.") is None
