# FSAE Driverless 2027: Vehicle Systems

These are our notes on sections DT and DO of the
*2027 FSAE Driverless Rules Supplement*, version 1.0, 7 October 2026. The
details of the Remote Stop System come from *Remote Stop System Information*,
version 27.1.1, 27 October 2026. The
[list of documents](fsae-competition-checklist.md#documents) has all versions.
The notes are in our own words. Read the rule itself before you make a
decision.

"New in 2027" marks what version 4.0 of the 2026 supplement did not have.

---

## Terms

| Term | Meaning |
|------|---------|
| **Driverless System** | The sensors, computers, actuators and software that drive the car with no driver (DA.3.1) |
| **Manual Mode** | A driver in the car drives it |
| **Driverless Mode** | Nobody is in the car, and the Driverless System is on |
| **DSO** | Driverless System Officer, who has the responsibility for all driverless operation at the event |
| **DSMS** | Driverless System Master Switch |
| **GLVMS** | Grounded Low Voltage Master Switch |
| **DSSI** | Driverless System Status Indicator, a light |
| **DSB** | Driverless System Brake |
| **EBS** | Emergency Brake System, a part of the DSB |
| **RSS** | Remote Stop System |

---

## Switches, lights and sound (DT.1)

### Master switch, DSMS (DT.1.1)

- It acts directly. No relay and no logic is between the switch and its
  function.
- Its background is a blue circle of more than 50 mm. The label is "DS".
- The crew can lock and tag it in the OFF position.

**OFF position (DT.1.1.3):**

- The Driverless System cannot steer, brake or drive the car.
- The sensors and the computers may run.
- The crew can push the car, and a driver can use it as a normal car.

**ON position (DT.1.1.4, new in 2027):**

- Nobody may be in the car.
- The DSO may activate the tractive system.
- Nobody may do another manual step at the car.

### Tractive System Activation Button (DT.1.2)

- It is near the Tractive System Master Switch.
- It activates the tractive system from outside the car.
- It has no function while the DSMS is OFF.

### Status lights, DSSI (DT.1.3)

The car has three:

| Position | Lowest point | Highest point |
|----------|--------------|---------------|
| Left side, behind the cockpit | 600 mm above the ground | 160 mm under the Main Hoop top |
| Right side, behind the cockpit | The same | The same |
| Rear, on the centerline | 100 mm above the Brake Light | 160 mm under the Main Hoop top |

A person who stands 3 m from the Main Hoop, with the eyes at 1.6 m, must see
at least one light from each direction.

Each light:

- Has a black background and a lit area of at least 15 cm².
- Is a rectangle, a triangle or almost round.
- Has at most 20 mm between two LEDs if it has no diffuser.
- Is at least 150 mm long if it is one line of LEDs.
- Shows the status while the GLVMS and the DSMS are ON. It has no other
  function.

### Alert sound (DT.1.4)

The car makes this sound in the status **Emergency**:

| Parameter | Value |
|-----------|-------|
| Pattern | On and off for equal times, 1 Hz to 5 Hz |
| Level | 80 dBA to 90 dBA (fast weighting), 2 m around the car |
| Duration | 8 s to 10 s |

---

## Driverless System Status (DO.1.1)

| Status | Light |
|--------|-------|
| **Off** | Off |
| **Ready** | Yellow, steady |
| **Driving** | Yellow, flashes |
| **Finished** | Blue, steady |
| **Emergency** | Blue, flashes |

The rules give a flowchart, not a list of transitions. So the status follows
from the condition of the car at each moment:

| EBS | Condition | Status |
|-----|-----------|--------|
| Not activated | One of these is missing: a selected mission, DSMS ON, good DSB checks, an active tractive system | **Off** |
| Not activated | All four are true, and the car is Ready to Drive | **Driving** |
| Not activated | All four are true, the car is not Ready to Drive, and the brakes are engaged | **Ready** |
| Not activated | The same, but the brakes are not engaged | **Off** |
| Activated | The mission is not complete, or the car still moves | **Emergency** |
| Activated | The mission is complete, the car stands still, and the RSS keeps the Shutdown Circuit closed | **Finished** |
| Activated | The same, but the RSS opened the Shutdown Circuit | **Emergency** |

- "Activated" means that the supply circuit of the EBS opened after a good
  Startup Check (DO.1.1.2).
- "Not activated" means that a person released the DSB at its Deactivation
  Points, or that the Startup Check did not pass.
- So a car in Finished has its emergency brake on. A remote stop in Finished
  changes the status to Emergency.
- The sequence from Ready to the first motion has two waits: at least 5 s in
  Ready before the Go, and at least 3 s in Driving before the car moves. See
  [Operation of a run](fsae-track-and-events.md#operation-of-a-run-dd3).

---

## Missions (DO.1.2)

The car must have six missions:

1. Inspection
2. Manual Driving
3. Emergency Brake System Test
4. Acceleration
5. Skidpad
6. Autocross

A Trackdrive mission is optional.

- The crew selects the mission without an external device (DO.1.2.2).
- A Driverless Mission Indicator shows the selected mission. It is easy to
  read, and it is on the dash or near the DSMS (DO.1.4).

### Inspection mission (DO.1.3)

The car stands on supports without wheels. The mission:

1. Turns the drivetrain slowly.
2. Moves the steering slowly in a sine wave.
3. Changes the status to Finished after 25 s to 30 s.

The car must also be able to do this mission after the dynamic events
([DI.4](fsae-competition-checklist.md#after-the-dynamic-events-di4)).

---

## Sensors and actuators (DT.2)

### Actuator power (DT.2.1, new in 2027)

The steering and brake actuators must have no power when the DSMS or the
Low Voltage Master Switch is OFF.

### Steering (DT.2.2)

- With the DSMS OFF, a driver can steer immediately. No valve, coupling or
  other step comes first.
- The steering actuator can move only when the car is Ready to Drive.
- The steering may stay active in an emergency stop while the car moves.

### Disconnection of actuators (DT.2.3)

A team may disconnect an actuator for Manual Mode if all four are true:

- The team removes no part. It may take a cover off for a short time.
- All parts stay in contact with the car. A tether is not sufficient. The
  team may loosen a fastener but not remove it (new in 2027).
- The mechanism does not block manual operation in any position.
- The mechanism locks safely in each fixed position.

### Position of the components (DT.2.4)

All components of the Driverless System, also sensors and cameras, must be in
one of these volumes:

- **DT.2.4.2.a:** the volume that the outer surfaces of the chassis and the
  tires make. In the figure of the rule, it starts at the Front Bulkhead, so
  the nose is outside. Its highest point is the top of the Main Hoop.
- **DT.2.4.2.b:** the volumes that the rules permit for aerodynamic devices
  (T.7.5, T.7.6, T.7.7).

An antenna is not a component in this rule.

---

## Brakes (DT.3)

### Driverless System Brake, DSB (DT.3.1)

- The tractive system does not count as a brake.
- All parts are in the Rollover Protection Envelope.
- A driver can always brake manually.
- The DSB may be a part of the hydraulic brakes.

**Deactivation Points (DT.3.1.2)** release the DSB. The car has at most two.
They:

- Are in the volume of DT.2.4.2.a, near each other. They are near the DSMS,
  or on top of the car close to its centerline, between the Front Bulkhead
  and the Front Hoop.
- Have a red handle and the label "Brake Release".
- Have protection, so that a cone cannot operate them.
- Work with no electrical power.
- Need at most two simple movements. A label shows the order and the
  direction.

**Checks (DT.3.1.3):**

- A Startup Check comes before Ready. It shows that the DSB can build
  sufficient brake pressure.
- After that, the system monitors the DSB and its signals all the time.
- One single board does both (new in 2027). Other boards may carry or
  process the signals.

### Emergency Brake System, EBS (DT.3.2)

The DSB includes the EBS.

- It is passive, and its energy storage is mechanical.
- Its supply comes directly through the GLVMS, the DSMS, the Remote Stop
  Relay and the EBS Relay, with no delay.

**The car must start an emergency stop (DT.3.2.2) when:**

- The DSB or one of its signals fails.
- The EBS loses its electrical power.

**The car must go to the Safe State (DT.3.2.3) when:**

- The system cannot be sure that the EBS works.
- One more failure could remove all brakes. The brake pedal is an exception.

**Safe State (DT.3.2.4)** means all three: the car stands still, the brakes
hold it, and the Shutdown Circuit is open.

**Performance of the emergency stop (DT.3.2.5):**

| Parameter | Value |
|-----------|-------|
| Reaction time, from the open Shutdown Circuit to the first deceleration | **At most 200 ms** |
| Average deceleration on a dry track | **More than 10 m/s²** |
| After one failure | Should keep at least half of the performance |
| Behavior | The car stays stable |

### Remote Stop System, RSS (DT.3.3)

Each car has the same standard system. For 2027 it is a set from Gross-Funk
GmbH (RS.1.1.1): a Control Box, a Vehicle Module, and the Remote Stop Relay in
that module. The North American event needs the North American version of
all parts (RS.1.3.1).

| Button or event | Effect |
|-----------------|--------|
| **Stop** | The module opens the Shutdown Circuit |
| **Go** | The selected mission may start |
| The radio signal or the supply is lost | The relay opens (RS.1.1.3) |

- **Antenna:** no part covers it, and no other antenna is near it
  (DT.3.3.3).
- **CAN (RS.1.2):** the module sends CANopen messages with the buttons, the
  radio quality and a warning 200 ms before a signal loss opens the relay.
  Its status message comes each 30 ms. On the bus of the energy meter, it
  uses node 0x011 at 500 kbit/s.
- **Go signal (RS.1.2.8):** button K2 or K3, through CAN or a digital output.
- **Race mode (RS.1.3):** the officials give the team a race key for each
  run. The car needs one toggle switch for each of the three race modes,
  near the mission indicator. The race position has the mark "R".
- **Data logger:** the 2027 version of the document has no logger. The 2026
  version had one.

---

## Shutdown Circuit (DT.4)

The Shutdown Circuit of a driverless car also has these relays.

### Driverless System Relay (DT.4.1)

- It is normally open. Without good checks of the Driverless System, the
  Shutdown Circuit stays open.
- DO.2.3.1 gives the conditions:
    - **Manual Mode:** the manual mission is selected, and the system knows
      that the DSB cannot brake.
    - **Driverless Mode:** the crew selected a driverless mission, the DSMS is
      ON, and the brake pressure is sufficient. So the brakes are on.

### Remote Stop Relay (DT.4.2)

- It is in series with the Shutdown Buttons.
- In Manual Mode, a normally closed relay makes a path around it. The DSMS
  supplies that relay directly. The relay has a certified contact, forcibly
  guided or mirrored, in series with the DSMS.

### Emergency Brake System Relay (DT.4.3)

- It is a mechanical relay (new in 2027) that opens when it fails.
- It starts the EBS when the Shutdown Circuit opens.
- Its coil is in parallel with the Isolation Relays.

---

## Wireless links (DO.2.2)

- From the start line to the finish line, no wireless signal may go to the
  car. Telemetry from the car is permitted.
- In all driverless operation, only the Remote Stop Control Box may send a
  command to the car.
