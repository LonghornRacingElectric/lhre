# lhr_teleop_page

The web page of the person who drives the car from the pits
([#437](https://github.com/LonghornRacingElectric/lhre/issues/437)). It shows the camera of
the car, and it sends the wheel and the pedals of the operator. The laptop needs only Chrome
and `ssh`, and no ROS.

**Only for tests.** The rules do not allow teleop at a competition (DO.2.2).

The page decides nothing about safety. [`teleop_bridge`](../lhr_teleop/README.md) runs on the
car and holds the limits: the speed cap, the steering rate and the stop for old commands. The
stop button, the phone e-stop and `safety_node` work as in every other mission.

## What exists

The page drives the car in Gazebo, also over a link with a delay and lost packets
([results](#what-stops-the-car)). Nobody has used it with the real car or with a real wheel yet.

- **The video from the car.** `teleop_page` can send the picture itself, in VP8 with at most
  1.5 Mbit/s from the CPU. That is enough for the simulation. The hardware encoder of the
  Jetson is [#441](https://github.com/LonghornRacingElectric/lhre/issues/441). The page also
  takes the picture of a [MediaMTX](#the-picture-from-mediamtx) server.
- **The limits of time** in [`drive.js`](https://github.com/LonghornRacingElectric/lhre/blob/main/autonomy/ros2/src/lhr_teleop_page/web/drive.js)
  are first values. The drives with a delay
  ([#440](https://github.com/LonghornRacingElectric/lhre/issues/440)) and the real link
  ([#443](https://github.com/LonghornRacingElectric/lhre/issues/443)) give the real ones.

## Use

1. Start the stack with the page.
   - On the car: `ros2 launch lhr_jetson car.launch.py teleop:=true`
     ([how](../lhr_jetson/README.md#teleop)).
   - In Gazebo: `./scripts/run_gazebo_demo.sh mission:=teleop` with the arguments of
     [the Gazebo page](../lhr_gazebo/README.md#teleop).
2. On the laptop, connect the port of the page: `ssh -L 8790:localhost:8790 <car>`. Skip this
   step when the browser runs on the same computer.
3. Open `http://localhost:8790` in Chrome.
4. Connect the wheel, and press one of its buttons. The browser hides a wheel until then.
5. Click **Set up the wheel**, and show the page the four controls. The browser remembers them
   for this wheel.
6. Press each pedal once, down and up.
7. On the car, select the mission `teleop`.
8. Click **Take control**. Keep your feet off the pedals until the car drives.

The steering bar under the picture shows two things. The blue bar is the angle that the car got.
The white line is the wheel. They differ while the car limits the steering rate.

The color of the dash is the state, as in the phone e-stop app:

| Color | Meaning |
| --- | --- |
| Grey | No link, or something is missing: the wheel, its setup, the picture |
| Blue | Nobody has control |
| Orange | The operator has control, and the car waits |
| Green | The car follows the operator |
| Red | The car stops. The reason is also over the picture |

## What stops the car

The page sends a command each 33 ms. It sends one stop and then no more commands when something
is wrong. `teleop_bridge` stops the car after 0.25 s without a command, so a lost stop does not
matter.

| What happens | When the page stops | Who can drive again |
| --- | --- | --- |
| The operator presses the brake pedal, also with the throttle down | At once | The same operator, with the throttle |
| Escape, or **Stop and release** | At once | After **Take control** |
| The wheel goes away | At once | After the pedal check and **Take control** |
| The operator changes to another tab or program that hides the page | At once | After **Take control** |
| No new picture for 0.5 s | After 0.5 s | The same operator, when the picture is back |
| The pictures come more than 0.5 s later than the fastest one | With the first late picture | The same operator, when the picture is on time |
| The round trip of the commands is longer than 0.5 s | With the first such message | The same operator, 1 s after the last such message |
| No message from the car for 1 s | After 1 s. The car stops earlier, because it gets no commands | After **Take control** |

After each gap in the commands, `teleop_bridge` waits until the throttle is released. So a car
never starts by itself because the picture came back.

We drove the page in Gazebo with a scripted driver in a second container. The link had a delay
of 40 ms ± 10 ms each way and lost 1% of the packets. In 13 drives at 1.4 m/s, one of them a
full lap of 157 m, the car stayed within 0.1 m of the centerline and touched no cone. The script
steers with the true position of the car, so a person who sees only the picture will be worse.

Each drive ended when something broke at 1.4 m/s:

| What broke | Drives | Command is zero after | Way to standing in Gazebo | The same at real time |
| --- | --- | --- | --- | --- |
| The camera process was killed | 5 | 0.79 s to 0.84 s | 0.9 m to 1.0 m | 1.3 m |
| The link was cut | 4 | 0.55 s to 0.74 s | 0.7 m to 0.9 m | 0.9 m to 1.2 m |
| The link was slowed to 300 kbit/s, which is less than the picture needs | 4 | 0.8 s to 2.1 s | 1.0 m to 2.3 m | 1.3 m to 3.1 m |

Gazebo ran at 0.71 to 0.74 of real time, and the limits of the page run in real time. So the last
column is the way of a car that drives 1.4 m/s in real time. The last 0.2 m are the braking of
the simulated car. Orion's brakes are not measured yet.

A slow link takes longest, because the pictures get old step by step. Until the stop they are
less than 0.5 s later than the fastest one.

## What the page cannot see

- **How old the first picture is.** The clocks of the car and the laptop are not the same. So the
  page knows when the pictures get later, but not how late the first one was. The round trip
  needs no common clock, but it has only the link in it, and not the camera and the encoder.
  Before you take control, wave a hand in front of the camera.
- **A wrong side.** The setup believes the operator. Turn the wheel before the car drives, and
  look at the steering bar.
- **A picture that the camera itself repeats or holds back.** For the page, that is a new picture.

## The link

| Path | Protocol | Why |
| --- | --- | --- |
| The page, and the start of each connection | HTTP on `127.0.0.1`, through `ssh` | The login of the car is the login of the page. Chrome also gives a wheel only to `https` and `localhost` |
| Commands up, state down | WebRTC data channel, without order and without repeats | A lost command never holds up a newer one |
| Picture | WebRTC, started with WHEP | It drops old pictures and does not queue them |

WebRTC goes over UDP, directly between the two computers and not through `ssh`. Both must reach
each other, as on one network or in Tailscale. There is no STUN or TURN server.

- **Only one page has control.** A second page gets "Another page has control" until the first
  one is silent for 2 s. Each page can show the picture.
- **Other web pages cannot use the port.** The server refuses a request with another `Origin` or
  another `Host` name.
- **The first message of a page counts as sent when it arrives.** So the stamps on
  `/lhr/teleop/command` never go back when another laptop takes over.

### The picture from MediaMTX

MediaMTX speaks WHEP, as `teleop_page` does. We tried version 1.23.0 on one computer: it showed
an H.264 test picture of 1280 x 720 at 30 pictures each second. When the source of the picture
died, the page stopped the car, and it connected again by itself.

1. Set the parameter `video_url` of `teleop_page` to `http://localhost:8889/<path>/whep`. The
   launch files have no argument for it.
2. Connect that port too: `ssh -L 8790:localhost:8790 -L 8889:localhost:8889 <car>`.

## Parameters of `teleop_page`

| Parameter | Default | Meaning |
| --- | --- | --- |
| `port` | `8790` | Port on `127.0.0.1`. The node ends when it is in use |
| `max_speed` | `1.4` | Speed in m/s for the throttle at its end. The launch files give the same value to `teleop_bridge` |
| `image_topic` | `/lhr/sensor/zed2i/left/image_rect` | `rgb8`, `bgr8`, `rgba8` or `bgra8`. The node reads it only while a page shows it |
| `video_url` | empty | Address of another WHEP server. Then the node reads no image |

It publishes `/lhr/teleop/command`. It reads the mission, the state of `teleop_bridge`, the
safety status, the speed and the steering command, only to show them. A value that is older than
1 s disappears from the page.

When `teleop_page` dies, the commands end, and `teleop_bridge` stops the car.

## Why Python

The nodes of the car are in C++
([ADR-020](../../../../docs/architecture/020-cpp-node-packages.md)). This one is not, because
Ubuntu 24.04 has no WebRTC library for C++, and it has `aiortc` for Python. The node runs only
in tests, and nothing in it has to be on time: a late command is a stop in `teleop_bridge`.

The page is plain HTML and JavaScript modules, without packages and without a build.

## Code layout

| File | What it does |
| --- | --- |
| `lhr_teleop_page/teleop_page.py` | The node: topics and parameters |
| `lhr_teleop_page/server.py` | The web server and the WebRTC connections. No ROS |
| `lhr_teleop_page/messages.py` | Checks each message of the page |
| `lhr_teleop_page/client.py` | A page without a browser, for tests |
| `web/drive.js` | When the page sends commands, and what it says |
| `web/inputs.js` | The setup of the wheel, and its values |
| `web/link.js`, `web/app.js` | The connections, and the screen |
| `package.json` | Tells Node that the `.js` files are modules. The page has no packages |

## Tests

- `test/*.test.mjs`: each reason to stop and its time limit, the words on the screen, and wheels
  with different axes. Run `node --test test/*.test.mjs`.
- `test_messages.py`, `test_server.py`: bad messages, the order of the commands, two pages, several
  viewers, and requests from other web pages and other computers. They use real WebRTC connections.
- `test_teleop_page.py`: messages to topics and back, and the camera.
- `test_car_launch.py` in [`lhr_jetson`](../lhr_jetson/README.md#tests): a person drives the fake
  car through this server.
- `e2e/browser.py`: the page in a real Chrome with a scripted wheel. It checks the setup, a drive
  and each stop with its time, also for a hidden page and a slow link. It needs Chrome and no ROS. Run it in this folder:

  ```bash
  PYTHONPATH=. python3 e2e/browser.py --pictures /tmp
  ```

CI runs the first and the last one in the job `Teleop page`, and the others in
`Autonomy (colcon)`.
