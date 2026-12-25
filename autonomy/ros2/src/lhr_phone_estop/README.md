# lhr_phone_estop

The reference checker for the phone e-stop
([#396](https://github.com/LonghornRacingElectric/lhre/issues/396)). It reads
the phone's packets and decides if the hardware timer gets a feed. The
[protocol page](../../../docs/plans/phone-estop-protocol.md) defines the bytes
and gives the reasons. This package is that page as code.

**Status: draft.** The rules for the latch, Go and the release of a Stop are
decided. The age limit is open, and the telemetry team and ELC have not
reviewed the page. Nothing here runs on the car. The telemetry team owns the
checker on BEVO.

## Why

Three programs must agree on the same bytes: the iOS app, the checker on BEVO
and the simulation. A page alone leaves room for three readings. So the
package has code that runs, and fixed bytes that each program can test against.

It has no ROS imports, no threads, no clock and no sleep. The caller passes
the bytes, the source address and a monotonic time. That makes each test
repeatable and makes a port to another language a direct copy.

## Files

| File | What it holds |
| --- | --- |
| `lhr_phone_estop/packets.py` | The layouts, codes and parsers |
| `lhr_phone_estop/keys.py` | The key list, `phone_id` and the signature check |
| `lhr_phone_estop/checker.py` | **The checker.** Port this file to BEVO |
| `lhr_phone_estop/phone.py` | What the app sends and shows, without a screen |
| `lhr_phone_estop/udp.py` | A loop that reads one localhost socket into the checker |
| `lhr_phone_estop/sender.py` | `phone_estop_sender`, which plays the phone |
| `vectors/v1.json` | Fixed bytes for version 1 |
| `scripts/make_vectors.py` | Writes `vectors/v1.json` |

## Use the checker

```python
checker = Checker(parse_key_list(text), Config(max_age_ms=limit), now_ns, os.urandom)

reply = checker.handle(data, source, now_ns)  # bytes to send back, or None
decision = checker.poll(now_ns)               # immediately before each feed
if decision.feed:
    feed_the_timer()
```

- `Config` has no default for `max_age_ms`.
  [#200](https://github.com/LonghornRacingElectric/lhre/issues/200) picks it.
- `settle_ms` (2,000) is the time that a link must be fresh before an Arm. `ready_ms`
  (5,000) is the time that the car must be
  [`READY` before a Go](../../../docs/plans/phone-estop-protocol.md#the-time-in-ready-before-a-go).
  `go_ms` (5,000) is the time that the car has to
  [start after a Go](../../../docs/plans/phone-estop-protocol.md#a-go-that-starts-no-drive).
- `PhoneApp` counts the time in `READY` too, because a status does not carry it. If you
  change `ready_ms`, give the app the same number.
- `now_ns` must come from a monotonic clock that also counts while the computer
  sleeps. If it goes back, the checker latches Stop.
- Set `checker.car` to the newest state of the car. "Unknown" is the default,
  and the checker then refuses each Go. It also cannot see a car that
  [drives without a Go](../../../docs/plans/phone-estop-protocol.md#a-car-that-drives-without-a-go),
  or a relay that
  [does not open](../../../docs/plans/phone-estop-protocol.md#a-relay-that-does-not-open),
  [does not close](../../../docs/plans/phone-estop-protocol.md#a-relay-that-does-not-close)
  or [opens again](../../../docs/plans/phone-estop-protocol.md#a-relay-that-opens-while-bevo-feeds).
- Do not skip a report of the mission or the relay. Set `checker.car` for each one
  and call the checker before you set the next. The report between two drives shows
  that the second one needs a new Go. An open relay in one report stops the car. A
  break in `READY` starts the time before a Go again.
- Take the log records from `checker.records` and empty the list. The page has
  [the fields](../../../docs/plans/phone-estop-protocol.md#logs-for-200).
- The [port rules](../../../docs/plans/phone-estop-protocol.md#who-builds-what)
  also cover the loop around the checker.

## Test another program with the fixed bytes

`vectors/v1.json` has these parts. All byte strings are hex.

| Part | What to check |
| --- | --- |
| `keys` | Two keys, with the `phone_id` of each |
| `signature_checks` | Correct and wrong signatures of the ASCII text `sample`. The first is the answer in RFC 6979 |
| `phone_packets` | The fields and the bytes of each kind. Your signature will differ, but it must be correct for bytes 0 to 47 |
| `dropped_packets` | Packets that get no reply, with the reason |
| `status_packets` | The fields and the bytes of a status |
| `transcript` | Steps in order: time, mission, relay, packet, reply and decision. Give your checker the numbers in `random` as its random source |

The last steps of the transcript show a phone that
[gives up control](../../../docs/plans/phone-estop-protocol.md#a-phone-that-gives-up-control),
and the late `HELLO` packets that must change nothing.

**The keys in this file are published test keys.** They come from RFC 6979 and
RFC 5903, so everybody has the private halves. `parse_key_list` refuses them.

Do not edit the file. A change to the bytes needs a new version of the format.
`scripts/make_vectors.py` writes the file, and it needs `cryptography` 43 or
later. The checker and the tests also run on 41.0.7, the version in Ubuntu
24.04.

## Play the phone

`phone_estop_sender` sends to localhost only. It makes a throwaway key itself.
Keep the key folder outside the repo.

```bash
ros2 run lhr_phone_estop phone_estop_sender new-key ~/estop-keys ana
ros2 run lhr_phone_estop phone_estop_sender run ~/estop-keys ana --port 47396
```

Then type one step in each line, or pass them as
`--script "until can-arm, arm, until can-go, go"`.

| Step | Effect |
| --- | --- |
| `arm`, `go`, `stop` | Press the button. `arm` and `go` fail if the app does not offer them now. The app offers `go` only when it saw `READY` for 5 s and the relay does not read open. Until then, its screen shows the time that is left |
| `give-up` | End the hold, as the app does when it is not in front of the operator. The car stops with `RELEASED` |
| `wait 5` | Continue for 5 s |
| `drop 3` | Lose all packets in both directions for 3 s |
| `until can-go` | Continue until the app offers Go, for 120 s at most. In the same way, `can-arm`, `armed`, `go`, `driving` and `stopped` wait until the status shows them |

The sender ends after the last step. Its heartbeats end too, so an armed car
stops with `LINK_LOST`. `--log FILE` writes the phone's half of the #200 log.
[lhr_gazebo](../lhr_gazebo/README.md#phone-e-stop) shows it with the simulated
car.

## Tests

```bash
cd autonomy/ros2/src/lhr_phone_estop
PYTHONPATH=. python3 -m pytest test    # no ROS: needs pytest and cryptography
```

`test_flake8.py` and `test_pep257.py` need ROS. Ignore them on a computer
without it.

`test/estop_monitor.py` lists 13 rules that must always hold. For example:
only a valid Arm leaves the latch, and a feed never depends on a proof older
than the limit. It checks them after each step, and it shares no code with the
checker. `test/test_random_streams.py` drives it with two kinds of seeded
streams:

- **Hostile packets.** Any mix of kind, epoch, challenge and time, with
  copies, broken bytes and wrong keys.
- **Apps on a bad network.** Two or three phones, and people who press buttons.
  The network loses, delays, reorders, copies and holds packets. An attacker
  replays old ones. The app and the checker restart, and the clock goes back. An app
  gives up control. The test also looks into the app, so it finds a late packet that
  stops a car which the phone still holds.

The other tests cover each row of the state table, each byte of the layouts,
the headline after a Stop and the vectors. `test_packets.py` also compares the code with the tables on
the protocol page, so the page and the code cannot disagree.

These tests do not prove the radio link, the timing on BEVO, the Secure
Enclave or the relay. No phone and no car has run this.
