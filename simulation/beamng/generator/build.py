import json
import math
import sys
from dataclasses import dataclass, field

import numpy as np

from beamng.generator import aero, crash, frame, tire
from beamng.generator.kinematics import Corner, dihedral, unit
from beamng.generator.model import CORNERS, GRAVITY, corner_point, load_car, mirror, tire_file, to_beamng
from beamng.paths import BEAMNG, SIMULATION, VEHICLE

VCU_FILE = BEAMNG / "generator" / "data" / "orion_vcu.json"
SHELL_FILE = BEAMNG / "generator" / "data" / "orion_shell.json"
MESH_SPEC = BEAMNG / "mesh" / "meshes.json"
# Only the frame nodes carry the body meshes. The pickups move on their tabs, and a mesh mapped to them
# bends: the rear wing ribs came through its skins.
CHASSIS_GROUP = "lhr_orion_chassis"

OMEGA_MAX = 3500.0
# The highest natural frequency of the whole model. The model at commit d61b4e61 rang at 3539 rad/s and passed
# the wheelspin runs. Both chassis variants rang at 3849 rad/s and exploded on spawn.
OMEGA_STRUCT = 3540.0
STRUCT_ZETA = 0.05
REF_WEIGHT = 0.5
# At 0.5 kg on the eye point, the frame variant's payload box was 19 mm wide. 0.25 kg keeps it at 21 mm.
CAMERA_WEIGHT = 0.25
# The camera beams. Their damping keeps the light camera node at a fifth of m / dt, inside the explicit step.
CAMERA_BEAM_SPRING = 20000.0
CAMERA_DAMP_STEP_RATIO = 0.2
CAMERA_MOUNTS = 6
# Light frame nodes have no spring or damping room left, so the camera rides only on nodes this heavy.
CAMERA_MOUNT_MIN_KG = 1.0
# The hub, the disc and the bearings sit on the axle nodes. The rear keeps the round 2 masses: see UPRIGHT_SHARE.
AXLE_NODE_WEIGHT = {"front": 0.65, "rear": 0.5}
NUM_RAYS = 16
TIRE_NODE_WEIGHT = 0.1
# At 0.03 kg the car exploded under full-throttle wheelspin on smallgrid, 2 of 2 runs.
HUB_NODE_WEIGHT = 0.055
AXLE_HALF_SPAN = 0.09
# The back node ub carries the brake reaction, and it stands for the caliper. A locked wheel's brake spring pulls on
# it with brakeTorque * brakeSpring / UPRIGHT_ARM^2 N/m. At 70 mm and a brake spring of 100 that was 3.4 times the
# front ub's whole budget. The node rang, and after a front lock the brake torque chattered about zero. 100 mm is
# about the caliper radius and inside the upright: its ball joints are 94 to 124 mm from the wheel centre. At the
# front it costs 0.7 mdeg/(N m) of steer compliance. See the README, "The front lock: the fix". At the rear the
# longer arm keeps the rear steer compliance at 22.7 mdeg/(N m) with REAR_UPRIGHT_RATE_SCALE. With 70 mm it was 23.8.
UPRIGHT_ARM = {"front": 0.10, "rear": 0.10}
# The rear upright's rate split for a stiffer toe, from toe_alloc.py on the core chassis: each factor scales the rate
# that the budget gives a beam between two rear upright, link or inner pickup nodes. Each node stays inside its
# budget. The wishbone legs and the toe link to the chassis take the headroom of the inner pickups. See the README,
# "Rear toe compliance".
REAR_UPRIGHT_RATE_SCALE = {
    ("ax1", "ax2"): 0.31, ("ax1", "lo"): 0.93, ("ax1", "to"): 2.03, ("ax1", "ub"): 0.31, ("ax1", "uo"): 2.02,
    ("ax2", "lo"): 1.12, ("ax2", "to"): 0.31, ("ax2", "ub"): 2.45, ("ax2", "uo"): 1.15, ("lai", "lo"): 2.18,
    ("lfi", "lo"): 1.07, ("lo", "to"): 0.85, ("lo", "ub"): 0.63, ("lo", "uo"): 0.3, ("to", "tri"): 2.29,
    ("to", "ub"): 0.31, ("to", "uo"): 0.3, ("uai", "uo"): 2.21, ("ub", "uo"): 0.59, ("ufi", "uo"): 0.43,
}
# Each wishbone pivots about the line through its two inner pickups. Besides its links to the pickups, each ball
# joint has links to two points on that line, PIVOT_SPAN m ahead of and behind its foot on the line. A ball joint
# keeps its distance to every point on the line, so the kinematics do not change. The pickups lie only 80 to
# 100 mm from the foot, so the pickup links alone held the ball joint fore and aft at about 110 to 150 kN/m.
# Under full braking that let the upright pitch 30 to 40 deg in the game. With the pivot links it is 5 to 7
# times stiffer.
PIVOT_SPAN = 0.3
USE_PIVOTS = True
# The bodywork collision shell: light boxes on the frame nodes, from generator/data/orion_shell.json. Cones and
# other cars hit its triangles. It carries no aero, and its nodes do not touch the ground.
SHELL_PREFIX = "sh_"
SHELL_NODE_WEIGHT = 0.005
SHELL_MOUNTS = 3
# Only the core chassis has the shell. The frame variant's payload box is 21 mm wide on each side of its CG, and the
# shell's 0.24 kg out at the wing tips needs more lateral inertia than that.
SHELL_CHASSIS = ("core",)
# The shell nodes ring at this frequency on their own beams, well below OMEGA_STRUCT, so that the shell takes no
# share of the frequency cap. A cone that hits the shell at 10 m/s pushes it in by a few cm.
SHELL_OMEGA = 2400.0
# As for the structure: each beam gets 5% of critical damping, so a corner node with 10 beams gets about 15%.
SHELL_ZETA = 0.05
# Dampers about each kingpin. They stand in for the damping of the rack, the column and the driver's hands, which
# the game's beams do not have. A torsion bar from the tie-rod inner pickup across the kingpin to each upright node
# in KINGPIN_ARMS carries part of it. The explicit step limits each share: a bar may add at most
# KINGPIN_DAMP_STEP_RATIO * m / dt of damping at its arm node, so every arm node gets the same ratio.
KINGPIN_ARMS = ("ax1", "ax2", "to", "ub")
KINGPIN_DAMP_STEP_RATIO = {"front": 0.4, "rear": 0.4}
# A spring in N m/rad on each rear kingpin bar to the outer axle node. It stiffens the rear toe, which the beams alone
# cannot do because every rear upright node is at 90% to 100% of its budget. With it the rear toe moves 0.125 deg per
# kN of drive force, inside the team's estimate of 0.1 to 0.15 deg/kN (see the README, "Rear toe compliance").
REAR_TOE_BAR_RATE = 2354.0
REAR_TOE_BAR_ARM = "ax1"
# BobLib's clutch holds preload + fraction * |T_in| / 2, the game's LSD preload + lsdLockCoef * |T_in|.
LSD_LOCK_SCALE = 0.5
# 1 keeps the preload. The isolation runs set it and LSD_LOCK_SCALE to 0 for an open differential.
LSD_PRELOAD_SCALE = 1.0
# Orion's differential is a Drexler FS2017 adjustable clutch-pack LSD. These values replace the vehicle.yml preload
# and lock fractions, which have no source. Vehicle modeling owns vehicle.yml, so the override lives here. The ramps
# are in option 1: 40 deg on drive, 50 deg on coast and regen (Anshul Kanaparthi, 2026-12-13). Drexler's table gives
# the locking value S = (T_high - T_low) / T_in: 0.60 at 40 deg, 0.42 at 50 deg. S is BobLib's lockingFraction. The
# 16.5 N m preload is the 2026-12-08 value (Ava Barnhart), read as the breakaway torque of one wheel with the other
# held. See the README, "Drexler differential". An empty dict uses vehicle.yml again.
LSD_OVERRIDE = {"diff_T_preload": 16.5, "diff_lockFractionAccel": 0.60, "diff_lockFractionDecel": 0.42}
USE_VCU_PEDAL = True
PHYSICS_DT = 0.0005
# The pivot points are light chassis nodes. Each hangs on its nearer pickup and PIVOT_MOUNTS carrier nodes. More
# mass, more mounts or ties to all four pickups took budget from the core and pickup beams and cut the torsion.
PIVOT_WEIGHT = 0.2
PIVOT_MOUNTS = 3
WISHBONES = (("u", ("ufi", "uai"), "uo"), ("l", ("lfi", "lai"), "lo"))
PIVOT_NAMES = tuple(f"{arm}{tag}" for arm, _, _ in WISHBONES for tag in ("fv", "av"))
# At the front, most of the upright and caliper mass sits on the steering arm and the back node, where the
# steer path needs a stiffer budget. The same split at the rear made the rear toe move 1.1 deg per kN of side
# force instead of 0.71, and the car spun under full throttle on a straight in 4 of 4 runs.
# Mass moved from the sprung body into each upright. More upright mass gives the upright beams and the steering
# dampers more of the explicit-step budget. The unsprung mass then reads higher than vehicle.yml by this much.
UPRIGHT_EXTRA_KG = {"front": 0.0, "rear": 0.0}
UPRIGHT_SHARE = {"front": {"uo": 0.15, "lo": 0.20, "to": 0.45, "ub": 0.20},
                 "rear": {"uo": 0.25, "lo": 0.25, "to": 0.25, "ub": 0.25}}
ARB_LEVER_X = 0.25
ARB_INSET_Y = 0.15
# The default of the tuning menu's front anti-roll bar scale (jbeam_doc.FRONT_ARB_VARIABLE).
FRONT_ARB_SCALE = 1.0
WHEEL_TRAVEL = 0.045
BUMP_STOP_FACTOR = 10.0
# A rack has end stops. Without one, a front wheel pushed past the lock reached the point where the steering arm
# and the tie rod line up, and turned round. The stop is a bounded beam from the tie-rod end to the lower rear
# inner pickup. Its length changes 0.8 to 0.9 mm per deg at the locks, the most of any upright and pickup pair.
STEER_STOP_NODES = ("to", "lai")
# Past its peak the tire pushes the outer front wheel up to about 2.4 deg past the lock. With the stop 0.5 deg past
# the lock, the wheel then bounced between the stop and the tie rod at 28 Hz in every full-lock replay window. At
# 1.5 deg it still bounced in 2 of 5, and at 2.0 deg in 1 of 5 on two of three machines. The free range comes from
# the upright turned about its kingpin at ride height, but wheel travel moves the stop about 1.1 deg per 10 mm.
# Gray chose 3.0 deg on 2026-12-12. The tests hold the margin at 3.0 deg or less.
STEER_STOP_MARGIN_DEG = 3.0
STEER_STOP_SPRING = 2.0e6
# The stop's spring builds up over this length in m. Stock cars use 0.01 to 0.05 m on suspension stops, but at
# 0.85 mm per deg a 10 mm zone let the wheel turn 12 deg into the stop before it held.
STEER_STOP_ZONE = 0.001
# Frame nodes closer than this merge into one. It joins the bend pieces of the hoops.
FRAME_MERGE = 0.05
# A joint between two tubes that meet at less than this angle gets a beam across it.
FRAME_JOINT_DEG = 150.0
# Two ways to carry the sprung mass at a 2000 Hz physics step:
# - "frame": the tubes of the frame graph carry the load. Each frame node holds its tube mass times
#   frame_mass_scale, and at least frame_node_min. The frame is wider than the mass inside it, so the sprung
#   roll inertia caps that scale, and the stability budget caps the torsional stiffness near 60 kN m/rad.
# - "core": 8 heavy payload nodes form a stiff core, and the pickups mount on it, as in the old box model.
#   The meshes and the wing loads go on the core too. The frame nodes hang on it and carry no load. Light frame
#   nodes leave the inertia to a wide core: at 0.5 kg each the core gave 155 kN m/rad, at 0.1 kg 193 kN m/rad.
# budget_passes: how often the budget hands unused rate back to heavy nodes. The core variant exploded on
# spawn with the hand-back, at a top frequency of 3540 rad/s, so it keeps the single pass of the old box model.
# Both variants gave the same transient response against BobSim, within the spread between runs. The core is
# the default: its steady-state understeer and its torsion are closer, and the frame variant went unstable under
# full braking from 37 m/s.
CHASSIS_VARIANTS = {
    "frame": {"pickup_weight": 1.0, "frame_mass_scale": 2.0, "frame_node_min": 0.5, "budget_passes": 60},
    "core": {"pickup_weight": 1.5, "frame_mass_scale": 0.0, "frame_node_min": 0.1, "budget_passes": 0},
}
CHASSIS = "core"
# Scale on the .tir peak friction, on top of its LMUY. 1.0 is the .tir file as it is, the grip at which the BobSim
# comparison runs (no BobSim config scales LMUY or LMUX).
GRIP_SCALE = 1.0
# The peak lateral friction of a surface at the nominal wheel load. A grip scale fits only the tire that it was set
# for, so the configs take their scale from tire.grip_scale. The team's road friction comes from the front-ackermann
# study (simulation/studies/front-ackermann/study.yml) and is unreviewed.
ROAD_FRICTION = 1.50
# The friction of the Drive day 12/08 config. It is an estimate of that day's track from the 12/08 replay, not a
# measurement. With the rear tires' sliding friction at 1.4 times their peak, it gives the fewest spins and the most
# held slides, and less grip spins more (see the README, "Rear sliding friction").
DRIVE_DAY_1208_FRICTION = 1.08
# The rear tires' sliding friction over their peak friction. The ground's sliding friction is 0.70 against 0.98 static,
# so past the peak a sliding tire lost up to 12% of its force, and the rear spun where the car held a slide. 1.4 cancels
# that drop at the rear. It is a deliberate compromise, not a tire measurement (see the README, "Rear sliding
# friction"). The front tires keep the drop.
REAR_SLIDING_FRICTION_SCALE = 1.4
# The motor's constant friction, in N m at the motor.
MOTOR_FRICTION_NM = 0.5
# The constant friction of each rear halfshaft, in N m.
HALFSHAFT_FRICTION_NM = 0.2
# The drag at each of the four wheel hubs, in N m. It stands in for the drag that the car loses coasting besides aero
# and the driveline: rolling resistance, brake pad drag and the bearings. On 2026-12-08 (session 93, GoPro GPS and
# accelerometer, telemetry torque request 0 and no brake) the car lost 0.70-0.80 m/s^2 in a straight line at 7-10 m/s
# with no regeneration. BeamNG coast-downs of the Drive day 12/08 config gave 0.42 m/s^2 at 8.4 m/s with no hub drag
# and 0.71 m/s^2 at 7.8 m/s with this value. The same drag as a 6.0 N m motor friction held back the spinning rear
# axle: the rear no longer broke away at 0.6 throttle, and the replay's rear wheelspin fell from 0.71 to 0.39. On four
# hubs, the rear axle carries only half of it.
HUB_DRAG_NM = 4.55
CORE_MOUNTS = 8
TAB_MOUNTS = 4
# vehicle.yml sets only the brake bias. BobSim then takes the brake torque from BobLib's VCURecord default,
# mechanicalBrakeTorqueLimit, for both axles together.
BRAKE_TORQUE_TOTAL = 1500.0
# The brake holds a stopped wheel with a torsion spring of brakeTorque * brakeSpring. The game's default of 10 let a
# braked wheel wind 0.1 rad. Stock cars use 100 to 150, and so did r10. With the 100 mm brake arm, 50 keeps the brake
# torque of a locked front wheel from chattering about zero, and the car holds on a slope as before. See the README,
# "The front lock: the fix".
AIR_BRAKE_SPRING = 50.0
# The wheel's arm node takes the brake torque reaction, as the brakes are outboard. ub lies in the wheel's centre plane.
WHEEL_ARM_NODE = {"front": "ub", "rear": "ub"}
# Where the rear drive torque reacts. Orion's motor and differential sit on the chassis and drive the rear wheels
# through half shafts, so the reaction goes to the chassis, as the stock cars do it with torqueCoupling and torqueArm.
# With no torqueArm, almost none of the reaction reached the car: under full power the axle load transfer was 0% to
# 35% of m ax h / L, the rear toe swung by up to 3.8 deg, and the car yawed from side to side at 3 Hz. With the
# reaction on the chassis the transfer is 110% to 135% of m ax h / L. "upright" keeps the old rows for comparison.
REAR_DRIVE_REACTION = "chassis"
# The stock cars put torqueCoupling on the transaxle or differential node, on the centre line near the axle line, and
# the torque arms on nodes off that line. The bolide uses its transaxle node tra1. rdiff copies that layout:
# it represents the differential, on the rear axle line, with mounts to the carriers. At 1 kg the frame variant's
# payload box fell to 19.9 mm on each side, so it is 0.5 kg.
DIFF_NODE = "rdiff"
DIFF_NODE_WEIGHT = 0.5
PARKING_TORQUE = 150.0
# The pressure that the air part sets, psi gauge. The tire grows after it spawns, so the car holds 8.9 psi of it at
# rest. That is the real car's pressure: the COTA tire log of 2026-12-08 gave 8.0 to 8.7 psi cold and 8.0 to 9.5 psi
# after runs. The .tir file's IP stays 12.0 psi, because the TTC fit is at 12 psi.
AIR_TIRE_SET_PSI = 9.75
# The aero balance parts. Both keep the map's downforce and drag. "cfd" takes the map's pitching moment about
# x = 2.0 m, 2.0 m ahead of the front axle: My / Fz + 2.0 m fits the centre of pressure plot of the aero team's
# 2026 design binder (its Figure 4.5) to 3 to 4 mm rms. That puts 59% of the downforce on the front axle. "yml"
# takes it about vehicle.yml's aero_ref_m, as BobLib does, which puts the centre of pressure behind the rear axle.
# "yml" is the default, as before r12. See the README, "Aero Balance", for what "cfd" changes on the car.
# "cfd25" is 25% of the way from "yml" to "cfd": the lift of each force node blends, which puts 10% of the downforce on
# the front axle. The 12/08 replay matched the real car best there, on a grip scale of 0.5 (see the README, "Session 93
# on 2026-12-08"). It may stand in for an error elsewhere in the model, not for the real balance.
AERO_VARIANTS = ("cfd", "yml", "cfd25")
DEFAULT_AERO = "yml"
AERO_MOMENT_REF_X = {"cfd": 2.0, "yml": None}
AERO_BLENDS = {"cfd25": ("yml", "cfd", 0.25)}
# Any nonzero pressure-wheel dragCoef turns the tire pressure groups on in 0.40.6. 0.01 adds almost no drag.
AIR_TIRE_DRAG_COEF = 0.01
# With air the side beams are in tension, so their expansion rate, not the compression rate, sets the vertical
# stiffness. Tire rig, 12 psi, 12 m/s: x1.0 gave 113 and 139 kN/m from 300 to 650 N and from 650 to 1100 N, x0.25 gave
# 95 and 119 kN/m (the airless tire of r10: 96 and 115 kN/m). x0.25 also lifts the cornering stiffness at 650 N by 19%.
# See the README, Round 9 results.
AIR_SIDE_EXPANSION_SCALE = 0.25
# At x0.25 the tire went unsteady from 12 deg slip at 1100 N (x0.30 and x0.35 too). The damping of side reinforcement
# beams holds it steady to 14 deg at 650 N and 1100 N: 5 kN/m with no damping did not. Their spring raises the car's
# yaw ripple under power (5 kN/m: 0.029 and 0.037 rad/s, 1 kN/m: 0.008 and 0.014 rad/s at 10 and 15 m/s), so it is
# low.
AIR_SIDE_REINF = {"enableTireSideReinfBeams": True, "wheelSideReinfBeamSpring": 1000.0,
                  "wheelSideReinfBeamSpringExpansion": 1000.0, "wheelSideReinfBeamDamp": 25.0,
                  "wheelSideReinfBeamDampExpansion": 25.0, "wheelSideReinfTransitionZone": 0.1,
                  "wheelSideReinfBeamPrecompression": 0.99}
BATTERY_KWH = 6.0
# Steel tubes are stiffer than any node can carry at 2000 Hz, so the budget sets their rate. The joint rate
# is the one free number of the frame. It sets the torsional stiffness.
DESIRED_SPRING = {"tube": 2.0e7, "joint": 2.0e7, "tab": 2.0e7, "section": 5.0e6, "mount": 2.0e7,
                  "core": 4.0e7, "link": 3.0e7, "upright": 3.0e7}
STOCK_TIRE_NODE_WEIGHT = 0.115
# The tread and sidewall rates at this scale of the stock values were calibrated and ran stable in 0.40.6.
TREAD_SPRING_SCALE = 0.075 / STOCK_TIRE_NODE_WEIGHT
STOCK_HUB_NODE_WEIGHT = 0.3
STOCK_HUB_OMEGA = 3920.0
HUB_OMEGA = 2400.0
DAMPER_CUTOFF_HZ = 60
# Scale on all four damper beams, set so that the pitch response to ax matches the 12/08 COTA GoPro data. The damper
# beam's end nodes are too light for its rate at the 0.5 ms step. Its velocity flips sign on each step, and the
# 60 Hz cutoff that holds that also cuts the slow damping force to about 40% of the curve at the front and 60% at the
# rear. This scale sets the net damping, not the curve. See the README, Round 8 results. It was the trim of the airless
# tire of r10. The model's damper beams carry it, and the tire part scales them to DAMPER_SCALE_AIR.
DAMPER_SCALE = 1.15
# The same scale for the car on the pressurized tires, set to the same 12/08 pitch response: the mean pitch peak of the
# five steps was 1.96 deg/g at x1.08 and 1.79 deg/g at x1.15, against 1.85 deg/g on the real car.
DAMPER_SCALE_AIR = 1.13
# The air-tire damper scale for the team CFD aero balance. The vehicle.yml balance lifts the nose 0.16 deg per
# 100 (m/s)^2, and that drift adds to the pitch steps. The CFD balance has almost none, so its steps ring more: the
# mean pitch peak is 2.33 deg/g at x1.13. At x1.35 it is 1.85 deg/g, as on the real car. The Realistic config sets
# it through the tuning menu's damper scale.
CFD_DAMPER_SCALE_AIR = 1.35
# The air-tire damper scale for the "cfd25" aero part. With the method of CFD_DAMPER_SCALE_AIR (the five pitch steps on
# the raw grip, brake steps at 60% pedal) its mean pitch peak is 1.84 deg/g at x1.13, so it keeps the vehicle.yml trim.
# Half-pedal steps give the same peak on grip 0.5 as on the raw grip, so the Drive day 12/08 config's grip does not move
# the trim. That config sets it through the tuning menu's damper scale. See pitch_1208.json, cfd25_air.
CFD25_DAMPER_SCALE_AIR = 1.13
# The driver's eye in pose B of the driver model (mesh/driver_meshes.json, pose eye_m). The game puts the driver
# camera on a node of its own, so the eye can only move with that node.
CAMERA_POSITION = (-0.795, 0.0, 0.80)
CAMERA_FOV = 65
REF_SPACING = 0.25


@dataclass
class Node:
    name: str
    pos: np.ndarray
    mass: float
    groups: list
    collision: bool = True
    role: str = "chassis"


@dataclass
class Beam:
    a: str
    b: str
    kind: str
    spring: float = 0.0
    damp: float = 0.0
    options: dict = field(default_factory=dict)
    crash: dict = field(default_factory=dict)


@dataclass
class Model:
    car: object
    nodes: dict
    beams: list
    derived: dict
    jbeam: dict
    files: dict


def _link_split(inner, outer, cg):
    seg = outer - np.mean(inner, axis=0)
    f = float(np.clip((cg - np.mean(inner, axis=0)) @ seg / (seg @ seg), 0.0, 1.0))
    return f


def _second_moment(inertia):
    return np.trace(inertia) / 2.0 * np.eye(3) - inertia


def _combine(bodies):
    mass = sum(b.mass for b in bodies)
    cg = sum(b.mass * b.cg for b in bodies) / mass
    inertia = np.zeros((3, 3))
    for b in bodies:
        d = b.cg - cg
        inertia += b.inertia + b.mass * ((d @ d) * np.eye(3) - np.outer(d, d))
    return mass, cg, inertia


def _wheel_mass():
    return 2 * NUM_RAYS * (TIRE_NODE_WEIGHT + HUB_NODE_WEIGHT)


def _suspension(car):
    out = {}
    for name, axle in car.axles.items():
        c = Corner(axle)
        q0 = c.pose(0.0)
        rk = c.rocker(q0)
        spring_node = "lo" if axle.rod_to == "lower" else "uo"
        mr_s = c.shock_motion_ratio()
        mr_b = c.length_ratio(spring_node, axle.points["bc_rod"])
        side_x = -1.0 if name == "front" else 1.0
        lo = axle.points["lo"]
        arb_axis = np.array([lo[0] + side_x * ARB_LEVER_X, lo[1] - ARB_INSET_Y, lo[2]])
        g_eq = c.derivative(lambda q, a=arb_axis, lo=lo: dihedral(q["lo"], a, mirror(a), mirror(lo)))
        g_real = c.bar_gain()
        k_b = axle.spring_rate * (mr_s / mr_b) ** 2
        preload = -(rk["shock_length"] - axle.spring_free_length) * mr_b / mr_s
        out[name] = {
            "corner": c,
            "spring_node": spring_node,
            "shock_length": rk["shock_length"],
            "shock_motion_ratio": mr_s,
            "beam_motion_ratio": mr_b,
            "beam_length": float(np.linalg.norm(axle.points[spring_node] - axle.points["bc_rod"])),
            "wheel_rate": axle.spring_rate * mr_s ** 2,
            "beam_spring": k_b,
            "beam_preload": preload,
            "wheel_preload_force": -axle.spring_rate * (rk["shock_length"] - axle.spring_free_length) * mr_s,
            "arb_axis": arb_axis,
            "arb_gain_real": g_real,
            "arb_gain_equivalent": g_eq,
            "arb_wheel_rate": axle.stabar_rate * g_real ** 2,
            "arb_spring": axle.stabar_rate * (g_real / g_eq) ** 2,
        }
    return out


def _steering(car, susp):
    c = susp["front"]["corner"]
    target = car.steer_max_angle

    def mean_angle(e):
        return 0.5 * (c.steer_angle(e) - c.steer_angle(-e))
    lo, hi = 0.0, 0.08
    for _ in range(80):
        mid = 0.5 * (lo + hi)
        lo, hi = (mid, hi) if mean_angle(mid) < target else (lo, mid)
    extent = 0.5 * (lo + hi)
    rod = unit(car.axles["front"].points["to"] - car.axles["front"].points["tri"])
    rack = extent / abs(rod[1])
    lock = rack / car.axles["front"].rack_travel_per_rev * 360.0
    return {
        "tie_rod_extent": extent,
        "rack_travel": rack,
        "steering_wheel_lock_deg": lock,
        "inner_angle": c.steer_angle(extent),
        "outer_angle": -c.steer_angle(-extent),
        "rate": car.steer_max_rate / car.steer_max_angle,
    }


def _add(nodes, name, pos, mass, groups, collision=True, role="chassis"):
    if name in nodes:
        raise ValueError(f"duplicate node {name}")
    nodes[name] = Node(name, np.asarray(pos, float), float(mass), list(groups), collision, role)


def pivot_points(front, back, joint):
    """Two points on the wishbone pivot line, PIVOT_SPAN m ahead of and behind the ball joint's foot on it."""
    axis = unit(front - back)
    if axis[0] < 0:
        axis = -axis
    foot = back + axis * float(axis @ (joint - back))
    return foot + axis * PIVOT_SPAN, foot - axis * PIVOT_SPAN


def _corner_nodes(car, susp, nodes, pickup_weight):
    wheel_mass = _wheel_mass()
    for c, (axle_name, side) in CORNERS.items():
        axle = car.axles[axle_name]
        body = "lhr_orion_body"
        uca, lca, tie, up = (f"lhr_orion_{g}_{c}" for g in ("uca", "lca", "tierod", "upright"))
        p = {k: corner_point(car, c, k) for k in ("ufi", "uai", "lfi", "lai", "tri", "uo", "lo", "to", "wc", "bc_rod")}
        share = UPRIGHT_SHARE[axle_name]
        upright = axle.unsprung.mass - wheel_mass - 2 * AXLE_NODE_WEIGHT[axle_name] + UPRIGHT_EXTRA_KG[axle_name]
        if upright * min(share.values()) < 0.15:
            raise ValueError(f"{c}: unsprung mass leaves {upright:.3f} kg for the upright nodes")
        masses = {k: pickup_weight for k in ("ufi", "uai", "lfi", "lai", "tri")}
        masses.update({k: upright * f for k, f in share.items()})
        for link, inner, outer in (("upper_control_arm", ("ufi", "uai"), "uo"),
                                   ("lower_control_arm", ("lfi", "lai"), "lo"),
                                   ("tie_rod", ("tri",), "to")):
            body_ = axle.links[link]
            cg = body_.cg if side > 0 else mirror(body_.cg)
            f = _link_split(np.array([p[k] for k in inner]), p[outer], cg)
            masses[outer] += f * body_.mass
            for k in inner:
                masses[k] += (1 - f) * body_.mass / len(inner)
        _add(nodes, f"ufi_{c}", p["ufi"], masses["ufi"], [body, uca])
        _add(nodes, f"uai_{c}", p["uai"], masses["uai"], [body, uca])
        _add(nodes, f"lfi_{c}", p["lfi"], masses["lfi"], [body, lca])
        _add(nodes, f"lai_{c}", p["lai"], masses["lai"], [body, lca])
        _add(nodes, f"tri_{c}", p["tri"], masses["tri"], [body, tie])
        _add(nodes, f"spr_{c}", p["bc_rod"], pickup_weight, [body])
        arb = susp[axle_name]["arb_axis"]
        _add(nodes, f"arb_{c}", arb if side > 0 else mirror(arb), pickup_weight, [body], collision=False)
        for arm, (fi, ai), joint in (WISHBONES if USE_PIVOTS else ()):
            for tag, point in zip(("fv", "av"), pivot_points(p[fi], p[ai], p[joint]), strict=True):
                _add(nodes, f"{arm}{tag}_{c}", point, PIVOT_WEIGHT, [body], collision=False)
        _add(nodes, f"uo_{c}", p["uo"], masses["uo"], [up, uca], role="unsprung")
        _add(nodes, f"lo_{c}", p["lo"], masses["lo"], [up, lca], role="unsprung")
        _add(nodes, f"to_{c}", p["to"], masses["to"], [up, tie], role="unsprung")
        # uo, lo and the axle nodes lie in one plane, so the upright needs a node on each side of it to resist steer.
        back = -np.sign(p["to"][0] - p["wc"][0]) * UPRIGHT_ARM[axle_name]
        ub = np.array([p["wc"][0] + back, p["wc"][1], p["wc"][2]])
        _add(nodes, f"ub_{c}", ub, masses["ub"], [up], collision=False, role="unsprung")
        out = np.array([0.0, side * AXLE_HALF_SPAN, 0.0])
        _add(nodes, f"ax1_{c}", p["wc"] + out, AXLE_NODE_WEIGHT[axle_name], [up], collision=False, role="unsprung")
        _add(nodes, f"ax2_{c}", p["wc"] - out, AXLE_NODE_WEIGHT[axle_name], [up], collision=False, role="unsprung")


def _targets(car):
    bodies = [car.sprung, car.driver]
    for axle_name, side in CORNERS.values():
        axle = car.axles[axle_name]
        for b in [axle.unsprung, *axle.links.values()]:
            bodies.append(type(b)(b.mass, b.cg if side > 0 else mirror(b.cg), b.inertia))
    total_mass, total_cg, _ = _combine(bodies)
    sd_mass, sd_cg, sd_inertia = _combine([car.sprung, car.driver])
    return total_mass, total_cg, sd_mass, sd_cg, sd_inertia


def _solve_frame(nodes, mass_scale, node_min, groups):
    """Adds the frame nodes. Each carries the mass of its half tubes times mass_scale, and at least node_min."""
    data = frame.load()
    pos, tubes, members = frame.merge(data, FRAME_MERGE)
    names = sorted(pos)
    joints = frame.joint_pairs(pos, tubes, FRAME_JOINT_DEG)
    braces = frame.brace_mechanisms(pos, [(a, b) for a, b, _, _ in tubes] + joints)
    density = float(data["material"]["density_kg_m3"])
    lumped = dict.fromkeys(names, 0.0)
    for a, b, area, length in tubes:
        lumped[a] += 0.5 * density * area * length
        lumped[b] += 0.5 * density * area * length
    for n in names:
        _add(nodes, n, pos[n], max(node_min, mass_scale * lumped[n]), groups)
    rep = {m: n for n, group in members.items() for m in group}
    mounts = {}
    for mount in data["mounts"]:
        mounts.setdefault(mount["kind"], []).append(rep[mount["node"]])
    return names, {"tube_mass": sum(lumped.values()), "frame_mass": sum(nodes[n].mass for n in names),
                   "tubes": tubes, "joints": joints, "braces": braces, "members": members,
                   "mount_nodes": {k: sorted(set(v)) for k, v in mounts.items()}}


def _solve_payload(car, nodes, wheel_points, pickup_weight, groups):
    """Puts the sprung mass that the frame nodes do not carry on 8 payload nodes.

    The payload nodes are the corners of a box with the remaining mass and inertia, so that mass, CG and
    sprung inertia match vehicle.yml exactly. The frame is wider than the mass inside it, so the frame nodes
    can carry only part of the sprung mass. The driver, the accumulator and the motor are the rest.
    """
    total_mass, total_cg, sd_mass, _, sd_inertia = _targets(car)
    chassis = [n for n in nodes.values() if n.role == "chassis"]
    base = {n.name: (pickup_weight if n.name.split("_")[0] in ("ufi", "uai", "lfi", "lai", "tri", "spr", "arb")
                     else n.mass) for n in chassis}
    fixed_moment = sum(n.mass * n.pos for n in nodes.values())
    fixed_moment = fixed_moment + sum(_wheel_mass() * w for w in wheel_points)
    # Mass moved from the sprung body into the uprights. The box gives up that mass, and the sprung body with the
    # moved mass still in it keeps the vehicle.yml mass, CG and inertia. So the whole car keeps them too.
    moved = [(UPRIGHT_EXTRA_KG[axle] * f, nodes[f"{k}_{c}"].pos)
             for c, (axle, _) in CORNERS.items() for k, f in UPRIGHT_SHARE[axle].items()]
    box_mass = sd_mass - sum(base.values()) - sum(m for m, _ in moved)
    if box_mass <= 0:
        raise ValueError("the frame and the pickups take more than the sprung mass")
    box_cg = (total_mass * total_cg - fixed_moment) / box_mass
    chassis_cg = (box_mass * box_cg + sum(base[n.name] * n.pos for n in chassis) + sum(m * q for m, q in moved)) / sd_mass
    s_target = _second_moment(sd_inertia)
    s_rem = s_target - sum(base[n.name] * np.outer(n.pos - chassis_cg, n.pos - chassis_cg) for n in chassis)
    s_rem = s_rem - sum(m * np.outer(q - chassis_cg, q - chassis_cg) for m, q in moved)
    d = box_cg - chassis_cg
    s_box = s_rem - box_mass * np.outer(d, d)
    vals, vecs = np.linalg.eigh(s_box)
    order = [int(np.argmax(np.abs(vecs[i, :]))) for i in range(3)]
    if sorted(order) != [0, 1, 2]:
        raise ValueError("payload principal axes are not close to the vehicle axes")
    vecs = vecs[:, order]
    vals = vals[order]
    vecs = vecs * np.sign(np.diag(vecs))
    if np.min(vals) <= 0:
        raise ValueError(f"the frame and the pickups leave no positive second moment for the payload: {vals}")
    half = np.sqrt(vals / box_mass)
    names = []
    for i, signs in enumerate([(sx, sy, sz) for sx in (1, -1) for sy in (1, -1) for sz in (1, -1)]):
        name = f"pay{i + 1}"
        _add(nodes, name, box_cg + vecs @ (np.array(signs) * half), box_mass / 8.0, groups)
        names.append(name)
    return names, {"payload_mass": box_mass, "payload_cg": box_cg, "payload_half_size": half,
                   "payload_axes": vecs, "total_mass": total_mass, "total_cg": total_cg}


def _beam(beams, a, b, kind, spring=0.0, damp=0.0, **options):
    beams.append(Beam(a, b, kind, spring, damp, options))


def camera_beam_damp():
    return CAMERA_DAMP_STEP_RATIO * CAMERA_WEIGHT / PHYSICS_DT / CAMERA_MOUNTS


def camera_mounts(nodes, beams, carriers):
    """Heavy nodes with spring room for a camera beam: first those behind the eye, then the nearest others."""
    load = node_spring_load(nodes, beams)
    eye = np.asarray(CAMERA_POSITION, dtype=float)
    pool = sorted(set(carriers) | {n for n in nodes if n.startswith("pay")})
    ok = [n for n in pool if nodes[n].mass >= CAMERA_MOUNT_MIN_KG
          and nodes[n].mass * OMEGA_MAX ** 2 - load.get(n, 0.0) >= CAMERA_BEAM_SPRING]
    ranked = sorted(ok, key=lambda n: (nodes[n].pos[0] > eye[0] + 0.05, float(np.linalg.norm(nodes[n].pos - eye)), n))
    if len(ranked) < CAMERA_MOUNTS:
        raise ValueError(f"only {len(ranked)} nodes can carry the driver camera")
    return ranked[:CAMERA_MOUNTS]


def _nearest(nodes, name, candidates, count):
    p = nodes[name].pos
    return sorted(candidates, key=lambda n: (float(np.linalg.norm(nodes[n].pos - p)), n))[:count]


def _structure(nodes, beams, frame_names, frame_info, chassis):
    for a, b, _, _ in frame_info["tubes"]:
        _beam(beams, a, b, "tube")
    for a, b in frame_info["joints"] + frame_info["braces"]:
        _beam(beams, a, b, "joint")
    payload = frame_info["payload_nodes"]
    if chassis == "core":
        for i, a in enumerate(payload):
            for b in payload[i + 1:]:
                _beam(beams, a, b, "core")
    carrier = payload if chassis == "core" else frame_names
    count = CORE_MOUNTS if chassis == "core" else TAB_MOUNTS
    skip = set(carrier) | {"cam"}
    for n in sorted(nodes):
        node = nodes[n]
        if node.role != "chassis" or n in skip or n.startswith(SHELL_PREFIX) or crash.is_ia(n):
            continue
        if chassis == "core" and n in frame_names:
            # The frame hangs on the core and carries only meshes and mounts.
            for b in _nearest(nodes, n, carrier, TAB_MOUNTS):
                _beam(beams, n, b, "mount")
            continue
        # Each pickup sits on a tab about 30 mm off the tube centrelines. Its beams to the nearest frame
        # nodes stand in for the tab.
        kind = "tab" if n.split("_")[0] in ("ufi", "uai", "lfi", "lai", "tri", "spr", *PIVOT_NAMES) else "mount"
        # A pivot point hangs on the wishbone pickups. Its tabs only hold it across their plane, and more of
        # them took budget from the core beams.
        mounts = PIVOT_MOUNTS if n.split("_")[0] in PIVOT_NAMES else count
        for b in _nearest(nodes, n, carrier, mounts):
            _beam(beams, n, b, kind)
    for left, right in (("fl", "fr"), ("rl", "rr")):
        # The bulkhead plates, the tabs and the rack housing tie the pickups of one axle together.
        section = [f"{k}_{c}" for c in (left, right) for k in ("ufi", "uai", "lfi", "lai", "tri", "spr")]
        for i, a in enumerate(section):
            for b in section[i + 1:]:
                _beam(beams, a, b, "section")
    for c in CORNERS:
        for a, b in (("ufi", "uo"), ("uai", "uo"), ("lfi", "lo"), ("lai", "lo")):
            _beam(beams, f"{a}_{c}", f"{b}_{c}", "link")
        for arm, (front, back), joint in (WISHBONES if USE_PIVOTS else ()):
            for tag, near in (("fv", front), ("av", back)):
                pivot = f"{arm}{tag}_{c}"
                _beam(beams, pivot, f"{joint}_{c}", "link")
                _beam(beams, pivot, f"{near}_{c}", "section")
        if c.startswith("r"):
            _beam(beams, f"tri_{c}", f"to_{c}", "link")
        up = [f"{k}_{c}" for k in ("uo", "lo", "to", "ub", "ax1", "ax2")]
        for i, a in enumerate(up):
            for b in up[i + 1:]:
                _beam(beams, a, b, "upright")


def drive_reaction_nodes(nodes, carriers, corner):
    """Chassis nodes that take a rear wheel's drive torque reaction: torqueCoupling, torqueArm and torqueArm2.

    The coupling is the differential node on the axle line. The arm is the upper of the two rearmost carriers on the
    wheel's side, so the lever stands across the wheel's axis. The second arm is the same carrier on the other side,
    as the stock cars use two transaxle nodes.
    """
    side = np.sign(nodes[f"ax1_{corner}"].pos[1] + nodes[f"ax2_{corner}"].pos[1])

    def upper_rear(sign):
        own = [n for n in carriers if np.sign(nodes[n].pos[1]) == sign]
        rear = sorted(own, key=lambda n: nodes[n].pos[0])[:2]
        return max(rear, key=lambda n: nodes[n].pos[2])

    return DIFF_NODE, upper_rear(side), upper_rear(-side)


def _external_load(name):
    if name.startswith(("ax1_", "ax2_")):
        hub = DESIRED_HUB["hubSideBeamSpring"]
        return 2 * NUM_RAYS * hub
    return 0.0


def brake_torques(car):
    """Each wheel's brake torque at full pedal, N m. BobSim takes the total from BobLib and the bias from vehicle.yml."""
    total = BRAKE_TORQUE_TOTAL
    return {"front": total * car.brake_front_bias / 2, "rear": total * (1 - car.brake_front_bias) / 2}


def brake_couples(car, nodes, spring=None):
    """Each wheel's brake spring as a linear rate between its arm node and the midpoint of its axle nodes.

    The game sets a torsion spring of max(brakeTorque, parkingTorque) * brakeSpring on a locked wheel. It reacts on
    the arm node, so it acts there as that rate over the arm length squared, along the tangent of the wheel.
    Returns (arm node, axle node 1, axle node 2, rate, tangent) for each corner.
    """
    spring = AIR_BRAKE_SPRING if spring is None else spring
    torques = brake_torques(car)
    out = []
    for c, (axle, _) in CORNERS.items():
        arm = f"{WHEEL_ARM_NODE[axle]}_{c}"
        a1, a2 = nodes[f"ax1_{c}"].pos, nodes[f"ax2_{c}"].pos
        axis = unit(a1 - a2)
        r = nodes[arm].pos - 0.5 * (a1 + a2)
        r = r - np.dot(r, axis) * axis
        lever = float(np.linalg.norm(r))
        k = max(torques[axle], PARKING_TORQUE if axle == "rear" else 0.0, 1.0) * spring
        out.append((arm, f"ax1_{c}", f"ax2_{c}", k / lever ** 2, np.cross(axis, r / lever)))
    return out


def _couple_loads(couples):
    # The diagonal of the couple's stiffness, as the budget counts a beam's rate once at each end.
    load = {}
    for arm, a1, a2, rate, _ in couples:
        load[arm] = load.get(arm, 0.0) + rate
        for n in (a1, a2):
            load[n] = load.get(n, 0.0) + rate / 4
    return load


def _apply_budget(nodes, beams, passes=60):
    """Sets each structural beam's rate as close to its desired rate as the stability budget allows.

    A node's springs may sum to at most m * OMEGA_MAX^2. A light node limits its own beams only, so the
    passes hand the rate it cannot use back to its heavy neighbours' other beams.
    """
    fixed = {n: _external_load(n) for n in nodes}
    for b in beams:
        if b.kind not in DESIRED_SPRING:
            fixed[b.a] += b.spring
            fixed[b.b] += b.spring
    room = {}
    for n, node in nodes.items():
        room[n] = node.mass * OMEGA_MAX ** 2 - fixed[n]
        if room[n] <= 0:
            raise ValueError(f"node {n}: fixed springs alone exceed the stability budget")
    free = [b for b in beams if b.kind in DESIRED_SPRING]
    for b in free:
        b.spring = DESIRED_SPRING[b.kind]
    for i in range(passes + 1):
        load = dict.fromkeys(nodes, 0.0)
        for b in free:
            load[b.a] += b.spring
            load[b.b] += b.spring
        scale = {n: room[n] / load[n] if load[n] > 0 else 1.0 for n in nodes}
        if i == passes:
            scale = {n: min(1.0, v) for n, v in scale.items()}
        for b in free:
            b.spring = min(DESIRED_SPRING[b.kind], b.spring * min(scale[b.a], scale[b.b]))


def _scale_rear_uprights(beams):
    """Moves rate between the rear upright beams, after the budget, by REAR_UPRIGHT_RATE_SCALE."""
    for x in beams:
        ka, _, ca = x.a.rpartition("_")
        kb, _, cb = x.b.rpartition("_")
        if ca == cb and ca in ("rl", "rr") and x.kind in ("upright", "link"):
            x.spring *= REAR_UPRIGHT_RATE_SCALE.get(tuple(sorted((ka, kb))), 1.0)


def structure_frequency(nodes, beams, couples=(), bars=()):
    """Highest natural frequency of the node and beam model in rad/s, with its mode shape by node.

    The tire beams enter as the fixed hub load on the axle nodes. Dampers, bump stops and steer stops carry no
    load at rest. Brake couples give the model with every wheel locked. Bars are (ids, spring) torsion bars.
    """
    from beamng.generator import statics
    names = sorted(nodes)
    kinds = tuple(sorted({b.kind for b in beams} - {"damper", "bumpstop", "steerstop"}))
    k, index = statics._assemble(nodes, beams, names, kinds)
    statics.add_torsion(k, index, nodes, bars)
    for n in names:
        i = 3 * index[n]
        k[i:i + 3, i:i + 3] += np.eye(3) * _external_load(n)
    for arm, a1, a2, rate, t in couples:
        weights = {arm: 1.0, a1: -0.5, a2: -0.5}
        for na, wa in weights.items():
            for nb, wb in weights.items():
                ia, ib = 3 * index[na], 3 * index[nb]
                k[ia:ia + 3, ib:ib + 3] += rate * wa * wb * np.outer(t, t)
    m = np.repeat([nodes[n].mass for n in names], 3)
    w, v = np.linalg.eigh(k / np.sqrt(np.outer(m, m)))
    amp = np.linalg.norm(v[:, -1].reshape(-1, 3) / np.sqrt(m.reshape(-1, 3)), axis=1)
    return float(np.sqrt(max(w[-1], 0.0))), dict(zip(names, amp / amp.max(), strict=True))


def _cap_frequency(nodes, beams, passes=200, bars=()):
    """Softens the structural beams of the highest mode until the model's top frequency is OMEGA_STRUCT.

    The node budget alone assumes heavy neighbours. Light nodes beamed to each other ring higher than that. Bars are
    the (ids, spring) torsion bars with a spring, which ring with the beams.
    """
    free = [b for b in beams if b.kind in DESIRED_SPRING]
    for _ in range(passes):
        omega, amp = structure_frequency(nodes, beams, bars=bars)
        if omega <= OMEGA_STRUCT:
            return omega
        lead = {n for n, a in amp.items() if a > 0.3}
        # Aim 1 ppm under the limit. A mode that lands exactly on it rose above it by rounding when the cockpit
        # nodes joined the model.
        ratio = (OMEGA_STRUCT * (1 - 1e-6) / omega) ** 2
        for b in free:
            if b.a in lead or b.b in lead:
                b.spring *= ratio
    raise ValueError(f"the structure still rings at {omega:.0f} rad/s")


def _set_damping(nodes, beams):
    for b in beams:
        if b.kind in DESIRED_SPRING:
            m_red = nodes[b.a].mass * nodes[b.b].mass / (nodes[b.a].mass + nodes[b.b].mass)
            b.damp = 2 * STRUCT_ZETA * math.sqrt(b.spring * m_red)


def tire_node_loads(options):
    side = max(options["wheelSideBeamSpring"], options["wheelSideBeamSpringExpansion"])
    # The game gives each tread node and each hub node two side reinforcement beams (pressureWheels.lua, 0.40.6).
    reinf = (2 * max(options.get("wheelSideReinfBeamSpring", 0), options.get("wheelSideReinfBeamSpringExpansion", 0))
             if options.get("enableTireSideReinfBeams") else 0)
    tread = (2 * (options["wheelTreadBeamSpring"] + options["wheelTreadReinfBeamSpring"]
                  + options["wheelPeripheryBeamSpring"] + options["wheelPeripheryReinfBeamSpring"] + side)
             + options["wheelReinfBeamSpring"] + reinf)
    hub = (2 * (options["hubTreadBeamSpring"] + options["hubPeripheryBeamSpring"] + side)
           + options["hubSideBeamSpring"] + options["hubReinfBeamSpring"] + options["wheelReinfBeamSpring"] + reinf)
    return {"tread": tread, "hub": hub}


HUB_SCALE = HUB_NODE_WEIGHT / STOCK_HUB_NODE_WEIGHT * (HUB_OMEGA / STOCK_HUB_OMEGA) ** 2
DESIRED_HUB = {
    "hubSideBeamSpring": 901000 * HUB_SCALE,
    "hubReinfBeamSpring": 901000 * HUB_SCALE,
    "hubTreadBeamSpring": 701000 * HUB_SCALE,
    "hubPeripheryBeamSpring": 701000 * HUB_SCALE,
}


def node_spring_load(nodes, beams, couples=()):
    extra = _couple_loads(couples)
    load = {n: _external_load(n) + extra.get(n, 0.0) for n in nodes}
    for b in beams:
        load[b.a] += b.spring
        load[b.b] += b.spring
    return load


def _damper_options(curve, ratio, same_sense):
    rows = curve.table
    comp = [(v, f) for v, f in rows if v > 0]
    reb = [(-v, -f) for v, f in rows if v < 0]

    def fit(points):
        knee = min(points, key=lambda vf: abs(vf[0] - 0.05))
        slow = knee[1] / knee[0]
        top = max(points)
        fast = (top[1] - knee[1]) / (top[0] - knee[0])
        return slow, fast, knee[0]
    c_slow, c_fast, knee = fit(comp)
    r_slow, r_fast, _ = fit(reb)
    scale = ratio ** 2 * DAMPER_SCALE
    if not same_sense:
        c_slow, c_fast, r_slow, r_fast = r_slow, r_fast, c_slow, c_fast
    return {
        "beamDamp": c_slow * scale, "beamDampFast": c_fast * scale,
        "beamDampRebound": r_slow * scale, "beamDampReboundFast": r_fast * scale,
        "beamDampVelocitySplit": knee / abs(ratio) if ratio else knee,
    }


def _damper_resolver():
    bobsim = str(SIMULATION / "bobsim")
    if bobsim not in sys.path:
        sys.path.insert(0, bobsim)
    try:
        from bobsim.vehicle.damper_curves import resolve_damper_curve
    except ImportError as err:
        raise RuntimeError("BobSim is missing at simulation/bobsim. Run make init in simulation/.") from err
    return resolve_damper_curve


def _suspension_beams(car, susp, nodes, beams, steer):
    resolve_damper_curve = _damper_resolver()

    for c, (axle_name, side) in CORNERS.items():
        s = susp[axle_name]
        axle = car.axles[axle_name]
        sn = f"{s['spring_node']}_{c}"
        spr = f"spr_{c}"
        _beam(beams, sn, spr, "spring", s["beam_spring"], 0.0,
              precompressionRange=s["beam_preload"], name=f"spring_{c}")
        ratio = s["shock_motion_ratio"] / s["beam_motion_ratio"]
        same = s["shock_motion_ratio"] * s["beam_motion_ratio"] > 0
        opts = _damper_options(resolve_damper_curve(axle.damper), ratio, same)
        _beam(beams, sn, spr, "damper", 0.0, opts.pop("beamDamp"), name=f"damper_{c}", **opts)
        travel = abs(s["beam_motion_ratio"]) * WHEEL_TRAVEL
        _beam(beams, sn, spr, "bumpstop", BUMP_STOP_FACTOR * s["beam_spring"], 0.0, travel=travel)
        if axle_name == "front":
            sign = -side
            _beam(beams, f"tri_{c}", f"to_{c}", "hydro", 0.0, 0.0,
                  extentFactor=sign * steer["tie_rod_extent"],
                  steeringWheelLock=steer["steering_wheel_lock_deg"],
                  inRate=steer["rate"], outRate=steer["rate"])


def _rotate(p, a, b, theta):
    k = unit(b - a)
    v = p - a
    return a + v * math.cos(theta) + np.cross(k, v) * math.sin(theta) + k * float(k @ v) * (1 - math.cos(theta))


def steer_stop_length(nodes, corner, theta):
    """Length of the steer stop beam with the upright turned by theta about its kingpin, left turn positive."""
    up, ch = STEER_STOP_NODES
    lo, uo = nodes[f"lo_{corner}"].pos, nodes[f"uo_{corner}"].pos
    return float(np.linalg.norm(_rotate(nodes[f"{up}_{corner}"].pos, lo, uo, theta) - nodes[f"{ch}_{corner}"].pos))


def _steer_stops(nodes, beams, steer):
    margin = math.radians(STEER_STOP_MARGIN_DEG)
    for c, (axle_name, side) in CORNERS.items():
        if axle_name != "front":
            continue
        # A left turn makes the left wheel the inner one.
        left, right = (steer["inner_angle"], steer["outer_angle"]) if side > 0 else (steer["outer_angle"], steer["inner_angle"])
        d0 = steer_stop_length(nodes, c, 0.0)
        ends = [steer_stop_length(nodes, c, left + margin), steer_stop_length(nodes, c, -(right + margin))]
        up, ch = STEER_STOP_NODES
        m = min(nodes[f"{up}_{c}"].mass, nodes[f"{ch}_{c}"].mass)
        _beam(beams, f"{up}_{c}", f"{ch}_{c}", "steerstop", STEER_STOP_SPRING, 0.0,
              short_range=d0 - min(ends), long_range=max(ends) - d0,
              limit_damp=2 * 0.3 * math.sqrt(STEER_STOP_SPRING * m))


def shell_boxes():
    return json.loads(SHELL_FILE.read_text(encoding="utf-8"))["boxes"]


def _shell_nodes(nodes):
    """Adds the shell corners before the payload solve. The payload box gives their mass, so that total mass, CG
    and sprung inertia stay exact."""
    for name, box in sorted(shell_boxes().items()):
        lo, hi = np.array(box["min"], float), np.array(box["max"], float)
        for i in range(8):
            corner = np.where([(i >> 2) & 1, (i >> 1) & 1, i & 1], hi, lo)
            _add(nodes, f"{SHELL_PREFIX}{name}_{i}", corner, crash.shell_node_weight(name, SHELL_NODE_WEIGHT),
                 [crash.PANEL_GROUP.format(name)], collision=crash.shell_collides(name, corner, lo, hi))


def shell_nodes(nodes, name):
    return [f"{SHELL_PREFIX}{name}_{i}" for i in range(8)]


def _shell_beams(nodes, beams, carriers):
    """Ties each shell box to itself and to its nearest carrier nodes with fixed soft beams.

    Each corner has 7 box beams and SHELL_MOUNTS mounts. Their rates sum to m * SHELL_OMEGA^2 at the corner.
    """
    for name in sorted(shell_boxes()):
        m = crash.shell_node_weight(name, SHELL_NODE_WEIGHT)
        k = m * SHELL_OMEGA ** 2 / (7 + SHELL_MOUNTS)
        corners = shell_nodes(nodes, name)
        for i, a in enumerate(corners):
            for b in corners[i + 1:]:
                _beam(beams, a, b, "shell", k, 2 * SHELL_ZETA * math.sqrt(k * m / 2))
            for f in _nearest(nodes, a, carriers, SHELL_MOUNTS):
                _beam(beams, a, f, "shell", k, 2 * SHELL_ZETA * math.sqrt(k * m))


def shell_triangles(nodes):
    """The outward triangles of each shell box. A model without the shell has none."""
    from scipy.spatial import ConvexHull
    out = []
    for name in sorted(shell_boxes()) if f"{SHELL_PREFIX}nose_0" in nodes else ():
        corners = shell_nodes(nodes, name)
        p = np.array([nodes[n].pos for n in corners])
        centre = p.mean(axis=0)
        for simplex in ConvexHull(p).simplices:
            i, j, k = (int(x) for x in simplex)
            if np.cross(p[j] - p[i], p[k] - p[i]) @ (p[i] - centre) < 0:
                j, k = k, j
            out.append([corners[i], corners[j], corners[k]])
    return out


def kingpin_arm(nodes, corner, name):
    """Distance from the kingpin axis to a node, in m."""
    lo, uo = nodes[f"lo_{corner}"].pos, nodes[f"uo_{corner}"].pos
    axis = unit(uo - lo)
    r = nodes[name].pos - lo
    return float(np.linalg.norm(r - axis * float(axis @ r)))


def kingpin_dampers(nodes):
    """Damping-only torsion bars about each kingpin, with as much damping as the explicit step allows.

    A bar's damping c acts at its arm node as a linear damping of c / r^2. Shares in proportion to m r^2 give
    every arm node the same ratio of that damping to m / dt.
    """
    out = []
    for c, (axle_name, _) in CORNERS.items():
        ratio = KINGPIN_DAMP_STEP_RATIO[axle_name]
        if ratio <= 0:
            continue
        arms = [f"{a}_{c}" for a in KINGPIN_ARMS]
        mr2 = {a: nodes[a].mass * kingpin_arm(nodes, c, a) ** 2 for a in arms}
        for a in arms:
            spring = REAR_TOE_BAR_RATE if axle_name == "rear" and a == f"{REAR_TOE_BAR_ARM}_{c}" else 0.0
            out.append({"ids": (f"tri_{c}", f"lo_{c}", f"uo_{c}", a), "damp": ratio * mr2[a] / PHYSICS_DT,
                        "spring": spring, "axle": axle_name, "corner": c})
    return out


def torsion_loads(nodes, dampers):
    """Each node's share of the kingpin bar springs, as the budget counts a beam's rate at each end."""
    from beamng.generator import statics
    load = {}
    for d in dampers:
        if d["spring"] <= 0:
            continue
        for n, g in zip(d["ids"], statics.torsion_gradient(nodes, d["ids"]), strict=True):
            load[n] = load.get(n, 0.0) + d["spring"] * float(g @ g)
    return load


def kingpin_damper_step_ratio(nodes, damper):
    """The largest damping rate that a bar puts on one of its outer nodes, as a share of m / dt."""
    c = damper["corner"]
    return max(damper["damp"] / kingpin_arm(nodes, c, name) ** 2 * PHYSICS_DT / nodes[name].mass
               for name in (damper["ids"][0], damper["ids"][3]))


def _hydro_spring(nodes, beams):
    for b in beams:
        if b.kind == "hydro":
            m = min(nodes[b.a].mass, nodes[b.b].mass)
            b.spring = DESIRED_SPRING["link"] * min(1.0, m * OMEGA_MAX ** 2 / (4 * DESIRED_SPRING["link"]))
            b.damp = 2 * STRUCT_ZETA * math.sqrt(b.spring * m / 2)


def build(vehicle_yml=None, mu_scale=None, with_meshes=True, mesh_spec=MESH_SPEC, chassis=None, skin=False,
          driver_model=False):
    """The model and its mod files. skin makes the competition livery skin the default paint: give it only when the
    mod folder has the skin (jbeam_doc.skin_in_mod). driver_model makes the driver model the default driver: give it
    only when the mod folder has its meshes (driver.in_mod)."""
    chassis = chassis or CHASSIS
    mu_scale = GRIP_SCALE if mu_scale is None else mu_scale
    variant = CHASSIS_VARIANTS[chassis]
    car = load_car(vehicle_yml) if vehicle_yml else load_car()
    susp = _suspension(car)
    steer = _steering(car, susp)
    nodes = {}
    _corner_nodes(car, susp, nodes, variant["pickup_weight"])
    ref_x = float(car.sprung.cg[0])
    for name, offset in (("ref", (0, 0, 0)), ("refb", (-REF_SPACING, 0, 0)),
                         ("refl", (0, REF_SPACING, 0)), ("refu", (0, 0, REF_SPACING))):
        _add(nodes, name, np.array([ref_x, 0.0, 0.15]) + offset, REF_WEIGHT, ["lhr_orion_body"], collision=False)
    _add(nodes, "cam", CAMERA_POSITION, CAMERA_WEIGHT, [], collision=False)
    wheel_points = [corner_point(car, c, "wc") for c in CORNERS]
    if REAR_DRIVE_REACTION == "chassis":
        rear = 0.5 * (corner_point(car, "rl", "wc") + corner_point(car, "rr", "wc"))
        _add(nodes, DIFF_NODE, [rear[0], 0.0, rear[2]], DIFF_NODE_WEIGHT, [], collision=False)
    # Only the nodes that carry the chassis load carry the body meshes.
    body = ["lhr_orion_body"]
    frame_names, frame_info = _solve_frame(nodes, variant["frame_mass_scale"], variant["frame_node_min"],
                                           body + ([CHASSIS_GROUP] if chassis == "frame" else []))
    if chassis in SHELL_CHASSIS:
        _shell_nodes(nodes)
    if chassis in crash.CRASH_CHASSIS:
        crash.ia_nodes(nodes, frame_names)
    payload, payload_info = _solve_payload(car, nodes, wheel_points, variant["pickup_weight"],
                                           body + ([CHASSIS_GROUP] if chassis == "core" else []))
    frame_info.update(payload_info, payload_nodes=payload)
    beams = []
    _structure(nodes, beams, frame_names, frame_info, chassis)
    if chassis in SHELL_CHASSIS:
        _shell_beams(nodes, beams, payload)
    ia_yield = crash.ia_beams(nodes, beams, payload) if chassis in crash.CRASH_CHASSIS else None
    _suspension_beams(car, susp, nodes, beams, steer)
    _hydro_spring(nodes, beams)
    _apply_budget(nodes, beams, variant["budget_passes"])
    if chassis == "core":
        # The split comes from the core chassis. On the frame chassis it made the rear steer compliance worse.
        _scale_rear_uprights(beams)
    _cap_frequency(nodes, beams, bars=[(d["ids"], d["spring"]) for d in kingpin_dampers(nodes) if d["spring"] > 0])
    _set_damping(nodes, beams)
    # The stops carry load only past the lock, so they take no share of the budget at rest.
    _steer_stops(nodes, beams, steer)
    if chassis in crash.CRASH_CHASSIS:
        crash.mark(nodes, beams, frame_names, SHELL_PREFIX)
    tir = {}
    for axle_name in car.axles:
        tir[axle_name] = tire.read_tir(tire_file(car, axle_name))
    # The wings put their load into the frame at their mounts. On the 0.1 kg frame nodes of the core variant the
    # mounts moved 1.1 mm against the core at 27 m/s, so there the four lowest core nodes take it, as the box did.
    wing_nodes = frame_info["mount_nodes"]["front_wing"] + frame_info["mount_nodes"]["rear_wing"]
    if chassis == "core":
        wing_nodes = sorted(payload, key=lambda n: (nodes[n].pos[2], n))[:4]
    force_nodes = tuple(sorted(set(wing_nodes)))
    aero_variants = {v: aero.coefficients(car, nodes, force_nodes, x) for v, x in AERO_MOMENT_REF_X.items()}
    aero_variants.update({v: aero.blend(aero_variants[a], aero_variants[c], share)
                          for v, (a, c, share) in AERO_BLENDS.items()})
    aero_info = aero_variants[DEFAULT_AERO]
    derived = {
        "suspension": {k: {kk: vv for kk, vv in v.items() if kk != "corner"} for k, v in susp.items()},
        "steering": steer,
        "frame": frame_info,
        # The maneuver logs the motion of these heavy nodes. The light ref nodes ring at the tread-pass frequency.
        # The nodes that carry the sprung mass. The light frame nodes of the core variant ring, so they stay out.
        "chassis_nodes": sorted(payload if chassis == "core" else frame_names + payload),
        "frame_nodes": sorted(frame_names),
        "chassis": chassis,
        "carrier_nodes": sorted(payload if chassis == "core" else frame_names),
        "pickup_weight": variant["pickup_weight"],
        "aero": aero_info,
        "aero_variants": aero_variants,
        "brake_couples": brake_couples(car, nodes),
        "tire": {k: tire.tire_settings(v, car.axles[k].wheel_radius, car.axles[k].tire_vertical_stiffness, mu_scale)
                 for k, v in tir.items()},
        "config_grip": {name: tire.grip_scale(tir["front"], friction) for name, friction in
                        (("road", ROAD_FRICTION), ("drive_day_1208", DRIVE_DAY_1208_FRICTION))},
        "wheel_mass": _wheel_mass(),
        "omega_max": OMEGA_MAX,
        "kingpin_dampers": kingpin_dampers(nodes),
        "shell_triangles": shell_triangles(nodes),
        "crash": chassis in crash.CRASH_CHASSIS,
        "ia_yield": ia_yield,
        "drive_reaction": ({c: drive_reaction_nodes(nodes, payload, c) for c in ("rl", "rr")}
                           if REAR_DRIVE_REACTION == "chassis" else {}),
    }
    from beamng.generator import jbeam_doc
    doc = jbeam_doc.assemble(car, nodes, beams, derived, with_meshes, mesh_spec, skin)
    from beamng.generator import driver
    mannequin = driver.take_mannequin(doc)
    files = jbeam_doc.files(car, doc, derived)
    from beamng.generator import cockpit
    files.update(cockpit.files(car, nodes, beams, derived, with_meshes, driver.default_part(driver_model)))
    files.update(driver.files(derived, mannequin, with_meshes))
    from beamng.generator import sound
    files.update(sound.files())
    return Model(car, nodes, beams, derived, doc, files)


def vehicle_json(model):
    return json.loads(model.files[f"vehicles/{VEHICLE}/{VEHICLE}.jbeam"])


__all__ = ["build", "node_spring_load", "to_beamng", "GRAVITY"]
