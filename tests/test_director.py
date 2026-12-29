from dataclasses import replace
import random

import pytest

from director.config import Preset, sermon
from director.detect import Box, Detections, Shot
from director.engine import Director


class Clock:
    def __init__(self):
        self.now = 0.

    def __call__(self):
        return self.now


PERSON = Box(.38, .16, .24, .72, .95)
FACE = Box(.44, .16, .12, .20, .92)
WIDE = Box(.15, .17, .23, .61, .93)
EDGE = Box(.73, .18, .24, .69, .92)
SMALL = Box(.49, .19, .025, .025, .94)


def observations(close=PERSON, alternate_face=FACE):
    return {
        1: Shot(True, close, FACE if close else None),
        2: Shot(True, PERSON, alternate_face),
        3: Shot(True, WIDE),
        4: Shot(True, PERSON),
        5: Shot(True, PERSON, FACE),
    }


def fixture(*, timed=True, **settings):
    preset, clock = sermon(), Clock()
    data = preset.model_dump()
    data["timing"].update({"eligible_dwell": .25, "min_gap": .1, "min_shot": .1, **settings})
    director = Director(Preset.model_validate(data), clock, random.Random(1))
    director.program_changed(1)
    director.set_mode("suggest")
    director.set_sermon_timer(timed)
    return director, clock


def tick(director, clock, at, shots, **options):
    clock.now = at
    return director.tick(Detections(round(at * 1000) + 1, at, at, .001, 0, shots), None, **options)


def test_sustained_edge_wide_and_stable_return():
    director, clock = fixture(timed=False)
    assert tick(director, clock, 0, observations()) is None
    assert tick(director, clock, .3, observations()) is None
    assert tick(director, clock, .7, observations(EDGE)) is None
    assert tick(director, clock, 1.1, observations(EDGE)) is None
    fallback = tick(director, clock, 1.25, observations(EDGE))
    assert (fallback.source, fallback.kind) == (3, "framing")
    director.program_changed(3, fallback)
    for at, person in [(1.5, None), (2., PERSON), (2.6, PERSON), (2.8, None),
                       (3., PERSON), (4., PERSON), (4.9, PERSON)]:
        assert tick(director, clock, at, observations(person)) is None
    returning = tick(director, clock, 5.05, observations())
    assert (returning.source, returning.kind) == (1, "return")
    director.program_changed(1, returning)
    assert tick(director, clock, 5.2, observations()) is None


def test_missing_grace_and_hold_without_eligible_fallback():
    director, clock = fixture(timed=False)
    shots = observations(None, None)
    shots[3] = Shot(False, WIDE)
    assert tick(director, clock, 0, shots) is None
    assert tick(director, clock, 1., shots) is None
    assert tick(director, clock, 1.25, shots) is None
    assert "No eligible framing fallback" in director.reason
    shots[3] = Shot(True, WIDE)
    assert tick(director, clock, 1.4, shots) is None
    assert tick(director, clock, 1.7, shots).source == 3


@pytest.mark.parametrize("face, reason", [(None, "Face absent"), (SMALL, "Face too small"),
                                           (replace(FACE, score=.4), "Face confidence too low"),
                                           (replace(FACE, y=.75), "Face outside position zone")])
def test_timed_cut_holds_on_ineligible_face_then_waits_for_full_dwell(face, reason):
    director, clock = fixture(framing=False, interval_mode="fixed", fixed=1, wide_interval_multiplier=0)
    for at in (0, .3, 1.05):
        assert tick(director, clock, at, observations(alternate_face=face)) is None
    assert director.eligibility[2].reason == reason
    assert director.eligibility[3].eligible
    assert director.eligibility[5].reason == "Manual only"
    assert director.reason == "Timer expired. No eligible alternate."
    assert tick(director, clock, 1.1, observations()) is None
    decision = tick(director, clock, 1.4, observations())
    assert (decision.source, decision.kind) == (2, "timed")
    director.program_changed(2, decision)
    assert tick(director, clock, 1.9, observations()) is None
    assert not director.fallback


def test_framing_interrupts_variety_before_minimum_timed_shot():
    director, clock = fixture(interval_mode="fixed", fixed=1, min_shot=3)
    tick(director, clock, 0, observations())
    for at in (1, 2):
        assert tick(director, clock, at, observations()) is None
    variety = tick(director, clock, 3.05, observations())
    assert variety.kind == "timed"
    director.program_changed(2, variety)
    shots = observations()
    shots[2] = Shot(True, EDGE, FACE)
    for at in (3.1, 3.3):
        assert tick(director, clock, at, shots) is None
    fallback = tick(director, clock, 3.65, shots)
    assert (fallback.source, fallback.kind) == (3, "framing")


def test_timed_ranks_priority_then_quality_and_avoids_previous():
    director, clock = fixture(framing=False, interval_mode="fixed", fixed=1, manual_hold=0, avoid_repeat=True)
    shots = observations()
    shots[4] = Shot(True, PERSON, FACE)
    tick(director, clock, 0, shots)
    first = tick(director, clock, 1.05, shots)
    assert first.source == 2
    director.program_changed(2, first)
    director.program_changed(1)
    assert tick(director, clock, 2.1, shots).source == 4


def test_suggest_manual_hold_and_pending_suppress_decisions():
    director, clock = fixture(framing=False, interval_mode="fixed", fixed=1, manual_hold=2)
    tick(director, clock, 0, observations())
    clock.now = .3
    director.program_changed(3)
    assert tick(director, clock, 1.7, observations()) is None
    assert director.reason == "Manual Program hold"
    assert tick(director, clock, 2.35, observations(), pending=True) is None
    assert director.reason == "Waiting for switch confirmation"
    assert tick(director, clock, 2.45, observations()).source == 1


@pytest.mark.parametrize("fault", ["Capture is stale", "Detections are stale", "ATEM disconnected"])
def test_unhealthy_auto_requires_rearming(fault):
    director, clock = fixture()
    director.set_mode("auto")
    director.arm(None)
    assert director.tick(None, fault) is None
    assert not director.armed and director.fault == fault
    assert tick(director, clock, 1, observations()) is None
    assert director.fault == fault
    director.arm(None)
    assert director.armed and director.fault is None


def test_observation_dwell_cannot_accumulate_on_repeated_or_missing_samples():
    director, clock = fixture(eligible_dwell=.25, detection_stale=.5)
    sample = Detections(1, 0., 0., .001, 0, observations())
    director.tick(sample, None)
    clock.now = .4
    director.tick(sample, None)
    assert director.eligibility[2].reason == "Building eligibility"
    tick(director, clock, .65, observations())
    assert director.eligibility[2].reason == "Building eligibility"
    tick(director, clock, .95, observations())
    assert director.eligibility[2].eligible


def test_random_interval_and_reset_after_confirmed_change():
    director, clock = fixture(framing=False, interval_mode="random", random_min=20, random_max=40)
    assert 20 <= director.timer_ready_at <= 40
    assert tick(director, clock, 10, observations()) is None
    assert tick(director, clock, 40.5, observations()) is None  # Old evidence expired.
    decision = tick(director, clock, 40.8, observations())
    assert decision.kind == "timed"
    director.program_changed(2, decision)
    assert 20 <= director.timer_ready_at - clock() <= 40


def test_sermon_preset_keeps_rotating_between_two_eligible_alternates():
    director, clock = fixture(framing=False, interval_mode="fixed", fixed=1, wide_interval_multiplier=0)
    shots = observations()
    shots[1] = Shot(True)  # Preferred is unavailable in this rotation.
    shots[4] = Shot(True, PERSON, FACE)
    tick(director, clock, 0, shots)
    for now, expected in ((1.1, 2), (2.2, 4), (3.3, 2)):
        decision = tick(director, clock, now, shots)
        assert (decision.kind, decision.source) == ("timed", expected)
        director.program_changed(expected, decision)


def test_wide_timer_waits_longer_even_with_only_one_alternate():
    director, clock = fixture(framing=False, interval_mode="fixed", fixed=1)
    shots = observations()
    shots[1] = Shot(True)
    tick(director, clock, 0, shots)
    alternate = tick(director, clock, 1.05, shots)
    assert (alternate.kind, alternate.source) == ("timed", 2)
    director.program_changed(2, alternate)
    assert tick(director, clock, 2.1, shots) is None
    assert "Waiting for wide shot timer" in director.reason
    assert tick(director, clock, 2.95, shots) is None
    wide = tick(director, clock, 3.05, shots)
    assert (wide.kind, wide.source) == ("timed", 3)
    director.program_changed(3, wide)
    assert not director.fallback
    director.program_changed(2)
    for now in (4.05, 5.1):
        assert tick(director, clock, now, shots) is None
    assert tick(director, clock, 15.1, shots) is None  # Old observation dwell expired.
    assert tick(director, clock, 15.4, shots).source == 3


def test_preferred_gets_next_regular_sermon_cut():
    director, clock = fixture(framing=False, interval_mode="fixed", fixed=5)
    shots = observations()
    shots[4] = Shot(True, PERSON, FACE)
    tick(director, clock, 4.8, shots)
    alternate = tick(director, clock, 5.1, shots)
    assert alternate.source == 2
    director.program_changed(2, alternate)
    assert tick(director, clock, 5.4, shots) is None
    assert director.status()["next_candidate"]["source"] == 1
    tick(director, clock, 9.9, shots)
    decision = tick(director, clock, 10.2, shots)
    assert (decision.kind, decision.source) == ("timed", 1)


def test_sermon_wide_fallback_only_waits_for_regular_candidates_to_be_unavailable():
    director, clock = fixture(framing=False, interval_mode="fixed", fixed=1, wide_fallback_only=True)
    shots = observations()
    for at in (0, .3, 1.2, 2.2):
        tick(director, clock, at, shots)
    # Even after the regular wide cooldown, the eligible alternate wins.
    assert tick(director, clock, 3.1, shots).source == 2
    shots[2] = replace(shots[2], face=None)
    wide = tick(director, clock, 3.2, shots)
    assert (wide.kind, wide.source) == ("timed", 3)


def test_sermon_wide_fallback_only_can_cut_at_the_normal_interval():
    director, clock = fixture(framing=False, interval_mode="fixed", fixed=1, wide_fallback_only=True)
    shots = observations(alternate_face=None)
    tick(director, clock, 0, shots)
    assert tick(director, clock, .3, shots) is None
    assert director.status()["next_candidate"]["in"] == pytest.approx(.7)
    assert tick(director, clock, 1.05, shots).source == 3


def test_wide_protects_framing_before_its_sermon_timer():
    director, clock = fixture(interval_mode="fixed", fixed=30, wide_fallback_only=True)
    tick(director, clock, 0, observations())
    tick(director, clock, .3, observations(EDGE))
    fallback = tick(director, clock, .85, observations(EDGE))
    assert (fallback.kind, fallback.source) == ("framing", 3)


def test_next_candidate_counts_down_and_yields_to_framing():
    director, clock = fixture(interval_mode="fixed", fixed=5)
    tick(director, clock, 0, observations())
    assert tick(director, clock, .3, observations()) is None
    upcoming = director.status()["next_candidate"]
    assert (upcoming["source"], upcoming["kind"]) == (2, "timed")
    assert upcoming["in"] == pytest.approx(4.7)

    assert tick(director, clock, .5, observations(EDGE)) is None
    upcoming = director.status()["next_candidate"]
    assert (upcoming["source"], upcoming["kind"]) == (3, "framing")
    assert upcoming["in"] == pytest.approx(.5)
    director.set_mode("auto")
    assert director.status()["next_candidate"] is None


def test_next_candidate_uses_wide_cooldown_when_an_alternate_loses_eligibility():
    director, clock = fixture(framing=False, interval_mode="fixed", fixed=5)
    tick(director, clock, 0, observations())
    tick(director, clock, .3, observations())
    assert director.status()["next_candidate"]["source"] == 2
    assert tick(director, clock, .4, observations(alternate_face=None)) is None
    upcoming = director.status()["next_candidate"]
    assert upcoming["source"] == 3
    assert upcoming["in"] == pytest.approx(14.6)


def test_equal_priority_candidates_do_not_flip_on_framing_score_changes():
    director, clock = fixture(framing=False, interval_mode="fixed", fixed=10, wide_interval_multiplier=0)
    director.preset.cameras[1].priority = director.preset.cameras[3].priority
    shots = observations()
    shots[4] = Shot(True, replace(PERSON, score=.8), FACE)
    tick(director, clock, 0, shots)
    tick(director, clock, .3, shots)
    assert director.status()["next_candidate"]["source"] == 2
    shots[2] = Shot(True, replace(PERSON, score=.75), FACE)
    shots[4] = Shot(True, PERSON, FACE)
    tick(director, clock, .4, shots, pending=True, staging_preview=True)
    assert director.status()["next_candidate"]["source"] == 2
    tick(director, clock, .5, shots)
    assert director.status()["next_candidate"]["source"] == 2
    shots[2] = Shot(True, PERSON)
    tick(director, clock, .6, shots)
    assert director.status()["next_candidate"]["source"] == 4
