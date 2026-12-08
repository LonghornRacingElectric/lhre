# FMU runtime

`plant.py` owns the FMI instance, verifies SI interfaces and artifact identity,
and maps driver commands. It releases the instance on a rejected step and
keeps simulation time at the last accepted step.

`brakes.py` holds the brake model without ROS or FMI imports: the regen cap
and the spring brake on the FMU's one friction pedal, their sizing from the
FMU's vehicle file, and the stand-in for the car's safety loop that decides
when the spring brake fires.

`sensors.py` holds the IMU and wheel-speed error model without ROS or FMI
imports: the seeded startup bias and white noise from `vehicle.yaml`, the
wheel scale and noise, and the IMU mount that sets both the FMU's parameters
and the `imu` frame.

`joints.py` maps each accepted step's viewer outputs (body roll, pitch and
heave, steer, wheel spin, spring length) onto the joints `vehicle_scene`
draws, with stand-ins for an artifact that lacks some, without ROS imports.
Spring travel has no stand-in; `JointTracker.published` leaves it out.

`sim_node.py` adapts that plant to the shared ROS clock/odometry/TF interface.
It also accepts an external Gazebo clock without publishing another clock.
In Gazebo EKF mode it publishes time-aligned IMU and wheel-speed readings
and the static `base_link -> imu` transform. In every mode it publishes the
viewer's joints on `/lhr/vehicle/joint_states`.
It applies command expiry, feeds the safety loop the stack's heartbeat,
emergency and mission status, and publishes the build manifest. It does not
implement another vehicle model. See the [package guide](../README.md) for
builds, parameters and limitations.

`timing_report.py` collects accepted-step compute times and Gazebo pose-age
observations. It requires measured gate-speed motion and all selected sensor
streams before it can report timing acceptance.
