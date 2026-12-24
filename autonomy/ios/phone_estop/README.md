# Phone e-stop app

This iPhone app stops, arms and starts Orion through BEVO
([#396](https://github.com/LonghornRacingElectric/lhre/issues/396)). It speaks
the [phone e-stop messages](../../docs/plans/phone-estop-protocol.md), version 1.
That page decides the bytes, the states and what the screen may say.

**It is for tests and demos of Orion only. It is not the competition stop
system.** Nobody has tested it on a real phone or on the car yet. Do not use it
as the only way to stop a car. See [what is not tested](#not-tested).

## What the operator sees

The screen shows the state of the car, and one thing to do next. **STOP** is
always at the bottom, in the same place, also over the setup screen and over
the share sheet of iOS.

| Control | How it works |
| --- | --- |
| STOP | Acts when the finger lands, not when it lifts. It repeats until BEVO confirms it |
| Slide to arm | Slide to the end, then release. To release earlier does nothing |
| Hold for Go | Hold for 1 s. To release earlier does nothing. The app offers it only when the mission is `READY` |

If somebody else changes the state during a slide or a hold, that gesture
sends nothing. An empty space separates these controls from STOP, so that a
finger that misses STOP does not land on Go.

| The screen says | What it means |
| --- | --- |
| `STOPPED`, `ARMED`, `GO` | The state of BEVO, not older than BEVO's `max_age_ms`. `STOPPED` does not say that the wheels stand still. In Gazebo it came about 1 s before the car stood still |
| `STOPPING` | BEVO stopped the car, but the car does not show it yet: the mission is `DRIVING` or the relay is `CLOSED`. The app marks that value and does not offer Arm |
| `STOP IS ON` | BEVO stopped the car, but the car does not report its mission or its relay. Look at the car. Orion always shows this until BEVO can read these values |
| `THE CAR MAY STILL MOVE` | A Stop shows no effect after 1 s, or it did not leave the phone. Use another way to stop the car |
| `THE CAR DROVE WITHOUT A GO` | The car started to drive in `ARMED`, and no phone gave Go. BEVO stopped it |
| Filled orange or green panel | This phone has control: its heartbeats let the car move. The panel is empty if another phone has control, and the app shows the name of that phone |
| `NO LINK` | The last answer is too old. The app shows only the last state, in grey, with its age |
| `BEVO HAS STOPPED THE FEED` | This phone had control, and BEVO cannot have a new proof from it. It does not say that the car stopped |
| `STOP CONFIRMED` | BEVO answered this Stop |
| `STOP SENT, NOT CONFIRMED` | The app repeats Stop. BEVO did not confirm it yet |
| `STOP NOT SENT` | No Stop left the phone. The next line says why, for example that the phone has no key |
| `ARM WAITS FOR BEVO` | The link is not steady yet. If it stays, the car drove at its last report and then became silent. BEVO refuses an Arm until the car reports another mission |
| `LINK OK` below STOP | BEVO answers this phone now |
| `LINK AGE`, `ROUND TRIP` | The greatest value of the last second |

## Behavior of the phone

- The phone sends heartbeats only while it has control and the app is in front.
  The control ends when the app leaves the front or a phone call connects. The
  operator must arm again.
- A timer on the main thread sends the packets. The main thread also handles
  STOP. If the screen freezes, no packet leaves, and BEVO stops the feed.
- While the phone has control or repeats a Stop, the screen stays on at full
  brightness. After that, the app sets the old brightness again.
- The top line shows the battery, the heat and Low Power Mode. iOS can suspend
  an app on a phone that is too hot.
- The setup screen has the address of BEVO, the key of this phone, a checklist,
  the logs, a white screen for direct sun and the end date of the build. It
  closes while a phone has the car armed, so each phone shows the car.
- The private key is in the Secure Enclave. A build for a phone contains no
  code that can make a software key. If you delete the app, or install it from
  a different team, the app makes a new key and the phone needs a new pairing.
  Until then, BEVO does not answer it.

## Action Button

The app has an App Shortcut with the name **Stop the car**. To use it, open
Settings, Action Button, Shortcut. Then select **Stop the car**. iOS runs it
after a press and hold, so it is slower than STOP on the screen. Use it as a
second way to stop, not as the first.

The shortcut works in the background and does not open the app. It says whether
BEVO confirmed the Stop within 5 s. After that, the app continues to repeat the
Stop for as long as iOS lets it run.

| The app is | What happens | How we know |
| --- | --- | --- |
| In front | The app sends Stop | Simulator test: the first STOP after 0.1 s |
| In the background | iOS wakes the app, and it sends Stop. The app stays in the background | Simulator test: 0.1 s |
| Not running | iOS starts the app in the background, and it sends Stop | Simulator test: 1.3 s. A phone can be slower |
| On a locked phone | The shortcut needs no unlock (`alwaysAllowed`) | [Apple's documentation](https://developer.apple.com/documentation/appintents/intentauthenticationpolicy). Not tested |
| Closed by a swipe in the app switcher, or in Guided Access | Unknown. Apple's documentation does not say | Not tested |

The simulator has no Action Button. The tests start the shortcut without it, so
the times do not include the press and hold.
Test each row on your phone before you trust it.

## Run it

You need a Mac with Xcode 27 and nothing else. Open
`PhoneEstop.xcodeproj`, select a simulator and click Run.

### On your iPhone, with a free Apple account

The phone needs iOS 26 or newer.

1. Copy `Config/Local.example.xcconfig` to `Config/Local.xcconfig`. Set
   `BUNDLE_ID` to a name that only you use, and delete the line with
   `DEVELOPMENT_TEAM`. Git ignores this file.
2. In Xcode, open Settings, Apple Accounts. Add your Apple account.
3. Connect the iPhone with a cable. On the phone, tap Trust.
4. On the phone, open Settings, Privacy & Security, Developer Mode. Turn it on.
   The phone restarts.
5. In Xcode, select the project, the target `PhoneEstop`, then Signing &
   Capabilities. In Team, select your name with "(Personal Team)".
6. Select your iPhone at the top of the window and click Run.
7. The first start fails. On the phone, open Settings, General, VPN & Device
   Management. Select your account and tap Trust. Click Run again.

Step 5 writes your team into `project.pbxproj`. Do not commit that change. Copy
the value to `DEVELOPMENT_TEAM` in `Local.xcconfig`, then undo the change.

A free account signs a build for 7 days. After that, click Run again. The key
stays on the phone if you do not delete the app.

### Without a car

[`tools/bench_checker.py`](https://github.com/LonghornRacingElectric/lhre/blob/main/autonomy/ios/phone_estop/tools/bench_checker.py)
plays BEVO on a computer with the
[reference checker](../../ros2/src/lhr_phone_estop/README.md). It moves
nothing. It needs Python 3.10 or newer with `cryptography`.

1. Connect the phone and the computer to the same tailnet.
2. Start the bench with the tailnet address of the computer:
   `python3 tools/bench_checker.py --bind <address> --port 47990 --max-age-ms 500`
3. On the phone, open SETUP. Enter the same address and port.
4. Send the public key from the setup screen to the computer. Type
   `pair <your name> <key>` in the bench.
5. Slide to arm. Type `mission READY` for Go. The start of the script lists the
   other commands: lose the link, restart, stop from a second phone.

500 ms is a value for this bench only.
[#200](https://github.com/LonghornRacingElectric/lhre/issues/200) decides the
value for the car.

## Test it

CI does not build this app, because it has no Mac. Run the tests by hand
before you merge a change.

```bash
cd EstopCore
swift test                                  # the logic, without Python
ESTOP_PYTHON=<python> swift test            # also against the Python reference
cd ..
xcodebuild test -project PhoneEstop.xcodeproj -scheme PhoneEstop \
  -destination 'platform=iOS Simulator,name=iPhone 18 Pro'
```

`<python>` is a Python with `cryptography`. The logic tests compare the bytes
with the fixed vectors, play random events against a second set of rules, and
run the same events through `phone.py`. The UI tests play the operator in the
simulator, and check on each screen that nothing overlaps or leaves the screen.

Two environment variables of `xcodebuild` add more:

- `TEST_RUNNER_ESTOP_BENCH=47990,47991` runs the app against
  `bench_checker.py --port 47990 --control 47991 --max-age-ms 500`.
- `TEST_RUNNER_ESTOP_SHOTS=<folder>` saves a picture of each screen and state.
  Look at them after a change of a view.

The DEBUG screen measures the time of a signature and how late the packets
leave. Send us these numbers from a real phone.

## Logs

The app writes one file for each session, in the phone's half of the
[#200 log](../../docs/plans/phone-estop-protocol.md#logs-for-200). Each line is
one JSON record. The setup screen shares the files. The app keeps the newest 30.
`t_ns` is the phone's own clock. It does not agree with the clock of BEVO.

## Folders

| Folder | Contents |
| --- | --- |
| `EstopCore/` | Swift package with the packets, keys, logic, link and log, and the words of the main screen. It has no views, so `swift test` runs it on a Mac |
| `App/` | The views, the two windows, the main-thread timer and the shortcut |
| `UITests/` | `Screen` needs iOS 26, `Intent` needs iOS 27 |
| `tools/` | Python scripts that connect the reference to the tests |
| `Config/` | Build settings |

STOP is in its own window above all others. That is why a sheet cannot hide it.
The setup screen has its own number keys, because the keyboard of iOS would lie
over that window.

The main screen always uses the largest text that fits. The setup screen follows
the text size of iOS.

## Not tested

- A real iPhone: signing time in the Secure Enclave, heat, battery, brightness
  and gloves.
- Cellular, Tailscale on a phone, and a change between Wi-Fi and cellular.
- A phone call, Guided Access and the Action Button.
- BEVO. The tests use the Python reference. The simulator also controlled the
  car in Gazebo on another computer
  ([results](../../docs/plans/phone-estop-protocol.md#not-proven-yet)).
- TestFlight. The app has no signing team yet. TestFlight does not tell an app
  its end date, so the app then shows 90 days after the build.
