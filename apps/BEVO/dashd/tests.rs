//! What the driver sees for what the car sends: a cand snapshot or a trackside
//! value goes in, the JSON frame that the browser gets comes out.

use super::*;
use sensor_proto::proto::artemis::{
    Controls, DiagnosticsHigh, DiagnosticsLow, Dynamics, Pack, Thermal,
};
use serde_json::{json, Value};

/// The frontend tests render this same file, so a renamed key fails on one side.
const DRIVING_FRAME: &str = include_str!("testdata/driving_frame.json");

/// The car in Drive at 60 mph, pulling 45 kW, with no fault.
fn driving() -> ArtemisSensorData {
    // Slots that no CAN frame has filled yet hold 0.
    let mut cells_v = vec![0.0; 140];
    cells_v[..3].copy_from_slice(&[3.75, 3.5, 3.625]);
    let mut cells_temps = vec![0.0; 70];
    cells_temps[..3].copy_from_slice(&[41.0, 44.0, 38.0]);
    ArtemisSensorData {
        pack: Some(Pack {
            dc_bus_v: 450.0,
            dc_bus_current: 100.0,
            soc_estimate: 78.0,
            cells_v,
            cells_temps,
            hv_pack_v: 451.5,
            hv_c: 101.0,
            lv_batt_v: 25.5,
            lv_batt_c: 9.5,
            ..Default::default()
        }),
        thermal: Some(Thermal {
            motor_temp: 64.0,
            inverter_temp: 52.0,
            coolant_temp: 38.5,
            ..Default::default()
        }),
        controls: Some(Controls {
            motor_speed: 4215.0,
            brake_bias: 0.5,
            apps1_travel: 62.5,
            bpps1_travel: 1.5,
            brake_pressure_f: 12.0,
            brake_pressure_rall: 8.0,
            brake_pressure_rbll: 10.0,
            line_lock_enabled: true,
            event_mode: 4.0,
            net_energy: 4120.0,
            regen_energy: 615.0,
            ..Default::default()
        }),
        dynamics: Some(Dynamics {
            fl_wheel_speed: 71.0,
            fr_wheel_speed: 72.0,
            bl_wheel_speed: 73.0,
            br_wheel_speed: 74.0,
            ..Default::default()
        }),
        diagnostics_low: Some(healthy_low()),
        diagnostics_high: Some(healthy_high()),
        ..Default::default()
    }
}

fn healthy_low() -> DiagnosticsLow {
    DiagnosticsLow {
        shutdown_leg1: true,
        shutdown_leg2: true,
        shutdown_leg3: true,
        shutdown_leg4: true,
        ..Default::default()
    }
}

fn healthy_high() -> DiagnosticsHigh {
    DiagnosticsHigh {
        prndl_state: 1.0,
        shutdown_bspd_status: true,
        shutdown_emeter_status: true,
        pos_hv_contactor: true,
        neg_hv_contactor: true,
        ..Default::default()
    }
}

struct Dash {
    state: DashState,
    now: Instant,
}

impl Dash {
    fn new() -> Self {
        let now = Instant::now();
        Dash { state: DashState::new(now), now }
    }
    fn wait(&mut self, seconds: f64) -> &mut Self {
        self.now += Duration::from_secs_f64(seconds);
        self
    }
    fn car(&mut self, data: &ArtemisSensorData) -> &mut Self {
        self.state.on_sensor_data(data, self.now);
        self
    }
    fn trackside(&mut self, field: &str, value: f32) -> Option<String> {
        self.state.on_trackside_number(field, value, self.now)
    }
    fn frame(&self) -> Value {
        serde_json::to_value(self.state.dash_message(1, self.now)).unwrap()
    }
    /// Send `data` at 10 Hz for `seconds`.
    fn drive(&mut self, data: &ArtemisSensorData, seconds: f64) {
        for _ in 0..(seconds * 10.0).round() as u32 {
            self.wait(0.1).car(data);
        }
    }
}

fn assert_close(got: &Value, want: f64) {
    let got = got.as_f64().unwrap_or_else(|| panic!("{got} is not a number, want {want}"));
    assert!((got - want).abs() < 0.01, "got {got}, want {want}");
}

/// Compare two frames, with room for the last digit of a 32-bit float.
fn assert_same(got: &Value, want: &Value, path: &str) {
    match (got, want) {
        (Value::Object(g), Value::Object(w)) => {
            assert_eq!(g.keys().collect::<Vec<_>>(), w.keys().collect::<Vec<_>>(), "{path}");
            for (key, value) in w {
                assert_same(&g[key], value, &format!("{path}.{key}"));
            }
        }
        (Value::Number(g), Value::Number(w)) => {
            let (g, w) = (g.as_f64().unwrap(), w.as_f64().unwrap());
            assert!((g - w).abs() < 0.001, "{path}: got {g}, want {w}");
        }
        _ => assert_eq!(got, want, "{path}"),
    }
}

#[test]
fn the_browser_gets_every_car_value_under_its_own_name() {
    let mut dash = Dash::new();
    dash.car(&driving());
    dash.trackside("lapDelta", -0.42);
    dash.trackside("energyDelta", -12.0);
    dash.trackside("energyDeltaStatic", 7.0);
    dash.trackside("lapsRemaining", 8.0);
    dash.trackside("targetPower", 30.0);
    dash.trackside("lapCardMs", 4000.0);
    dash.trackside("lapBudgetWh", 225.0);
    assert_same(&dash.frame(), &serde_json::from_str(DRIVING_FRAME).unwrap(), "frame");
}

#[test]
fn nothing_is_shown_before_the_first_car_frame() {
    let mut dash = Dash::new();
    dash.wait(0.1);
    let frame = dash.frame();
    for (key, value) in frame["can"].as_object().unwrap() {
        assert!(value.is_null(), "{key} is {value} with no car data");
    }
}

#[test]
fn car_values_blank_when_the_can_reader_stops() {
    let mut dash = Dash::new();
    dash.car(&driving()).wait(2.9);
    assert_close(&dash.frame()["can"]["speed"], 60.0);
    dash.wait(0.2);
    assert!(dash.frame()["can"]["speed"].is_null());
    assert!(dash.frame()["can"]["shutdown"].is_null());
    dash.car(&driving());
    assert_close(&dash.frame()["can"]["speed"], 60.0);
}

#[test]
fn each_shutdown_fault_shows_in_its_own_place() {
    let place = |low: DiagnosticsLow, high: DiagnosticsHigh| -> Vec<usize> {
        let mut dash = Dash::new();
        dash.car(&ArtemisSensorData {
            diagnostics_low: Some(low),
            diagnostics_high: Some(high),
            ..driving()
        });
        let frame = dash.frame();
        let legs = frame["can"]["shutdown"].as_array().unwrap();
        assert_eq!(legs.len(), 10);
        (0..10).filter(|&i| legs[i] == json!(false)).collect()
    };
    let (low, high) = (healthy_low, healthy_high);
    assert!(place(low(), high()).is_empty());
    assert_eq!(place(DiagnosticsLow { shutdown_leg1: false, ..low() }, high()), [0]);
    assert_eq!(place(DiagnosticsLow { shutdown_leg2: false, ..low() }, high()), [1]);
    assert_eq!(place(DiagnosticsLow { shutdown_leg3: false, ..low() }, high()), [2]);
    assert_eq!(place(DiagnosticsLow { shutdown_leg4: false, ..low() }, high()), [3]);
    assert_eq!(place(DiagnosticsLow { bmb_comm_error: true, ..low() }, high()), [4]);
    assert_eq!(place(DiagnosticsLow { imd_gnd_isolation_error: true, ..low() }, high()), [5]);
    assert_eq!(place(low(), DiagnosticsHigh { shutdown_bspd_status: false, ..high() }), [6]);
    assert_eq!(place(low(), DiagnosticsHigh { shutdown_emeter_status: false, ..high() }), [7]);
    assert_eq!(place(DiagnosticsLow { temp_shutdown_1: true, ..low() }, high()), [8]);
    assert_eq!(place(DiagnosticsLow { temp_shutdown_2: true, ..low() }, high()), [9]);
}

#[test]
fn shutdown_items_with_no_data_do_not_read_as_ok() {
    let mut dash = Dash::new();
    dash.car(&ArtemisSensorData { diagnostics_high: None, ..driving() });
    let expected = json!([true, true, true, true, true, true, false, false, true, true]);
    assert_eq!(dash.frame()["can"]["shutdown"], expected);
}

#[test]
fn gear_is_park_drive_or_unknown() {
    for (wire, shown) in [(0.0, json!("P")), (1.0, json!("D")), (2.0, Value::Null)] {
        let mut dash = Dash::new();
        let diagnostics_high = Some(DiagnosticsHigh { prndl_state: wire, ..healthy_high() });
        dash.car(&ArtemisSensorData { diagnostics_high, ..driving() });
        assert_eq!(dash.frame()["can"]["prndl"], shown, "prndl_state {wire}");
    }
}

#[test]
fn cell_values_wait_for_a_real_cell() {
    let mut data = driving();
    let pack = data.pack.as_mut().unwrap();
    pack.cells_v = vec![0.0; 140];
    pack.cells_temps = vec![0.0; 70];
    let mut dash = Dash::new();
    dash.car(&data);
    for key in ["cellVMax", "cellVMin", "cellVSpread", "cellTempMax", "cellTempAvg", "cellTempMin", "temperature"] {
        assert!(dash.frame()["can"][key].is_null(), "{key}");
    }
}

#[test]
fn a_cell_below_zero_degrees_is_a_real_reading() {
    let mut data = driving();
    data.pack.as_mut().unwrap().cells_temps = vec![-4.0, 0.0, 2.0];
    let mut dash = Dash::new();
    dash.car(&data);
    let frame = dash.frame();
    assert_close(&frame["can"]["cellTempMin"], -4.0);
    assert_close(&frame["can"]["cellTempAvg"], -1.0);
    assert_close(&frame["can"]["cellTempMax"], 2.0);
}

fn at_power(kw: f32) -> ArtemisSensorData {
    let mut data = driving();
    let pack = data.pack.as_mut().unwrap();
    pack.dc_bus_v = 400.0;
    pack.dc_bus_current = kw * 1000.0 / 400.0;
    data
}

#[test]
fn lap_energy_is_power_times_time_and_regen_gives_it_back() {
    let mut dash = Dash::new();
    dash.trackside("targetPower", 18.0);
    dash.car(&at_power(36.0));
    dash.drive(&at_power(36.0), 10.0); // 36 kW for 10 s = 100 Wh
    assert_close(&dash.frame()["pacing"]["lapEnergyWh"], 100.0);
    assert_close(&dash.frame()["pacing"]["budgetDeltaWh"], 50.0);
    assert_close(&dash.frame()["pacing"]["lapElapsedS"], 10.0);
    dash.drive(&at_power(-18.0), 10.0); // 50 Wh back, while the budget grows by 50 Wh
    assert_close(&dash.frame()["pacing"]["lapEnergyWh"], 50.0);
    assert_close(&dash.frame()["pacing"]["budgetDeltaWh"], -50.0);
}

#[test]
fn a_gap_in_the_data_adds_half_a_second_of_energy_at_most() {
    let mut dash = Dash::new();
    dash.car(&at_power(36.0)).wait(60.0).car(&at_power(36.0));
    assert_close(&dash.frame()["pacing"]["lapEnergyWh"], 5.0);
}

#[test]
fn there_is_no_budget_delta_until_trackside_sets_a_power() {
    let mut dash = Dash::new();
    dash.car(&at_power(36.0));
    dash.drive(&at_power(36.0), 1.0);
    assert!(dash.frame()["pacing"]["budgetDeltaWh"].is_null());
}

// A start line across a straight that runs north. The gate is 40 m wide.
const GATE: [f64; 4] = [30.1400, -97.6302, 30.1400, -97.6298];

fn at_position(lat: f32, lon: f32) -> ArtemisSensorData {
    let mut data = at_power(36.0);
    data.dynamics = Some(Dynamics { gps: vec![lat, lon], ..Default::default() });
    data
}

#[test]
fn a_gps_lap_closes_when_the_car_drives_through_the_gate() {
    let mut dash = Dash::new();
    dash.state.sf_gate = Some(GATE);
    dash.trackside("targetPower", 18.0);
    dash.car(&at_position(30.1396, -97.6300));
    dash.drive(&at_position(30.1398, -97.6300), 9.9);
    assert_eq!(dash.frame()["mqtt"]["lapTrigger"], json!(0.0));
    dash.wait(0.1).car(&at_position(30.1402, -97.6300));

    let frame = dash.frame();
    assert_eq!(frame["mqtt"]["lapTrigger"], json!(1.0));
    assert_eq!(frame["pacing"]["lapNumber"], json!(2));
    assert_eq!(frame["pacing"]["lastLapNumber"], json!(1));
    assert_close(&frame["pacing"]["lastLapTimeS"], 10.0);
    assert_close(&frame["pacing"]["lastLapEnergyWh"], 100.0);
    for key in ["lapEnergyWh", "budgetDeltaWh", "lapElapsedS"] {
        assert_close(&frame["pacing"][key], 0.0);
    }
}

#[test]
fn a_car_that_does_not_cross_the_gate_gets_no_lap() {
    let laps = |path: &[(f32, f32)]| {
        let mut dash = Dash::new();
        dash.state.sf_gate = Some(GATE);
        for &(lat, lon) in path {
            dash.wait(0.1).car(&at_position(lat, lon));
        }
        dash.state.lap_count
    };
    let (before, after) = (30.1398, 30.1402);
    assert_eq!(laps(&[(before, -97.6300), (after, -97.6300)]), 1, "through the gate");
    assert_eq!(laps(&[(before, -97.6304), (after, -97.6304)]), 0, "past the west end");
    assert_eq!(laps(&[(before, -97.6296), (after, -97.6296)]), 0, "past the east end");
    assert_eq!(laps(&[(30.1396, -97.6300), (before, -97.6300)]), 0, "short of the line");
    assert_eq!(laps(&[(before, -97.6300), (before, -97.6301)]), 0, "along the line");
    // A lost fix reads 0, 0. The line from there to the car must not count.
    assert_eq!(laps(&[(before, -97.6300), (0.0, 0.0), (before, -97.6300)]), 0, "lost fix");
    assert_eq!(laps(&[(before, -97.6300), (0.0, 0.0), (after, -97.6300)]), 1, "fix back after the line");
}

/// A fix `east` and `north` metres from the middle of the gate.
fn at_metres(east: f64, north: f64) -> ArtemisSensorData {
    let lat = 30.14 + north / 111_195.0;
    let lon = -97.63 + east / (111_195.0 * 30.14_f64.to_radians().cos());
    at_position(lat as f32, lon as f32)
}

/// A dash with a loaded gate, 10 m wide, that saw the car 40 m before the line.
fn dash_at_a_10_m_gate() -> Dash {
    let mut dash = Dash::new();
    dash.state.sf_gate = Some([30.14, -97.630052, 30.14, -97.629948]);
    dash.car(&at_metres(0.0, -40.0));
    dash
}

#[test]
fn a_car_parked_on_the_line_gets_one_lap() {
    let mut dash = dash_at_a_10_m_gate();
    // The fixes of a parked car wander. In the logs from 17 and 18 October 2026,
    // a bad minute covers about 12 m, as here.
    let wander = [(0.5, 3.0), (-1.0, -2.0), (2.0, 6.0), (1.0, -6.0), (-3.0, 0.4), (0.0, -0.4)];
    for (east, north) in wander.into_iter().cycle().take(600) {
        dash.wait(0.1).car(&at_metres(east, north));
    }
    assert_eq!(dash.frame()["mqtt"]["lapTrigger"], json!(1.0));
}

#[test]
fn the_wait_on_the_line_is_not_in_the_next_lap() {
    let mut dash = dash_at_a_10_m_gate();
    for _ in 0..60 {
        dash.wait(1.0).car(&at_metres(0.0, 1.0));
        dash.wait(1.0).car(&at_metres(0.0, -1.0));
    }
    // The car leaves, takes 20 s to go round, and crosses the line again.
    dash.wait(0.1).car(&at_metres(0.0, 1.0));
    dash.drive(&at_metres(0.0, 60.0), 10.0);
    dash.drive(&at_metres(60.0, -60.0), 9.8);
    dash.wait(0.1).car(&at_metres(0.0, -1.0));
    dash.wait(0.1).car(&at_metres(0.0, 1.0));
    let frame = dash.frame();
    assert_eq!(frame["mqtt"]["lapTrigger"], json!(2.0));
    assert_close(&frame["pacing"]["lastLapTimeS"], 20.0);
    assert_close(&frame["pacing"]["lastLapEnergyWh"], 200.0); // 36 kW for 20 s
}

#[test]
fn a_gps_lap_counts_once_the_car_has_been_15_m_away() {
    let laps = |east: f64, north: f64| {
        let mut dash = dash_at_a_10_m_gate();
        // Over the line, away, and back over the line from the south.
        for (e, n) in [(0.0, -0.5), (0.0, 0.5), (east, north), (0.0, -0.5), (0.0, 0.5)] {
            dash.wait(0.1).car(&at_metres(e, n));
        }
        dash.state.lap_count
    };
    // The fixes are 32-bit, which moves them by up to 0.4 m.
    assert_eq!(laps(0.0, 14.5), 1, "14 m north");
    assert_eq!(laps(0.0, 16.5), 2, "16 m north");
    assert_eq!(laps(14.0, 0.5), 1, "14 m east");
    assert_eq!(laps(-16.0, 0.5), 2, "16 m west");
}

#[test]
fn every_skidpad_circle_is_a_lap() {
    let mut dash = dash_at_a_10_m_gate();
    // The middle of the FSAE skidpad lane is a circle of 18.25 m diameter. The
    // car goes north through the gate, twice round on the right, then twice on
    // the left, at 5 s for each circle.
    let radius = 18.25 / 2.0;
    let mut counts = Vec::new();
    for side in [1.0, 1.0, -1.0, -1.0] {
        for step in 0..50 {
            let angle = (step as f64 + 0.5) / 50.0 * std::f64::consts::TAU;
            let (east, north) = (side * radius * (1.0 - angle.cos()), radius * angle.sin());
            dash.wait(0.1).car(&at_metres(east, north));
        }
        counts.push(dash.state.lap_count);
    }
    dash.wait(0.1).car(&at_metres(0.0, 1.0));
    counts.push(dash.state.lap_count);
    // The first crossing closes the lap that started at boot.
    assert_eq!(counts, [1, 2, 3, 4, 5]);
}

#[test]
fn a_new_trackside_lap_shows_a_card_and_answers() {
    let mut dash = Dash::new();
    dash.car(&at_power(36.0));
    dash.drive(&at_power(36.0), 10.0);
    assert_eq!(dash.trackside("lapTrigger", 1.0).as_deref(), Some("1"));
    let frame = dash.frame();
    assert_eq!(frame["pacing"]["lastLapNumber"], json!(1));
    assert_close(&frame["pacing"]["lastLapEnergyWh"], 100.0);
    assert_close(&frame["pacing"]["lapEnergyWh"], 0.0);

    // The same number again is a repeat, not a lap.
    dash.wait(1.0);
    assert_eq!(dash.trackside("lapTrigger", 1.0), None);
    assert_close(&dash.frame()["pacing"]["lapElapsedS"], 1.0);
}

#[test]
fn a_jump_of_many_laps_sets_the_count_with_no_card() {
    let mut dash = Dash::new();
    dash.trackside("lapTrigger", 7.0);
    assert_eq!(dash.frame()["pacing"]["lapNumber"], json!(8));
    assert!(dash.frame()["pacing"]["lastLapNumber"].is_null());
}

#[test]
fn trackside_can_correct_the_lap_count_down_and_keeps_the_running_lap() {
    let mut dash = Dash::new();
    dash.trackside("lapTrigger", 7.0);
    dash.car(&at_power(36.0));
    dash.drive(&at_power(36.0), 10.0);
    assert_eq!(dash.trackside("lapCount", 6.0).as_deref(), Some("6"));
    let frame = dash.frame();
    assert_eq!(frame["mqtt"]["lapTrigger"], json!(6.0));
    assert!(frame["pacing"]["lastLapNumber"].is_null());
    assert_close(&frame["pacing"]["lapEnergyWh"], 100.0);
}

#[test]
fn a_lap_reset_starts_the_session_again() {
    let mut dash = Dash::new();
    dash.trackside("targetPower", 18.0);
    dash.car(&at_power(36.0));
    dash.trackside("lapTrigger", 1.0);
    dash.drive(&at_power(36.0), 10.0);
    dash.trackside("lapReset", 1.0);
    let frame = dash.frame();
    assert_eq!(frame["pacing"]["lapNumber"], json!(1));
    assert!(frame["pacing"]["lastLapNumber"].is_null());
    for key in ["lapEnergyWh", "budgetDeltaWh", "lapElapsedS"] {
        assert_close(&frame["pacing"][key], 0.0);
    }
    // The first lap of the new session gets its card.
    assert_eq!(dash.trackside("lapTrigger", 1.0).as_deref(), Some("1"));
}

#[test]
fn old_trackside_values_go_away_but_the_power_target_stays_marked_stale() {
    let mut dash = Dash::new();
    for field in ["lapDelta", "energyDelta", "energyDeltaStatic", "lapsRemaining", "lapCardMs"] {
        assert_eq!(dash.trackside(field, 3.0), None);
    }
    assert_eq!(dash.trackside("targetPower", 30.0).as_deref(), Some("30"));
    dash.wait(4.9);
    assert_eq!(dash.frame()["mqtt"]["lapDelta"], json!(3.0));
    assert_eq!(dash.frame()["mqtt"]["targetPowerStale"], json!(false));
    dash.wait(0.1);
    let mqtt = &dash.frame()["mqtt"];
    for field in ["lapDelta", "energyDelta", "energyDeltaStatic", "lapsRemaining"] {
        assert!(mqtt[field].is_null(), "{field}");
    }
    assert_eq!(mqtt["targetPower"], json!(30.0));
    assert_eq!(mqtt["targetPowerStale"], json!(true));
    assert_eq!(mqtt["lapCardMs"], json!(3.0));
}

#[test]
fn a_driver_message_stays_for_its_time() {
    let mut dash = Dash::new();
    let now = dash.now;
    let msg = json!({"text": "BOX NOW"});
    dash.state.on_driver_message(&json!({"at": 1, "durationS": 6, "msg": msg}), now);
    dash.wait(5.9);
    assert_eq!(dash.frame()["message"], msg);
    dash.wait(0.1);
    assert!(dash.frame().get("message").is_none());
}

#[test]
fn a_sticky_driver_message_stays_until_it_is_cleared() {
    let mut dash = Dash::new();
    let now = dash.now;
    let hold = json!({"text": "HOLD"});
    dash.state.on_driver_message(&json!({"durationS": 6, "msg": {"text": "PUSH"}}), now);
    dash.state.on_driver_message(&json!({"durationS": 0, "msg": hold}), now);
    dash.wait(3600.0);
    assert_eq!(dash.frame()["message"], hold);
    dash.state.on_driver_message(&json!({"clear": true}), dash.now);
    assert!(dash.frame().get("message").is_none());
}

#[test]
fn a_driver_message_with_a_huge_time_stays_and_the_dash_keeps_running() {
    // 1e19 s is a valid Duration that the clock cannot hold. 1e300 s is not a Duration.
    for huge in [1e19, 1e300] {
        let mut dash = Dash::new();
        let long = json!({"text": "HOLD"});
        dash.state.on_driver_message(&json!({"durationS": huge, "msg": long}), dash.now);
        dash.wait(3600.0);
        assert_eq!(dash.frame()["message"], long, "{huge} s");

        let next = json!({"text": "BOX NOW"});
        dash.state.on_driver_message(&json!({"durationS": 6, "msg": next}), dash.now);
        dash.wait(5.9);
        assert_eq!(dash.frame()["message"], next, "after {huge} s");
        dash.wait(0.1);
        assert!(dash.frame().get("message").is_none(), "after {huge} s");
    }
}

#[test]
fn a_driver_message_with_a_negative_time_stays_until_it_is_replaced() {
    let mut dash = Dash::new();
    let msg = json!({"text": "HOLD"});
    dash.state.on_driver_message(&json!({"durationS": -6, "msg": msg}), dash.now);
    dash.wait(3600.0);
    assert_eq!(dash.frame()["message"], msg);
}

#[test]
fn moving_the_shifter_ends_a_forced_screen() {
    let gear = |state| ArtemisSensorData {
        diagnostics_high: Some(DiagnosticsHigh { prndl_state: state, ..healthy_high() }),
        ..driving()
    };
    let mut dash = Dash::new();
    dash.car(&gear(0.0));
    dash.state.screen_override = Some("settings".into());
    dash.wait(0.1).car(&gear(0.0));
    assert_eq!(dash.frame()["screenOverride"], json!("settings"));
    dash.wait(0.1).car(&gear(1.0));
    assert!(dash.frame().get("screenOverride").is_none());
}

/// A stand-in for the trackside MQTT broker and for cand's transmit socket.
/// It speaks enough of MQTT 3.1.1 to run dashd's real subscriber loop.
struct Trackside {
    broker: std::net::TcpStream,
    cand_tx: std::os::unix::net::UnixListener,
    state: Arc<Mutex<DashState>>,
    folder: std::path::PathBuf,
}

impl Trackside {
    fn start() -> Self {
        let folder = std::path::PathBuf::from(std::env::var("TEST_TMPDIR").unwrap());
        let listener = TcpListener::bind("127.0.0.1:0").unwrap();
        // Unix socket paths have a length limit, so this one is not in TEST_TMPDIR.
        let socket = std::env::temp_dir().join(format!("dashd-test-{}.sock", std::process::id()));
        let _ = std::fs::remove_file(&socket);
        let cand_tx = std::os::unix::net::UnixListener::bind(&socket).unwrap();
        for (name, value) in [
            ("DASHD_MQTT_HOST", "127.0.0.1".into()),
            ("DASHD_MQTT_PORT", listener.local_addr().unwrap().port().to_string()),
            ("DASHD_CAND_TX_SOCKET", socket.display().to_string()),
            ("DASHD_SFGATE_PATH", folder.join("gate.json").display().to_string()),
            ("DASHD_LAYOUT_PATH", folder.join("new/layout.json").display().to_string()),
            ("DASHD_PARK_LAYOUT_PATH", folder.join("new/park.json").display().to_string()),
            ("DASHD_DRIVING_LAYOUT_PATH", folder.join("new/driving.json").display().to_string()),
        ] {
            std::env::set_var(name, value);
        }
        let state = Arc::new(Mutex::new(DashState::new(Instant::now())));
        let dashd = Arc::clone(&state);
        thread::spawn(move || mqtt_subscriber_loop(dashd));
        let (broker, _) = listener.accept().unwrap();
        broker.set_read_timeout(Some(Duration::from_secs(20))).unwrap();
        let mut trackside = Trackside { broker, cand_tx, state, folder };
        assert_eq!(trackside.read_packet().0 >> 4, 1, "CONNECT");
        trackside.broker.write_all(&[0x20, 2, 0, 0]).unwrap();
        let (kind, body) = trackside.read_packet();
        assert_eq!(kind >> 4, 8, "SUBSCRIBE");
        assert!(String::from_utf8_lossy(&body).contains("lhre/dash/#"));
        trackside.broker.write_all(&[0x90, 3, body[0], body[1], 0]).unwrap();
        trackside
    }

    fn read_packet(&mut self) -> (u8, Vec<u8>) {
        let mut byte = [0u8; 1];
        self.broker.read_exact(&mut byte).unwrap();
        let kind = byte[0];
        let (mut len, mut shift) = (0usize, 0);
        loop {
            self.broker.read_exact(&mut byte).unwrap();
            len |= ((byte[0] & 0x7f) as usize) << shift;
            shift += 7;
            if byte[0] & 0x80 == 0 {
                break;
            }
        }
        let mut body = vec![0; len];
        self.broker.read_exact(&mut body).unwrap();
        (kind, body)
    }

    fn publish(&mut self, field: &str, payload: &str) {
        let topic = format!("lhre/dash/{field}");
        let len = 2 + topic.len() + payload.len();
        let mut packet = vec![0x30, (len & 0x7f) as u8 | 0x80, (len >> 7) as u8];
        packet.extend((topic.len() as u16).to_be_bytes());
        packet.extend(topic.bytes());
        packet.extend(payload.bytes());
        self.broker.write_all(&packet).unwrap();
    }

    /// The next message from dashd: its topic, its payload and its retain flag.
    fn answer(&mut self) -> (String, String, bool) {
        let (kind, body) = self.read_packet();
        assert_eq!(kind >> 4, 3, "PUBLISH");
        let split = 2 + u16::from_be_bytes([body[0], body[1]]) as usize;
        let text = |bytes: &[u8]| String::from_utf8(bytes.to_vec()).unwrap();
        (text(&body[2..split]), text(&body[split..]), kind & 1 == 1)
    }

    fn frame(&self) -> Value {
        serde_json::to_value(self.state.lock().unwrap().dash_message(1, Instant::now())).unwrap()
    }

    /// dashd handles messages in order, so its answer to this one means that
    /// it is done with every message before it.
    fn settle(&mut self) {
        self.publish("targetPower", "33");
        assert_eq!(self.answer(), ("lhre/dash/ack/targetPower".into(), "33".into(), true));
    }
}

/// One test, because dashd takes its settings from the environment.
#[test]
fn trackside_messages_over_mqtt_reach_the_driver_and_the_car() {
    let mut trackside = Trackside::start();

    // Each layout goes to its own screen, comes back as an answer and is on
    // the disk for the next start.
    for (field, load) in [
        ("layout", load_layout as fn() -> Option<Value>),
        ("parkLayout", load_park_layout),
        ("drivingLayout", load_driving_layout),
    ] {
        let layout = json!({"name": field, "widgets": []});
        trackside.publish(field, &layout.to_string());
        let ack = format!("lhre/dash/ack/{field}");
        assert_eq!(trackside.answer(), (ack, layout.to_string(), true));
        assert_eq!(trackside.frame()[field], layout);
        assert_eq!(load(), Some(layout));
    }

    let gate = "[30.14,-97.6302,30.14,-97.6298]";
    trackside.state.lock().unwrap().last_gps = Some((30.0, -97.0));
    trackside.publish("sfGate", gate);
    assert_eq!(trackside.answer(), ("lhre/dash/ack/sfGate".into(), gate.into(), true));
    assert_eq!(trackside.state.lock().unwrap().sf_gate, Some(GATE));
    assert_eq!(trackside.state.lock().unwrap().last_gps, None, "an old fix can cross the new gate");
    assert_eq!(load_sf_gate(), Some(GATE));

    // The mode command becomes CAN frame 0x029 with the mode in byte 0.
    trackside.publish("eventMode", "4");
    let mut request = Vec::new();
    trackside.cand_tx.accept().unwrap().0.read_to_end(&mut request).unwrap();
    assert_eq!(request, [0x29, 0, 0, 0, 8, 4, 0, 0, 0, 0, 0, 0, 0]);
    assert_eq!(trackside.answer(), ("lhre/dash/ack/eventMode".into(), "4".into(), false));

    trackside.publish("screen", "settings");
    trackside.publish("message", r#"{"at":1,"durationS":0,"msg":{"text":"BOX NOW"}}"#);
    trackside.settle();
    assert_eq!(trackside.frame()["screenOverride"], json!("settings"));
    assert_eq!(trackside.frame()["message"], json!({"text": "BOX NOW"}));

    // Damaged messages, and dashd's own messages that the broker sends back,
    // change nothing. No answer arrives before the one that settle() reads.
    let before = trackside.frame();
    for (field, payload) in [
        ("layout", "{"), ("parkLayout", "{"), ("drivingLayout", "{"), ("sfGate", "[1,2]"),
        ("message", "{"), ("eventMode", "300"), ("lapDelta", "fast"), ("state", "9"),
        ("ack/lapCount", "9"), ("somethingNew", "9"),
    ] {
        trackside.publish(field, payload);
    }
    trackside.settle();
    let after = trackside.frame();
    for key in ["layout", "parkLayout", "drivingLayout", "message", "screenOverride"] {
        assert_eq!(after[key], before[key], "{key}");
    }
    assert!(after["mqtt"]["lapDelta"].is_null());
    assert_eq!(after["mqtt"]["lapTrigger"], json!(0.0));
    assert_eq!(trackside.state.lock().unwrap().sf_gate, Some(GATE));

    for release in ["auto", ""] {
        trackside.publish("screen", "park");
        trackside.publish("screen", release);
        trackside.settle();
        assert!(trackside.frame().get("screenOverride").is_none(), "{release:?}");
    }
    let _ = std::fs::remove_dir_all(trackside.folder.join("new"));
}
