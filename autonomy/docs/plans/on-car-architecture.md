# On-car architecture (target)

The stack as it should look on Orion for the April 2027 demo. Nothing to the
right of the CAN bus exists in software yet; the point of this page is to
have one picture to build toward. Hardware is the 8/2 decided order with the
September changes noted inline (donated LiDAR, the 9/27 brake decision, BEVO
as the only radio). Node names follow the Software Architecture page in
Notion — if this page and Notion disagree, Notion wins.

Solid boxes exist today (ours, or off-the-shelf drivers); where only part
exists, the label says what is planned. Dashed boxes are not written yet.

```mermaid
flowchart LR
    classDef planned stroke-dasharray: 6 4

    subgraph sensors["Sensors — mast and chassis"]
        lidar["Livox Mid-360 (donated, passed acceptance 10/4, provisional)<br>Ethernet, 10 Hz, 200 Hz IMU built in"]
        cam["Stereolabs ZED 2i<br>USB3"]
        gnss["LocusLock unit pair<br>RTK GNSS + moving-base heading<br>(second unit unverified)"]
    end

    subgraph jetson["Jetson AGX Orin 64 GB · ROS 2 Jazzy"]
        subgraph drivers["Drivers"]
            dlidar["livox_ros_driver2<br>points + IMU"]
            dcam["zed-ros2-wrapper"]
            dgnss["LocusLock ROS 2 driver"]:::planned
            dcan["ros2_socketcan"]
        end
        subgraph perception["Perception"]
            det["lidar_cone_detector"]
            cls["cone_color_classifier<br>sim: HSV debug image only (camera_color_classifier)"]:::planned
            fus["cone_fusion"]:::planned
        end
        est["lhr_state_estimation<br>EKF: IMU + wheel speeds today<br>GNSS + steer angle planned"]
        subgraph pnc["Planning & control"]
            tb["track_builder"]
            pp["pure_pursuit"]
            lon["longitudinal controller<br>speed → signed torque (drive / regen)"]:::planned
        end
        mm["mission_manager"]
        safe["safety_node<br>fault checks + ROS heartbeat today<br>CAN heartbeat + e-stop mapping planned"]
        vif["vehicle_interface<br>ROS ↔ CAN"]:::planned
        ops["rosbag2 logging · PPS/PTP time sync<br>autonomy status frames onto CAN"]:::planned
    end

    subgraph can["CAN"]
        steer["Kraken X60 steering motor<br>reduction being specced · CTRE Phoenix"]
        vcu["VCU<br>signed torque → inverter · rear regen is the service brake<br>wheel speeds · mode · watchdogs the Jetson heartbeat"]
        bevo["BEVO: Pi CM5 gateway<br>CAN in · 5G out · the car's only radio · on the team tailnet"]
    end

    cloud["Telemetry cloud<br>MQTT → Kafka → Grafana"]

    subgraph loop["Hardware safety loop — no software in the path"]
        res["Remote e-stop: phone or handheld<br>heartbeat over 5G (GF2000i if sponsored)"]
        wd["heartbeat watchdog on the BEVO board<br>hardware timer drops a GPIO"]:::planned
        relay["normally-energized relay chain"]
        valve["front line valve<br>opens when de-energized"]:::planned
        spring["spring-preloaded pedal<br>applies the front brakes"]:::planned
    end

    lidar --> dlidar --> det
    dlidar -- "IMU" --> est
    cam --> dcam --> cls
    det --> fus
    cls --> fus
    fus -- "/lhr/sensor/cones_detected<br>(classified)" --> tb
    gnss --> dgnss --> est
    dcan -- "wheel speeds, steer angle" --> est
    est -- "/lhr/vehicle/odom + TF" --> det
    est --> tb
    est --> pp
    tb -- "/lhr/track/centerline" --> pp
    pp --> lon
    mm -- "/lhr/mission/status" --> pp
    lon -- "/lhr/vehicle/cmd<br>steer · signed torque" --> vif
    safe -- "heartbeat, mode" --> vif
    mm -- "/lhr/mission/hold_brake" --> vif
    ops -- "status frames" --> vif
    vif <--> dcan
    dcan <--> steer
    dcan <--> vcu
    dcan --> bevo -- "cellular" --> cloud
    res -- "cellular" --> wd --> relay --> valve --> spring
    relay -- "torque enable" --> vcu
```

## What changes between sim and car

The upper stack — `track_builder`, `pure_pursuit`, `mission_manager` — is
the same code that laps in Gazebo today. Everything under the common topic
interface swaps (see the
[architecture comparison](../../ros2/README.md#architecture-comparison)):

| Sim today | On the car | Owner |
|-----------|------------|-------|
| Gazebo GPU LiDAR (VLP-16-style regular grid), optional vendor-pattern world caster, or `sensor_sim` cones | Livox Mid-360 through `livox_ros_driver2`, same `lidar_cone_detector`. The GPU retains main's grid; the caster replays imported scan directions against ideal surfaces. Neither establishes physical sensor accuracy | Perception (car), Sim & test infra (model) |
| ZED 2i opt-in (`enable_stereo_camera:=true`), HSV debug view only; cones are unlabeled, so `track_builder`'s color-aware Delaunay pairs on width alone | ZED 2i → `cone_color_classifier` → `cone_fusion`; color-aware Delaunay | Perception |
| Ground-truth `OdometryPublisher` by default; `estimator:=ekf` runs the EKF on IMU + rear wheel speeds, seeded from truth, and keeps truth for scoring | `lhr_state_estimation` EKF on the Mid-360 IMU (ZED IMU as backup) + LocusLock RTK position + wheel speeds + steer angle. Moving-base heading only if the second LocusLock unit works; otherwise the EKF derives heading from GNSS velocity and the IMU | State estimation |
| `pure_pursuit` publishes a speed; Gazebo sets wheel velocity directly | Longitudinal controller turns speed into one signed torque request: positive drives, negative is rear regen, which is the service brake. No friction brake in normal driving | Planning & control |
| `joint_cmd_adapter` → Gazebo joints | `vehicle_interface` → CAN: column angle to the steering motor and a signed torque request to the VCU; feedback back in. The emergency brake is not on CAN | Sim & test infra + ELC |
| `auto_go` timer | An explicit go command from the pit device over the same link as the heartbeat. Heartbeat presence is liveness only and never grants go. `safety_node` heartbeat that the VCU watchdogs | Lead + ELC |
| Foxglove and PlotJuggler on the dev box | BEVO relays autonomy status frames from CAN over 5G to the existing telemetry stack; point clouds stay in rosbag on the Jetson. The Pi is already on the team tailnet, so low-rate topics (cones, path, pose) can reach Foxglove on a pit laptop live through `foxglove_bridge` once the Jetson joins it; full-rate viewing (clouds, images) is over Ethernet with the car parked. There is no WiFi on the car | Telemetry + Sim & test infra |
| Default ROS domain, open to each computer on the network | Own ROS domain, and a read-only `foxglove_bridge`. [`car.launch.py`](../../ros2/src/lhr_jetson/README.md#the-car-stack) starts the stack in it | Sim & test infra |
| `map → base_link` only | `map → odom → base_link` plus sensor frames with measured extrinsics | State estimation |
| `use_sim_time` | PPS from GNSS into the LiDAR, PTP/chrony on the Jetson ([what the stack needs from them](../../ros2/README.md#what-the-stack-needs-from-the-time-sync)) | Sim & test infra |

Two things deliberately have no software in the loop: the remote emergency
stop and the fail-safe brake. There are two heartbeats, and each ends in
hardware:

- **Remote.** The pit crew's phone or handheld sends a heartbeat over 5G to
  BEVO, because that is the only radio on the car. A hardware timer on the
  BEVO board toggles a GPIO while heartbeats arrive and drops it when they
  stop; that GPIO sits in the normally-energized relay chain. The Pi's
  software can keep the chain alive and can never hold it open: a crashed
  daemon, a frozen kernel, a dead modem, or a lost cell all read as "brakes
  on". Only authenticated, fresh heartbeats count. Each phone has its own key
  in its Secure Enclave, and BEVO holds only the public keys, so a lost phone
  can be removed alone. Each heartbeat returns a random challenge from BEVO
  with a signature. The checker on BEVO drops anything unsigned, stale, or
  replayed before it can touch the GPIO, so a replayed packet cannot hold the
  chain closed. The [phone e-stop messages](phone-estop-protocol.md) page has
  the draft format, the latch and the key list. A planned page behind the
  team's GitHub sign-in decides who may pair a phone, and it is never in the
  live path. The timeout comes
  from measured link-gap statistics, not a guess; BEVO already streams, so
  log heartbeat gaps at the test site first.
- **Jetson.** `safety_node` publishes a heartbeat on CAN and the VCU
  watchdogs it, dropping torque enable when it stops. `safety_node` maps
  stack-side faults onto the same chain; it never replaces it.

Three signals, in priority order. The relay chain is hardware and wins over
everything. The remote heartbeat is liveness: its absence stops the car, its
presence permits nothing. Go is an explicit command from the pit device;
`mission_manager` moves READY → DRIVING only with go received and both
heartbeats alive, and the `mode` that `safety_node` sends to
`vehicle_interface` is that enable state, so a lost heartbeat clears it.
`mission_manager` does this today for the Jetson heartbeat, with
`require_safety_heartbeat`. After more than 0.25 s without a heartbeat, READY
goes back to OFF and DRIVING goes to EMERGENCY, which needs a reset and
[a new selection of the mission](../../ros2/src/lhr_mission_manager/README.md#select-a-mission-and-run-again)
([lost heartbeat](../../ros2/src/lhr_mission_manager/README.md#lost-safety-heartbeat)).
It does not read the remote heartbeat. It reads what the relay chain does, so a remote
stop ends the drive for each cause (below). A go counts only after 5 s in READY,
the car stands still for the
[first 3 s of DRIVING](../../ros2/src/lhr_control/README.md#the-first-3-s-of-driving),
and a car that stands still in DRIVING for 30 s goes to EMERGENCY
([go](../../ros2/src/lhr_mission_manager/README.md#go),
[standstill](../../ros2/src/lhr_mission_manager/README.md#standstill-in-driving)).

Power loss or a de-energized chain removes torque enable and opens the front
line valve, so the spring-preloaded pedal applies the front brakes.

`vehicle_interface` tells the stack about the chain, with two values that it gets from the
CAN bus of the car ([#429](https://github.com/LonghornRacingElectric/lhre/issues/429)):

| Topic | Value |
| --- | --- |
| `/lhr/vehicle/shutdown_closed` | `false` while a contact of the shutdown circuit is open. The contact that the stack opens itself does not count |
| `/lhr/vehicle/brake_applied` | `true` while the front brake pressure is above a limit. The limit is not chosen yet |

`mission_manager` counts a value that is older than 0.25 s as an open chain in DRIVING.
An open chain gives EMERGENCY, and the car drives again only after a reset and a new go, also
if the chain closes by itself. READY needs a closed chain and a brake that came on the last
time that the chain opened. So the stack starts first, and the crew closes the chain after
that ([the rules of the manager](../../ros2/src/lhr_mission_manager/README.md#the-shutdown-circuit-and-the-brake),
[#649](https://github.com/LonghornRacingElectric/lhre/issues/649)).

The stack also opens the chain at the end of a good run. The rules want a car in
FINISHED that its emergency brake holds (DO.1.1.1). `mission_manager` sends
`true` on `/lhr/mission/hold_brake` when the finished car stands still, and goes
to FINISHED after that. `vehicle_interface` must then open the chain, keep it
open until the state is OFF, and not report it as an emergency
([the finish](../../ros2/src/lhr_mission_manager/README.md#the-finish)). Which
output opens the chain is open
([#446](https://github.com/LonghornRacingElectric/lhre/issues/446),
[#660](https://github.com/LonghornRacingElectric/lhre/issues/660)). It must not
be the BEVO relay: that one is the remote stop, and it would read as an emergency.

## Open decisions this picture depends on

- The CAN message set between the Jetson and the VCU (commands, feedback,
  heartbeat) and the autonomy status frames BEVO relays — to be written as
  an ADR with ELC before the bench rig.
- The donated Mid-360 passed its acceptance checks provisionally on
  2026-10-04 ([results](../../testing/2026-10-04-mid360-acceptance/README.md)).
  Still open: the 60 minute endurance run and the connector check. If either
  fails, a used VLP-16 through `velodyne_driver` remains a fallback. Gazebo
  retains its VLP-16-style GPU grid; Mid-360 vendor-pattern casting is opt-in.
  The test also set two things this picture depends on: the
  LiDAR mount height and pitch decide the near-field blind zone, and
  perception has to stack about 0.5 to 0.7 s of frames to see a small cone
  at 10 m in daylight.
- Brakes, decided with DYN on 9/27: regen is the service brake, and the
  emergency brake is a spring preloading the pedal plus a front line valve
  that opens on power loss. Still open: the spring rate and where it reacts
  against the frame, the valve and its continuous-hold rating, what the VCU
  does with negative torque below about 5 km/h, and regen authority at high
  state of charge (the working answer is not to run near full charge).
  Numbers live in Autonomous Orion Requirements in the Notion wiki.
- Steering command semantics: column angle versus road-wheel angle, and the
  measured rack ratio. `autonomy.yml` is the home for the numbers. The
  reduction ratio reopened 9/27: the vehicle model shows about 19 N·m at the
  column against about 17 N·m peak at 2.5:1, so DYN is re-speccing it before
  the Kraken is ordered.
- The remote e-stop is the 5G heartbeat unless the GF2000i sponsorship
  lands. Telemetry owns the checker, the key list, and the challenges on
  BEVO; ELC owns the hardware timer and the GPIO into the relay chain; the
  timeout needs measured link data. The
  [message format](phone-estop-protocol.md) is a draft until telemetry and
  ELC review it.
- The LocusLock integration: ROS 2 driver, output rate, whether the pair
  gives heading directly (moving-base) or the EKF derives it, and whether
  the second unit works at all after ELC looks at it.

Related: [retrofit roadmap](retrofit-roadmap-2026-27.md) (dates),
[camera fusion](camera-fusion.md) (perception detail),
[`lhr_vehicle`](../../ros2/src/lhr_vehicle/README.md) (vehicle numbers).
