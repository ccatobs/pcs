"""The speed key of each field scan, named for its frame.

``constant_el_scan`` takes exactly one of ``onsky_velocity`` (deg/s on the sky)
and ``az_velocity`` (the mount's azimuth rate); ``pong_scan`` and ``daisy_scan``
take ``onsky_velocity``. Each builder passes the key to its planner unchanged,
and the planner converts a constant-elevation on-sky speed to the azimuth rate
``onsky_velocity / cos(elevation)``. ``velocity``, which named no frame, and
``az_velocity`` on a pong or daisy are refused before anything is planned.
The tests drive the real planners. ocs-free: imports ``trajectory.py`` only.
"""

import math
import warnings

import numpy as np
import pytest
from astropy.time import Time

from fyst_trajectories import get_fyst_site

from pcs.agents.acu_interface import trajectory as traj_mod
from pcs.agents.acu_interface.trajectory import (
    TCS_AZ_MAX_VELOCITY,
    TrajectoryValidationError,
    build_constant_el_payload,
    build_daisy_payload,
    build_pong_payload,
)

#: The night epoch of the constant-elevation tests (Sun at el -55 at FYST).
CE_EPOCH = Time("2026-06-15T02:00:00", scale="utc")

#: The epoch of the pong and daisy tests, at which their field is near el 45.
FIELD_EPOCH = Time("2026-06-15T13:00:00", scale="utc")

#: The field form's representative rising scan, without its speed.
CE_FIELD = dict(
    ra_center=80.0, dec_center=-40.0, width=3.0, height=3.0, rising=True, max_search_hours=24.0,
)

#: The window form's survey row, without its elevation and speed.
CE_WINDOW = dict(az_min=26.0, az_max=154.0, duration=1300.0, az_accel=0.8, timestep=0.2)

#: The representative pong and daisy, without their speed.
PONG = dict(ra_center=80.0, dec_center=-40.0, width=2.0, height=2.0, spacing=0.1, num_terms=4)
DAISY = dict(
    ra=80.0, dec=-40.0, radius=0.5, turn_radius=0.2, avoidance_radius=0.0,
    start_acceleration=0.5, duration=120.0,
)

#: Each field scan: its builder, the planner it calls, its parameters with a
#: speed under the key it takes, and the epoch it builds at.
CASES = {
    "ce_field": (build_constant_el_payload, "plan_constant_el_scan",
                 dict(CE_FIELD, elevation=50.0, az_velocity=0.5), CE_EPOCH),
    "ce_window": (build_constant_el_payload, "plan_constant_el_scan",
                  dict(CE_WINDOW, elevation=50.0, az_velocity=0.8), CE_EPOCH),
    "pong": (build_pong_payload, "plan_pong_scan", dict(PONG, onsky_velocity=0.5), FIELD_EPOCH),
    "daisy": (build_daisy_payload, "plan_daisy_scan", dict(DAISY, onsky_velocity=0.3),
              FIELD_EPOCH),
}

#: The elevation (deg) at which an on-sky speed (deg/s) is converted.
ONSKY_ELEVATION = 60.0
ONSKY_SPEED = 0.5

#: What a scan given a speed key it does not take is told to send instead.
CE_SPEED_USE = (
    "its speed is onsky_velocity, in deg/s on the sky, or az_velocity, the mount's "
    "azimuth rate in deg/s, which is what velocity was."
)
ONSKY_SPEED_USE = "its speed is onsky_velocity, in deg/s on the sky."


@pytest.fixture
def site():
    # Sun avoidance disabled, so the geometry alone decides each build.
    return get_fyst_site(sun_avoidance_enabled=False)


def _build(builder, params, epoch, site):
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        return builder(
            scan_params=params, current_az=200.0, current_el=60.0, site=site,
            now_unix=epoch.unix, max_dispatch_delay_sec=float("inf"),
        )


def _with_speed(params, key, value=0.5):
    """``params`` with its speed key replaced by ``key``."""
    speedless = {k: v for k, v in params.items() if k not in ("az_velocity", "onsky_velocity")}
    return dict(speedless, **{key: value})


@pytest.mark.parametrize(("case", "key", "use", "beside"), [
    pytest.param("ce_field", "velocity", CE_SPEED_USE, False, id="constant_el-velocity"),
    pytest.param("ce_field", "velocity", CE_SPEED_USE, True, id="constant_el-velocity-beside"),
    pytest.param("pong", "velocity", ONSKY_SPEED_USE, False, id="pong-velocity"),
    pytest.param("daisy", "velocity", ONSKY_SPEED_USE, False, id="daisy-velocity"),
    pytest.param("pong", "az_velocity", ONSKY_SPEED_USE, False, id="pong-az_velocity"),
    pytest.param("daisy", "az_velocity", ONSKY_SPEED_USE, False, id="daisy-az_velocity"),
])
def test_a_speed_key_the_scan_does_not_take_is_refused_before_planning(
    site, monkeypatch, case, key, use, beside
):
    """A speed key the scan does not take is refused, naming the key to send, before planning."""
    builder, planner, params, epoch = CASES[case]
    monkeypatch.setattr(traj_mod, planner, lambda *a, **k: pytest.fail(f"{planner} was called"))
    scan = builder.__name__.removeprefix("build_").removesuffix("_payload") + "_scan"
    given = dict(params, **{key: 0.5}) if beside else _with_speed(params, key)
    with pytest.raises(ValueError) as info:
        _build(builder, given, epoch, site)
    assert str(info.value) == f"{scan} does not take {key}, got 0.5: {use}"


@pytest.mark.parametrize("case", ["pong", "daisy"])
def test_a_pong_or_daisy_without_onsky_velocity_is_a_missing_key(site, case):
    builder, _, params, epoch = CASES[case]
    speedless = {k: v for k, v in params.items() if k != "onsky_velocity"}
    with pytest.raises(KeyError, match="onsky_velocity"):
        _build(builder, speedless, epoch, site)


@pytest.mark.parametrize("case", ["ce_field", "ce_window"])
@pytest.mark.parametrize(("speeds", "given"), [
    ({}, "neither was given"),
    ({"onsky_velocity": 0.5, "az_velocity": 0.5}, "both were given"),
])
def test_a_constant_elevation_scan_needs_exactly_one_speed_key(site, case, speeds, given):
    builder, _, params, epoch = CASES[case]
    speedless = {k: v for k, v in params.items() if k != "az_velocity"}
    with pytest.raises(ValueError, match=given):
        _build(builder, dict(speedless, **speeds), epoch, site)


@pytest.mark.parametrize("case", ["ce_field", "ce_window"])
def test_an_onsky_speed_builds_the_payload_of_its_azimuth_rate(site, case):
    """``onsky_velocity=s`` posts the body of ``az_velocity=s / cos(elevation)``, peaking there."""
    builder, _, params, epoch = CASES[case]
    geometry = dict(params, elevation=ONSKY_ELEVATION)
    rate = ONSKY_SPEED / math.cos(math.radians(ONSKY_ELEVATION))
    onsky = _build(builder, _with_speed(geometry, "onsky_velocity", ONSKY_SPEED), epoch, site)
    assert onsky == _build(builder, _with_speed(geometry, "az_velocity", rate), epoch, site)
    peak = np.abs([point[3] for point in onsky["payload"]["points"]]).max()
    assert peak == pytest.approx(rate, abs=1e-6)


def test_an_onsky_speed_converted_past_the_go_tcs_azimuth_ceiling_is_refused(site):
    builder, _, params, epoch = CASES["ce_window"]
    elevation = 75.0
    onsky = 1.0
    assert onsky / math.cos(math.radians(elevation)) > TCS_AZ_MAX_VELOCITY
    limit = rf"azimuth velocity \([\d.]+ deg/s\) exceeds limit \({TCS_AZ_MAX_VELOCITY:.2f} deg/s\)"
    with pytest.raises(TrajectoryValidationError, match=limit):
        _build(
            builder, _with_speed(dict(params, elevation=elevation), "onsky_velocity", onsky),
            epoch, site,
        )
