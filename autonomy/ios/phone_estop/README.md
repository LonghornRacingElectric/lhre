# Phone e-stop app

This iPhone app stops, arms and starts Orion through BEVO
([#396](https://github.com/LonghornRacingElectric/lhre/issues/396)). It speaks
the [phone e-stop messages](../../docs/plans/phone-estop-protocol.md), version 1.
That page decides the bytes, the states and what the screen may say.

**It cannot stop or start Orion today.** The app is one end of the path. The other
end, on the car, does not exist yet. See [what is missing](#what-is-missing).

**It is for tests and demos of Orion only. It is not the competition stop
system.** It ran on one real iPhone against a simulated car, never on Orion. Do
not use it as the only way to stop a car. See
[the results](#results-on-a-real-iphone) and [what is not tested](#not-tested).

## What is missing

Each of these parts must exist before the app works on Orion.
[#396](https://github.com/LonghornRacingElectric/lhre/issues/396) has the
checklist with the current state. In the simulator, `bench_checker.py` or the
Gazebo launch takes the place of the first four parts. So a run in the simulator says
nothing about them.

| Part | Without it | Team | Issue |
| --- | --- | --- | --- |
| The checker on BEVO, with the key list and the network access | Nobody listens to the phone | Telemetry | [#659](https://github.com/LonghornRacingElectric/lhre/issues/659) |
| The hardware timer and the relay | BEVO cannot stop the car | ELC | [#357](https://github.com/LonghornRacingElectric/lhre/issues/357) (requirements), [#660](https://github.com/LonghornRacingElectric/lhre/issues/660) (build) |
| Messages between BEVO and the Orin | Go does not reach the car. The screen shows `Stop is on` and cannot say more | Autonomy, ELC, telemetry | [#661](https://github.com/LonghornRacingElectric/lhre/issues/661), [#360](https://github.com/LonghornRacingElectric/lhre/issues/360) |
| The launch file of the car, with `auto_go` off and the safety heartbeat on | The car can start with no Go from the phone | Autonomy | [#652](https://github.com/LonghornRacingElectric/lhre/issues/652) |
| A link that does not drop | 5G alone stopped the car by mistake in 3 of 3 drives | Autonomy, telemetry | [#662](https://github.com/LonghornRacingElectric/lhre/issues/662) |
| The age limit `max_age_ms` | It has no default, so the checker does not start | Autonomy | [#200](https://github.com/LonghornRacingElectric/lhre/issues/200) |
| A reset of the mission without a laptop | After each Stop, a person needs a laptop before the next run | Autonomy | [#653](https://github.com/LonghornRacingElectric/lhre/issues/653), [#661](https://github.com/LonghornRacingElectric/lhre/issues/661) |
| TestFlight on the team's Apple account | Each phone needs a Mac with Xcode, and a new build after 7 days | Autonomy | [#396](https://github.com/LonghornRacingElectric/lhre/issues/396) |
| A review of the message format by telemetry and ELC | It can still change, and then the app must change too | Telemetry, ELC | [#396](https://github.com/LonghornRacingElectric/lhre/issues/396) |

Then prove it, in this order: on the bench
([#396](https://github.com/LonghornRacingElectric/lhre/issues/396)), on stands
([#432](https://github.com/LonghornRacingElectric/lhre/issues/432)), at the test lot
([#444](https://github.com/LonghornRacingElectric/lhre/issues/444)) and with the car
rolling ([#448](https://github.com/LonghornRacingElectric/lhre/issues/448)).

## What the operator sees

The screen shows the state of the car, and one thing to do next. **STOP** is
always at the bottom, in the same place, also over the setup screen and over
the share sheet of iOS. Each part of the screen keeps its place. Only the color,
the words and the control change. A notice or a fault takes the place of the picture
of the car.

The main screen says "Orion" for the car and its computer. Only the setup screen and
this page also use BEVO, the computer on Orion that stops the car.

| Control | How it works |
| --- | --- |
| STOP | Acts when the finger lands, not when it lifts. It repeats until BEVO confirms it |
| Slide to arm | Slide to the end, then release. To release earlier does nothing |
| Hold for Go | Hold for 1 s. To release earlier does nothing. The app offers it only when the car reports Ready for at least 5 s and the relay is not Open |

If somebody else changes the state during a slide or a hold, that gesture
sends nothing. An empty space of 48 points or more separates these controls from
STOP, so that a finger that misses STOP does not land on Go.

| Color | What it means |
| --- | --- |
| Blue | BEVO stops the car |
| Orange, green | This phone has control: its heartbeats let the car move. Orange is armed, green is after Go |
| Light grey, dark text | Another phone has control. The app shows its name |
| Dark red | A Stop is not confirmed, the car does not show it, or the car reports an emergency |
| Dark grey, pale car | No link |

The color is never the only sign. Each state also has its own word and its own
symbol.

| The screen says | What it means |
| --- | --- |
| `Stopped`, `Armed`, `Go` | The state of BEVO, not older than BEVO's `max_age_ms`. `Stopped` does not say that the wheels stand still. In Gazebo it came about 1 s before the car stood still |
| `Driving`, `Finished`, `Emergency` | What the mission manager of the car reports after an Arm or a Go. After a Stop, the mission stays Emergency until a person resets it. The right order is Stop, reset, Arm, Go. An Arm before the reset shows `Emergency`, not `Armed`, and says that Orion needs a reset. `Finished` is the end of the mission manager. Press STOP, then restart the mission software before the next run |
| `Stopping` | BEVO stopped the car, but the car does not show it yet: the mission is Driving or the relay is Closed. The app marks that value and does not offer Arm |
| `Stop is on` | BEVO stopped the car, but the car does not report its mission or its relay. Look at the car. Orion always shows this until BEVO can read these values |
| `Stop sent` | The app repeats Stop. BEVO did not confirm it yet |
| `Not sent` | No Stop left the phone. The next line says why, for example that the phone has no key |
| `No link` | The last answer is too old, or the link came back less than 1 s ago. The next line says what the app last saw, and when. The mission and the relay are Unknown |
| `Stop the car another way.` | A Stop shows no effect after 1 s, it did not leave the phone, or the link broke while the car could move |
| `Press STOP too.` | The link broke while the car was armed or in Go. The app repeats a Stop until BEVO answers, so it can still arrive |
| `Orion should stop by itself, but this phone cannot see it.` | This phone had control, and BEVO cannot have a new proof from it. It does not say that the car stopped |
| `Your phone gave up control.` | The app was not in front, a phone call connected, or an Arm got no answer in 2 s. The app told BEVO, and BEVO stopped the car at once. On the other phones, the line has the name, for example `sam's phone gave up control.` |
| `This phone gave up control.` | BEVO still names this phone, but the app does not hold the car, for example after a restart of the app. BEVO stops the car at its age limit |
| `Orion drove without a Go from a phone.` | The car started to drive, and no phone gave a Go for that drive. BEVO stopped it |
| `The relay opened.` | The relay opened while a phone had control. BEVO stops the car, so that it cannot move when the relay closes again |
| `Orion did not start in time.` | The car did not report Driving in the 5 s after a Go. BEVO stopped it. If the car is silent, the app says `Orion reported no start in time.` |
| `Go in 3 s` | The rules allow a Go only after 5 s in Ready ([why](../../docs/plans/phone-estop-protocol.md#the-time-in-ready-before-a-go)). The time starts again after another mission, after an unknown mission and after a lost link. An Arm does not start it again |
| `Waiting for the relay to close.` | The mission is Ready, but the car cannot move while the relay is Open |
| `Reset Orion before you arm.` | The mission is Emergency. BEVO accepts an Arm, but the mission manager waits for a reset. So the slider stays |
| `Look at Orion before you arm.` | The car does not report its mission or its relay. Nobody measured whether it stands still |
| `You cannot arm yet.` | The next line gives the reason. A new link must be steady for 2 s, also after a clock error of BEVO. Or the car drove at its last report and then became silent. Then BEVO refuses an Arm until the car reports another mission. Or the mission is Finished. BEVO accepts an Arm then, but the car cannot start again before a restart of the mission software |
| `Orion did not answer.` | An Arm or a Go got no answer in 2 s. BEVO can have it, so look at the car |

`No link` comes at once, and it goes only when BEVO answered for 1 s without a break.
A break in that second starts it again. Without this rule, the screen changes several
times in each second on a bad link, and nobody can read it. In a replay of the log of
one bad link, it changed 764 times in 4 min 40 s without the rule and 51 times with it.

- The whole screen waits together, also the line below STOP and the control.
- Only the screen waits. The phone sends the same packets, and it keeps or ends its
  control as before.
- STOP does not wait. It works in that second, and the answer to it shows at once.
- The first answer after the start of the app shows at once.

The line below STOP says whether STOP can arrive, or what BEVO said about it:

| The line below STOP | What it means |
| --- | --- |
| `Connected to Orion` | BEVO answers this phone now |
| `Stop received` | BEVO answered this Stop. It does not say that the car stands still |
| `Not confirmed`, `May not reach Orion` | BEVO did not answer this Stop, or the screen says `No link` |
| `This phone cannot send a STOP`, `STOP did not leave this phone` | The phone cannot send. The screen says why |

## Behavior of the phone

- The phone sends heartbeats only while it has control and the app is in front.
  The control ends when the app leaves the front or a phone call connects. The app
  tells BEVO with its next packet, and BEVO stops the car
  [at once](../../docs/plans/phone-estop-protocol.md#a-phone-that-gives-up-control). If
  iOS stops the app before that packet leaves, BEVO stops the car at its age limit. The
  operator must arm again.
- A timer on the main thread sends the packets. The main thread also handles
  STOP. If the screen freezes, no packet leaves, and BEVO stops the feed.
- While the phone has control or repeats a Stop, the screen stays on at full
  brightness. After that, the app sets the old brightness again.
- A white label at the top warns about a low battery, a hot phone and Low Power
  Mode. iOS can suspend an app on a phone that is too hot.
- The same label warns 2 days before the end of the build, for example `App ends
  today`. After the end, iOS does not open the app. If the phone also has a problem,
  the label shows the worst one and the end. The setup screen shows all of them.
- The setup screen has the address of BEVO, the key of this phone, a checklist,
  the logs and the end date of the build. It closes while a phone has the car
  armed, so each phone shows the car. Its Debug screen has the link numbers:
  the link age and the round trip, each with the greatest value of the last
  second.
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
`PhoneEstop.xcodeproj`, select a simulator and click Run. To see the main screen
in each state without a run, open `App/Previews.swift` with the canvas.

The layout is for tall iPhones: 375 x 812 points or more, which is each iPhone
with Face ID. It is not for an iPhone with a Home button. The tests use
375 x 812, 402 x 874 and 440 x 956 points.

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
3. On the phone, open the setup screen. Enter the same address and port.
4. Send the public key from the setup screen to the computer. Type
   `pair <your name> <key>` in the bench.
5. Slide to arm. Type `mission READY`. The app offers Go 5 s later. Type
   `mission DRIVING` at most 5 s after the Go, or the bench stops the car. The start
   of the script lists the other commands: lose the link, restart, stop from a
   second phone.

500 ms is a value for this bench only.
[#200](https://github.com/LonghornRacingElectric/lhre/issues/200) decides the
value for the car.

## Test it

The CI job `Phone e-stop app (iOS)` runs the logic tests on a Mac, and builds the
app for a phone. It runs when a PR changes this folder,
[`lhr_phone_estop`](../../ros2/src/lhr_phone_estop/README.md) or the list of faults
in `lhr_safety`. The workflow `Phone e-stop app screens` runs the UI tests in the
simulator when a PR changes this folder. It does not stop a merge, because a slow Mac
can make a test fail
([tools/ci](../../../tools/ci/README.md#the-phone-e-stop-app-job)). So run the UI
tests on your own Mac before you give a new version to an operator. CI has no real
iPhone. To run all tests on your Mac:

```bash
cd EstopCore
swift test                                  # the logic, without Python
ESTOP_PYTHON=<python> swift test            # also against the Python reference
cd ..
xcodebuild test -project PhoneEstop.xcodeproj -scheme PhoneEstop \
  -destination 'platform=iOS Simulator,name=iPhone 18 Pro'
```

`<python>` is a Python with `cryptography` and `pytest`. The logic tests compare the bytes
with the fixed vectors, play random events against a second set of rules, and
run the same events through `phone.py`. The UI tests play the operator in the
simulator, and check on each screen that nothing overlaps or leaves the screen.

Two environment variables of `xcodebuild` add more:

- `TEST_RUNNER_ESTOP_BENCH=47990,47991` runs the app against
  `bench_checker.py --port 47990 --control 47991 --max-age-ms 500`.
- `TEST_RUNNER_ESTOP_SHOTS=<folder>` saves a picture of each screen and state.
  Look at them after a change of a view.

The Debug screen measures the time of a signature and how late the packets
leave. [The results](#results-on-a-real-iphone) have the numbers of one phone. Add
yours if you use another model.

## Logs

The app writes one file for each session, in the phone's half of the
[#200 log](../../docs/plans/phone-estop-protocol.md#logs-for-200). Each line is
one JSON record. The setup screen shares the files. Its share sheet opens at full
height, because STOP covers the lower part. The app keeps the newest 30.
`t_ns` is the phone's own clock. It does not agree with the clock of BEVO.

## Folders

| Folder | Contents |
| --- | --- |
| `EstopCore/` | Swift package with the packets, keys, logic, link and log, and the words of the main screen. It has no views, so `swift test` runs it on a Mac |
| `App/` | The views, the two windows, the main-thread timer, the shortcut, the fonts and the pictures |
| `UITests/` | `Screen` needs iOS 26, `Intent` needs iOS 27 |
| `tools/` | Python scripts that connect the reference to the tests |
| `Config/` | Build settings |

STOP is in its own window above all others. That is why a sheet cannot hide it.
The setup screen has its own number keys, because the keyboard of iOS would lie
over that window.

[`App/Theme.swift`](https://github.com/LonghornRacingElectric/lhre/blob/main/autonomy/ios/phone_estop/App/Theme.swift)
has each number of the design, for a screen of 402 x 874 points. One scale fits it
to the other phones. The main screen does not follow the text size of iOS, because
larger text would push STOP and the controls out of their places. Its smallest text
is 18 points on a screen of 402 points. The setup screen follows the text size and
scrolls.

The fonts are Montserrat and Urbanist, as on longhornracing.org. Their licenses (SIL
Open Font License) are in `App/Fonts`. The picture of the car is a Blender
render of the team's 3D model of Orion.

## Results on a real iPhone

One evening (12/24/2026) with one iPhone 15 Pro. `bench_checker.py` played BEVO on
a laptop with `--max-age-ms 500`, and a script played the car. The phone reached
the laptop through Tailscale, first on home Wi-Fi and then on 5G.

| What we measured | Result |
| --- | --- |
| Signature in the Secure Enclave, 200 of them | Median 4.6 ms, largest 5.7 ms. The app needs one each 50 ms |
| How late the packets leave | At most 0.32 ms |
| From STOP to the answer of the checker | 0.25 s to 0.44 s |
| From Arm or Go to the answer | 0.02 s to 0.2 s |
| Control Center opens, or the phone locks, during a drive | The app gives up control and the car stops. It does not start again by itself |
| Round trip, Wi-Fi and 5G | About 20 ms and 78 ms |

- **5G is not good enough as the only link.** Each of the three drives on 5G (283 s
  in total) ended in a false stop. The longest gap was 5.9 s.
  [#200](https://github.com/LonghornRacingElectric/lhre/issues/200) has the numbers.
- **Other traffic on the phone breaks the link.** While Xcode copied files from the
  phone, the round trip was about 400 ms. Close Xcode before you drive.
- **A swipe up to go home can press STOP**, because STOP is at the bottom of the
  screen. We keep this: an app that is not in front stops the car too.

This version is newer than the one that we tested. Two parts have run only in the
simulator: the immediate stop when the app gives up control, and the wait of 1 s
before a live link shows again. In the test, the car stopped about 0.4 s after the
app gave up control.

## Not tested

- Battery use, sunlight and gloves. The phone was only a little warm after about
  30 minutes.
- A modem on the car side, a phone that moves with a person at a track, and more
  than 13 minutes on one link.
- A phone call, Guided Access and the Action Button, also on a locked phone.
- A second real phone that stops the car.
- BEVO. The tests use the Python reference. The simulator also controlled the
  car in Gazebo on another computer
  ([results](../../docs/plans/phone-estop-protocol.md#not-proven-yet)).
- TestFlight. The app has no signing team yet. TestFlight does not tell an app
  its end date, so the app then shows 90 days after the build.
- AirDrop from the share sheet. The simulator does not have it. Save to Files
  works there.
