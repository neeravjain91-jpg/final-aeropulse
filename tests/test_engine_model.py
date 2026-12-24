import math

from app.engine_model import EngineInputs, ReducedOrderPistonEngine


def test_throttle_increases_load_and_thermal_output():
    model = ReducedOrderPistonEngine()
    low = model.predict(EngineInputs(throttle=0.35))
    high = model.predict(EngineInputs(throttle=0.80))
    assert high["Load"] > low["Load"]
    assert high["Fuel_Flow"] > low["Fuel_Flow"]
    assert high["EGT2"] > low["EGT2"]
    assert high["CHT"] > low["CHT"]


def test_rpm_increases_mechanical_and_combustion_response():
    model = ReducedOrderPistonEngine()
    low = model.predict(EngineInputs(rpm=2200, throttle=0.60))
    high = model.predict(EngineInputs(rpm=3600, throttle=0.60))
    assert high["Fuel_Flow"] > low["Fuel_Flow"]
    assert high["Vibration"] > low["Vibration"]
    assert high["EGT2"] > low["EGT2"]


def test_altitude_reduces_air_density_and_changes_map_response():
    model = ReducedOrderPistonEngine()
    sea = model.predict(EngineInputs(altitude_ft=0))
    high = model.predict(EngineInputs(altitude_ft=25000))
    assert high["Air_Density_Ratio"] < sea["Air_Density_Ratio"]
    assert high["MAP_Injector"] < sea["MAP_Injector"]
    assert high["Fuel_Flow"] > sea["Fuel_Flow"]


def test_hot_weather_increases_thermal_loading():
    model = ReducedOrderPistonEngine()
    normal = model.predict(EngineInputs(ambient_c=25))
    hot = model.predict(EngineInputs(ambient_c=45))
    assert hot["EGT2"] > normal["EGT2"]
    assert hot["CHT"] > normal["CHT"]
    assert hot["Oil_Temp"] > normal["Oil_Temp"]


def test_explicit_load_increases_engine_stress():
    model = ReducedOrderPistonEngine()
    low = model.predict(EngineInputs(load=0.30))
    high = model.predict(EngineInputs(load=0.90))
    assert high["Fuel_Flow"] > low["Fuel_Flow"]
    assert high["CHT"] > low["CHT"]
    assert high["Vibration"] > low["Vibration"]


def test_outputs_are_finite_and_bounded_under_extreme_inputs():
    model = ReducedOrderPistonEngine()
    for inputs in [
        EngineInputs(rpm=1200, throttle=0, altitude_ft=0, ambient_c=-40),
        EngineInputs(rpm=4000, throttle=1, altitude_ft=40000, ambient_c=60),
    ]:
        output = model.predict(inputs)
        assert all(math.isfinite(float(value)) for value in output.values())
        assert 0.18 <= output["Air_Density_Ratio"] <= 1.15
        assert 0.19 <= output["Efficiency"] <= 0.78
        assert 35.0 <= output["Oil_Pressure"] <= 95.0


def test_stable_inputs_are_deterministic():
    model = ReducedOrderPistonEngine()
    inputs = EngineInputs(rpm=3000, throttle=0.60, altitude_ft=3000, ambient_c=25)
    first = model.predict(inputs)
    second = model.predict(inputs)
    assert first == second


def test_isa_atmosphere_troposphere_and_stratosphere_continuity():
    """Verify piecewise 2-layer ISA model: continuity at tropopause and physical stratosphere decay."""
    eng = ReducedOrderPistonEngine()

    # 1. Standard Sea Level (15 C)
    t_sl, p_sl, sigma_sl = eng._isa_atmosphere(0.0, 15.0)
    assert math.isclose(t_sl, 288.15, rel_tol=1e-3)
    assert math.isclose(p_sl, 101.325, rel_tol=1e-3)
    assert math.isclose(sigma_sl, 1.0, rel_tol=1e-2)

    # 2. Mid Troposphere (10,000 ft)
    t_10k, p_10k, sigma_10k = eng._isa_atmosphere(10000.0, 15.0)
    assert 267.0 <= t_10k <= 270.0
    assert 68.0 <= p_10k <= 71.0
    assert 0.70 <= sigma_10k <= 0.76

    # 3. Continuity across Tropopause (36,089 ft / 11,000 m)
    _, p_just_below, _ = eng._isa_atmosphere(36080.0, 15.0)
    _, p_just_above, _ = eng._isa_atmosphere(36100.0, 15.0)
    assert abs(p_just_below - p_just_above) < 0.1

    # 4. Stratosphere Isothermal Layer (45,000 ft)
    t_45k, p_45k, sigma_45k = eng._isa_atmosphere(45000.0, 15.0)
    t_tropopause, _, _ = eng._isa_atmosphere(36089.0, 15.0)
    assert math.isclose(t_45k, t_tropopause, rel_tol=1e-3)
    assert 13.5 <= p_45k <= 16.0
    assert 0.17 <= sigma_45k <= 0.22


def test_multi_cycle_thermodynamics_numerical_bounds():
    """Verify numerical thermodynamic outputs for certified and proxy engine profiles."""
    from app.engine_config import EngineConfig

    # Rotax 914 (Otto spark ignition)
    m_rotax = ReducedOrderPistonEngine(EngineConfig.rotax_914())
    st_rotax = m_rotax.estimate_state(EngineInputs(rpm=5500.0, throttle=0.85, altitude_ft=5000.0))
    assert 0.26 <= st_rotax.thermal_efficiency <= 0.38
    assert st_rotax.brake_power_kw > 50.0

    # Inline-4 AeroDiesel (Diesel compression ignition)
    m_diesel = ReducedOrderPistonEngine(EngineConfig.inline4_diesel())
    st_diesel = m_diesel.estimate_state(EngineInputs(rpm=2800.0, throttle=0.85, altitude_ft=5000.0))
    assert 0.34 <= st_diesel.thermal_efficiency <= 0.46
    assert st_diesel.thermal_efficiency > st_rotax.thermal_efficiency
    assert st_diesel.bsfc_g_kwh < st_rotax.bsfc_g_kwh

    # Wankel Rotary (low vibration, compact displacement)
    m_rotary = ReducedOrderPistonEngine(EngineConfig.rotary_wankel())
    pred_rotary = m_rotary.predict(EngineInputs(rpm=6000.0, throttle=0.70))
    pred_rotax = m_rotax.predict(EngineInputs(rpm=5500.0, throttle=0.70))
    assert pred_rotary["Vibration"] < pred_rotax["Vibration"]

    # 2-Stroke Twin (higher specific vibration)
    m_2s = ReducedOrderPistonEngine(EngineConfig.two_stroke_twin())
    pred_2s = m_2s.predict(EngineInputs(rpm=6500.0, throttle=0.70))
    assert pred_2s["Vibration"] > pred_rotary["Vibration"]
