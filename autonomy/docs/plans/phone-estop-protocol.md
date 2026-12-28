# Phone e-stop messages (draft, version 1)

This page defines the bytes between the phone e-stop app and BEVO, and what
BEVO does with them
([#396](https://github.com/LonghornRacingElectric/lhre/issues/396)). It is
for the people who write the iOS app, the checker on BEVO and the hardware
timer. The reference checker and the fixed test bytes are in
[`lhr_phone_estop`](../../ros2/src/lhr_phone_estop/README.md).

This stop is for tests and demos of Orion only. The competition car needs the
standard Remote Stop System (DT.3.3). Its Remote Stop Control Box is the only
device that may send commands during a driverless run (DO.2.2).

The path on the car ([on-car architecture](on-car-architecture.md)):

```text
phone -> cellular -> BEVO checks the message -> BEVO feeds a hardware timer
      -> the timer opens a relay when it is not fed -> the car stops
```

## Decisions

Approved on 12/23. The marks **(a)**, **(b)** and **(c)** on this page show
where each decision acts.

| | Decision | Reason | What a change would cost |
| --- | --- | --- | --- |
| **(a)** | A lost link latches like Stop. The car needs a new Arm after the link returns. | A link that comes and goes must not release the brakes without a person. | One row of the state table and a few lines in the checker. No bytes. |
| **(b)** | Any paired phone can stop the car. Only one phone at a time, the active phone, can send Go. | More people can stop the car, and one person starts it. | One condition in the checker. No bytes. |
| **(c)** | Any paired phone may arm after a Stop that another person pressed. The app shows that person's name first. | A second phone with a flat battery must not hold the car. | A new command in the app and the checker. Version 1 reserves the codes. See [who may release a Stop](#who-may-release-a-stop). |

This page is still a draft, because the telemetry team and ELC have not
reviewed it. These points are open:

- The age limit. [#200](https://github.com/LonghornRacingElectric/lhre/issues/200)
  picks it ([the age limit](#the-age-limit)).
- The [CAN message](#what-the-can-message-must-carry) for Go, the mission, the fault
  and the mission reset.
- The telemetry team's agreement to
  [pairing with GitHub sign-in](#pairing-with-github-sign-in).

## Terms

| Term | Meaning |
| --- | --- |
| Checker | The program on BEVO that reads phone packets and decides if the timer gets a feed. |
| Feed | One pulse to the hardware timer. Feeds hold the relay closed. |
| Challenge | A random 8-byte number that BEVO puts in each status packet. |
| Proof | A signed phone packet that returns a challenge. |
| Age | The time since BEVO issued the challenge in the newest proof. BEVO measures it on its own monotonic clock. |
| Active phone | The phone whose Arm BEVO accepted. Only its packets hold the car. |
| Epoch | A number in each status packet. BEVO adds 1 at each change of state. |

## The rules in short

1. The car can move only while the active phone proves that the link is fresh.
2. A heartbeat keeps the car alive. It never arms the car and never grants Go.
3. Stop latches. Only a new Arm releases the latch.
4. Arm and Go are two separate commands from a person.
5. When the checker is not sure, it does not feed the timer.

## Packets

Each packet is one UDP datagram on the team tailnet. All integers are
unsigned and big-endian. Each layout has a fixed length, and the receiver
drops a packet of any other length.

Big-endian is the order of the key and signature bytes, so a packet has one
byte order. Fixed layouts have only one encoding, so both ends sign and check
the same bytes. Protobuf does not promise that.

### Phone to BEVO, 112 bytes

| Offset | Bytes | Field | Value |
| ---: | ---: | --- | --- |
| 0 | 4 | `magic` | `4C 48 52 45` (ASCII `LHRE`) |
| 4 | 1 | `version` | 1 |
| 5 | 1 | `kind` | See the table below |
| 6 | 2 | `reserved` | 0. BEVO drops other values |
| 8 | 8 | `phone_id` | The first 8 bytes of SHA-256 of the 65-byte public key |
| 16 | 4 | `session` | Random. New at each app start |
| 20 | 4 | `seq` | Adds 1 for each packet in a session |
| 24 | 4 | `epoch` | In `ARM` and `GO`: the epoch on the screen when the operator pressed. All packets of one press carry the same epoch. In other kinds: 0 |
| 28 | 4 | `action` | Adds 1 at each press of Stop, Arm or Go. All packets of one press carry the same number. A `HELLO` or a `HEARTBEAT` carries the number of the last press |
| 32 | 8 | `challenge` | The newest challenge, or 0 if the phone has none |
| 40 | 4 | `phone_ms` | Milliseconds on the phone's own clock. For logs only |
| 44 | 4 | `hold_ms` | Milliseconds from the arrival of that challenge to this packet. For logs only |
| 48 | 64 | `signature` | ECDSA over bytes 0 to 47 |

| `kind` | Name | Meaning |
| ---: | --- | --- |
| 1 | `HELLO` | "Send me the status. I do not hold the car." From the active phone, it [ends the control](#a-phone-that-gives-up-control) |
| 2 | `HEARTBEAT` | "I hold the car." It counts only from the active phone |
| 3 | `STOP` | Stop now, and latch |
| 4 | `ARM` | Release the latch. The sender becomes the active phone |
| 5 | `GO` | Start the mission |
| 6 | reserved | `RELEASE`, for a [stricter rule](#who-may-release-a-stop). BEVO drops it now |

The `seq`, `phone_ms` and `hold_ms` fields never decide if the car moves. They
serve the logs. `session` with `action` finds repeated Stops and
[late `HELLO` packets](#a-phone-that-gives-up-control). They never make the car
move.

### BEVO to phone, 64 bytes

BEVO sends one status packet in reply to each phone packet with a correct
signature. It sends the reply to the source address of that packet.

| Offset | Bytes | Field | Value |
| ---: | ---: | --- | --- |
| 0 | 4 | `magic` | `4C 48 52 45` |
| 4 | 1 | `version` | 1 |
| 5 | 1 | `kind` | 128 (`STATUS`) |
| 6 | 1 | `state` | 1 `STOPPED`, 2 `ARMED`, 3 `GO` |
| 7 | 1 | `reason` | Why the car last stopped: 1 `BOOT`, 2 `STOP`, 3 `LINK_LOST`, 4 `CLOCK`, 5 `NO_GO`, 6 `RELAY_OPENED`, 7 `GO_UNUSED`, 8 `RELEASED` |
| 8 | 8 | `phone_id` | The phone that this reply is for |
| 16 | 4 | `session` | Copied from the phone packet |
| 20 | 4 | `seq` | Copied from the phone packet |
| 24 | 4 | `epoch` | The current epoch. Random at boot |
| 28 | 2 | `max_age_ms` | The age limit in milliseconds |
| 30 | 1 | `refusal` | Why BEVO refused this Arm or Go. See below |
| 31 | 1 | `flags` | Bit 0: you are the active phone. Bit 1: BEVO accepts an Arm from you now. Bit 2: `state_by` names you |
| 32 | 8 | `challenge` | The newest challenge. Never 0 |
| 40 | 2 | `age_ms` | Age of the active phone's proof. 65535 if there is no active phone |
| 42 | 1 | `mission` | 0 unknown, 1 `OFF`, 2 `READY`, 3 `DRIVING`, 4 `FINISHED`, 5 `EMERGENCY` |
| 43 | 1 | `fault` | The `Fault` code of [`lhr_safety`](../../ros2/src/lhr_safety/README.md). 255 unknown |
| 44 | 2 | `orin_age_ms` | Time since the Orin's last heartbeat. 65535 unknown |
| 46 | 1 | `relay` | Measured relay: 0 unknown, 1 open, 2 closed |
| 47 | 1 | `stop_count` | How many different phones sent a Stop since the last Arm |
| 48 | 16 | `state_by` | The name of the phone that stopped the car or has control now, in ASCII. Zeros fill the rest |

`state_by` depends on the state and on what happened since the last Arm:

| What happened | `state_by` | `stop_count` |
| --- | --- | --- |
| One or more phones pressed Stop | The newest of them that is not the receiver. If the receiver was the only one, its own name | 1 or more |
| `LINK_LOST`, and nobody pressed Stop | The active phone whose link was lost | 0 |
| `RELEASED`, and nobody pressed Stop | The active phone that gave up control | 0 |
| `BOOT`, `CLOCK`, `NO_GO`, `RELAY_OPENED` or `GO_UNUSED`, and nobody pressed Stop | Empty: 16 zero bytes | 0 |
| The state is `ARMED` or `GO` | The active phone. So each phone shows who has control | 0 |

Only a new Arm clears the Stops. So a `BOOT` never names a phone, but a `CLOCK`
can name one that pressed Stop before it.

The field prefers the other phone for this reason: two people often press
Stop at the same moment. The operator must not see only their own name and
miss that somebody else also saw a danger. The names come from the key list
on BEVO, so the app needs no list of phones.

`refusal` is 0 `NONE`, 1 `STALE` (old or unknown challenge) or 2 `EPOCH` (the
state changed since the operator pressed). It is 3 `NOT_STEADY` while the link
is too new. It can also be 4 `OTHER_PHONE` (another phone holds the car), 5 `NOT_ARMED` or
6 `NOT_READY` (the car does not report `READY`, or not
[for long enough](#the-time-in-ready-before-a-go)). Code 7 `STOP_HELD` is reserved for a [stricter rule](#who-may-release-a-stop). Code 8 `DRIVING` refuses
an Arm while the car [still drives](#a-car-that-drives-without-a-go). Code 9
`RELAY_CLOSED` refuses an Arm while the relay
[reads closed](#a-relay-that-does-not-open). Code 10 `RELAY_OPEN` refuses a Go
while the relay [reads open](#a-relay-that-does-not-close).

Bytes 42 to 46 come from the car. No CAN message for them exists yet, so BEVO
sends "unknown" until the telemetry team and ELC agree on one. BEVO must also
send "unknown" when its last CAN frame for a field is too old.

**While the mission is unknown, BEVO refuses every Go with `NOT_READY`.** So Go
cannot work on the car until that CAN message exists. Heartbeats, Arm and Stop
work without it. **The checks for a car that drives without a Go do not work
then, because BEVO cannot see it.** While the relay is unknown, its three checks do
not work either.

A status packet is smaller than the packet it answers, and BEVO never sends
one alone. So nobody can use BEVO to flood a third device.

### Versions

`magic`, `version`, `kind` and `phone_id` stay at the same offsets in every
version. Any other change to the bytes, or to their meaning, needs a new
version number. BEVO drops a version that it does not know, and does not
reply, because it cannot check the signature. Both ends must have the same
version. A phone with the wrong version shows `No link` and can never arm.

The number stays 1 while this page is a draft, because no phone and no BEVO uses
the format yet. So a draft can also add a code. A receiver drops a packet with a
code that it does not know. An app that does not know a refusal then drops each
answer to its Arm or Go, and gets no new challenge. One age limit later, BEVO
refuses the Arm with `STALE`. After a Go, it stops the car with `LINK_LOST`. Both
are safe, but the operator sees the wrong reason.

An app that does not know a `reason` drops each status after that latch. It shows
`No link` until a Stop changes the reason. That is safe too, but nobody can see why
the car stopped. So update the apps first, then BEVO.

## Keys and signatures

Each phone has its own P-256 key in the Secure Enclave. BEVO holds only the
public keys. This replaces the shared MAC key of the earlier design, because
one lost phone would expose a shared key for every phone.

| Item | Format | Source |
| --- | --- | --- |
| Algorithm | ECDSA on P-256 with SHA-256 | `SecureEnclave.P256.Signing.PrivateKey.signature(for:)` with `Data` uses SHA-256 ([Apple](https://developer.apple.com/documentation/cryptokit/secureenclave/p256/signing/privatekey)) |
| Signature | 64 bytes: `r` then `s`, 32 bytes each, big-endian | `rawRepresentation` ([swift-crypto](https://github.com/apple/swift-crypto/blob/main/Sources/Crypto/Signatures/ECDSA.swift)) |
| Public key | 65 bytes: `04`, then X and Y, 32 bytes each | `x963Representation` |

- **Not DER.** `derRepresentation` has a variable length. A fixed layout
  needs the raw form.
- **Signatures are random.** Apple documents that each call gives a different
  signature for the same data. So the checker must not compare signatures to
  find a duplicate.
- **Accept a high `s`.** For each correct (`r`, `s`), (`r`, `n - s`) is also
  correct. CryptoKit does not promise the low form. The Rust `p256` crate
  accepts both by default. Do not add a low-`s` check.
- **Key protection class.** Use CryptoKit's default,
  `kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly`, with no Face ID or Touch
  ID flag. A stricter class would block the signature on a locked phone, and a
  Face ID prompt would delay Stop.

The signature covers the magic, version and kind, so nobody can reuse it for
another command.

## Freshness

A cellular link can hold packets and deliver them together. On
[12/8](../../testing/2026-12-08-bevo-cellular/README.md), the path to BEVO
held probes for up to 6.5 s. A checker that watches only arrivals then counts
a steady stream of old packets as alive.

| Option | Result |
| --- | --- |
| Watch the gaps between arrivals | Refused. A queue delivers old packets at a steady rate |
| Compare the phone's wall clock with BEVO's | Refused. BEVO's clock was up to 11 min behind after a boot on 12/8, and the phone's clock can also be wrong |
| Learn the clock offset from the fastest packets | Refused. If the queue exists from the start, the learned offset hides it |
| **Return BEVO's challenge** | **Chosen.** BEVO needs only its own monotonic clock |

BEVO puts a random challenge in each status packet and stores the time of
issue. The phone returns the newest challenge that it has, signed. The age of
that proof is the BEVO time now, minus the time of issue. BEVO never uses the
arrival time of a heartbeat to feed.

This gives a hard limit. The phone cannot sign a challenge before BEVO issues
it. So after the phone stops sending, the feed stops at most one age limit
later, whatever the network holds.

The cost is that the feed needs both directions of the link. If only the path
to the phone fails, the car stops. That is correct, because the operator has
no status then.

BEVO issues a new challenge when it replies and the newest one is older than
10 ms. So a flood cannot push good challenges out of memory: with a 1 s age
limit, BEVO holds at most 101 of them.

## The age limit

The checker takes `max_age_ms` as a parameter with no default. #200 picks it.
This page does not suggest a value.

- **Two parts.** #200's T covers the whole path from the phone to the open
  relay. With H for the period of the hardware timer, T is about
  `max_age_ms` + H. The owner of H is
  [#357](https://github.com/LonghornRacingElectric/lhre/issues/357).
- **Upper bound.** The PDR stop table, d = v(T + 0.2 s) + v²/2a. The skidpad
  exit lane of 25 m caps T near 1.1 s.
- **Lower bound.** The greatest age between two proofs on the real link.
  Without loss, that is about one round trip plus two send periods. With the
  12/8 median round trip of 46 ms, that is about 150 ms. A lost packet in
  either direction adds 50 ms.
- **What to compare.** Both limits need the `peak_age_ms` log field
  ([logs](#logs-for-200)). On 12/8 only BEVO was on cellular. The phone adds a
  second cellular link, so measure again.

## Rates

| What | Rate | Reason |
| --- | --- | --- |
| Phone packets while the app is open | 20 Hz (each 50 ms) | The 12/8 test used this rate. About 18 kbit/s of payload |
| Status packets | One for each phone packet | No second timer, and no list of addresses to keep |
| Stop | 10 packets, 20 ms apart, then 20 Hz | One lost packet must not delay a Stop |
| Feeds to the timer | ELC sets it with H | Run the checker immediately before each feed |

The phone sends at 20 Hz in every mode. Only `kind` changes. The Secure Enclave of
an iPhone 15 Pro signs in 4.6 ms (median of 200, largest 5.7 ms), so 20 signatures
per second are possible. Measure an older model before you use it.

## States

BEVO starts in `STOPPED`. `STOPPED` is the latch.

| State | Feeds the timer | Go granted |
| --- | --- | --- |
| `STOPPED` | no | no |
| `ARMED` | yes, while the age is within the limit | no |
| `GO` | yes, while the age is within the limit | yes |

| From | Event | Condition | To |
| --- | --- | --- | --- |
| any | BEVO or the checker restarts | | `STOPPED`, `BOOT` |
| any | `STOP` from any paired phone **(b)** | Not a repeat of a Stop that BEVO already did | `STOPPED`, `STOP` |
| `ARMED`, `GO` | The age is more than `max_age_ms` **(a)** | | `STOPPED`, `LINK_LOST` |
| `ARMED`, `GO` | `HELLO` from the active phone | The `session` of its Arm, and an `action` that is not lower than that of its [newest press](#a-phone-that-gives-up-control) | `STOPPED`, `RELEASED` |
| any | BEVO's monotonic clock goes back | | `STOPPED`, `CLOCK` |
| `ARMED` | The car reports `DRIVING` | | `STOPPED`, `NO_GO` |
| `GO` | The car reports `DRIVING` | The Go is [used up](#a-car-that-drives-without-a-go) | `STOPPED`, `NO_GO` |
| `ARMED` | The relay reads open | It [read closed](#a-relay-that-opens-while-bevo-feeds) after the Arm | `STOPPED`, `RELAY_OPENED` |
| `GO` | The relay reads open | | `STOPPED`, `RELAY_OPENED` |
| `GO` | More than `go_ms` (5,000 ms) since the Go | The car [did not report `DRIVING`](#a-go-that-starts-no-drive) after the Go | `STOPPED`, `GO_UNUSED` |
| `STOPPED` | `ARM` from any paired phone **(c)** | Fresh challenge, current epoch, steady link, the car's last report is not `DRIVING`, and the relay does not read closed | `ARMED`. The sender is the active phone |
| `ARMED` | `GO` from the active phone **(b)** | Fresh challenge, current epoch, the car reports `READY` for at least [`ready_ms` (5,000 ms)](#the-time-in-ready-before-a-go), and the relay does not read open | `GO` |
| any | Anything else | | No change |

- **Two causes at one moment.** BEVO gives the first reason of this list that
  applies: `CLOCK`, `LINK_LOST`, `GO_UNUSED`, `NO_GO`, `RELAY_OPENED`. Then it reads
  the packet, so a `STOP` replaces that reason. A `HELLO` does not, because no
  phone has control then.
- **Why Arm and Go are separate.** Arm closes the relay, so the spring brake
  releases and the car can become `READY`. Go starts the mission. One command
  for both would start the car at the moment that the brakes release.
- **Why Arm needs a steady link.** On 12/8, after BEVO rejoined the tailnet,
  the path lost up to 48 probes in the first 5 s. The phone's proofs must stay
  within the limit for `settle_ms` (2,000 ms) before BEVO accepts its Arm.
- **Why Arm and Go carry the epoch.** The phone repeats an Arm until BEVO
  answers. Without the epoch, a repeat could release a second Stop that the
  operator never saw. Each command counts only for the state on the screen.
- **Why Go needs `READY`.** The rules start the mission from Ready (DO.1.1).
  `mission_manager` ignores a Go in every other state
  ([#602](https://github.com/LonghornRacingElectric/lhre/pull/602)). Without a
  check on BEVO, such a Go would disappear, and the operator would not know
  why. So the checker refuses it, and the phone shows `NOT_READY`. The check on
  BEVO does not replace the one on the Orin, because BEVO's view of the mission
  can be old.
- **One Go for each Arm.** After a run, press Stop. The next run needs a new
  Arm and a new Go. BEVO must pass each Go to the Orin once. A repeat could
  start the car by itself at a later `READY`. If the Orin ignores the Go, BEVO
  [stops the car](#a-go-that-starts-no-drive) after `go_ms`. Then arm and press Go
  again. BEVO also latches at a drive after the Go is
  [used up](#a-car-that-drives-without-a-go).
- **The feed goes on after a run.** In `FINISHED` and `EMERGENCY`, BEVO stays in `GO`
  until a person presses Stop. At the end of a good run, the stack itself puts the
  emergency brake on ([the finish](../../ros2/src/lhr_mission_manager/README.md#the-finish)).
  BEVO's relay must stay closed there, because an open one is a remote stop, and that
  gives `EMERGENCY`. If the car starts to drive again in that
  time, BEVO latches with `NO_GO`.
- **Arm does not reset the mission.** After a Stop, `mission_manager` stays in
  `EMERGENCY` until it gets a reset. The next run also needs
  [a selection of the mission](../../ros2/src/lhr_mission_manager/README.md#select-a-mission-and-run-again)
  at the car. The phone has no command for them, and must not get one: the rules do not
  permit an external device for the selection (DO.1.2.2). In the simulation, a person
  sends both. How the car gets the reset is still a question for the CAN message.
- **A Stop in `STOPPED` also counts.** It changes the epoch, so an Arm that is
  on its way is refused. The operator sees the new Stop first.
- **A late packet cannot repair a lost link.** The checker first tests the age
  at the current time, then reads the packet.

## A phone that gives up control

The app ends its hold when it is not in front of the operator, or when a call
connects. From then on, it sends `HELLO`. The link is good, and nobody holds the
car. Without a rule for this, the car would drive on until the age limit, and the
reason would be `LINK_LOST`, which is false.

So a `HELLO` from the active phone stops the car at once, with `RELEASED`. The
car needs a new Arm, as after a lost link **(a)**. Three conditions apply:

1. The phone that sent it has control.
2. Its `session` is the session of the accepted Arm.
3. Its `action` is not lower than the greatest `action` of the Arm, the Go and the
   heartbeats that BEVO got from that phone since then.

**A late `HELLO` cannot stop the car.** The network can hold a `HELLO` from before
the Arm and deliver it after the Arm. But only a press of Arm changes `HELLO` to a
hold, and each press adds 1 to `action`. So each `HELLO` from before the press has a
lower number, whatever the network does. The same is true for a replayed `HELLO` of
an earlier hold.

- **It needs no fresh challenge**, as a Stop needs none. The number of the press
  already gives the order. A phone that sent this `HELLO` cannot hold the car again
  without a new press, so the packet stays true at any age. A test of the age could
  only miss a stop.
- **Heartbeats count too.** Two presses of Arm can have the same epoch. BEVO accepts
  the first, and the second finds the car armed. The app then holds the car with the
  second press. A late `HELLO` from between the two presses must not stop it.
- **A Go that BEVO refused also counts**, because the phone holds the car after it.
- **Another `session` changes nothing.** Sessions are random, so they have no order. A
  `HELLO` of another session can come from an app that ended before the Arm. After a
  restart of the app, the car stops at the age limit with `LINK_LOST`.
- **A lost `HELLO` costs 50 ms.** The app sends the next one then. If none arrives,
  the car stops at the age limit with `LINK_LOST`.
- **An app in the background sends nothing.** If iOS stops the app before the first
  `HELLO` leaves, the car stops at the age limit with `LINK_LOST`.
- **The phone can arm again at once.** Its link stayed good, so it does not wait for
  `settle_ms`.

`RELEASED` is a reason in the status. The reserved command `RELEASE` is something
else: it would [release a Stop](#who-may-release-a-stop).

## A car that drives without a Go

Arm closes the relay. If `mission_manager` missed the Stop, the car would then
drive on, and nobody gave a new Go. After a run, the relay stays closed until a
Stop, so a new run could also start with the old Go. So BEVO looks at the mission
three times:

- **It refuses an Arm while the car drives**, with `DRIVING`. The car's last
  report counts. If `mission_manager` stops after `DRIVING`, its reports end, and
  the mission becomes unknown. The controller still has the last mission and
  would drive on, so silence does not end a drive.
- **It latches when the car starts to drive in `ARMED`**, with `NO_GO`. Only the
  active phone gives Go, so this drive is not from a person with the button.
- **It latches when the car starts to drive in `GO` after the Go is used up**, with
  `NO_GO`. One Go is for one drive, from the `READY` of that Go. The Go is used up
  when the car reports `OFF`, `FINISHED` or `EMERGENCY`, or `READY` after
  `DRIVING`. Silence does not use it up.

To arm again, the car must report another mission. If it stays silent, first make
sure that the Orin is off. Then restart the checker, because a restart forgets
the last report.

These cases look similar:

| Case | What happens |
| --- | --- |
| A phone gives Go | BEVO is in `GO` before the Orin gets the command, so the `DRIVING` that follows is correct |
| `DRIVING` is still on its way after a Stop | It delays the next Arm until the car reports `EMERGENCY`. It cannot stop the car again after that Arm, because the reports of one sender stay in order |
| The car still reports `READY` for a moment after the Go | Correct. BEVO accepts a Go only if the newest report is `READY`. The reports stay in order, so no older `DRIVING` can follow |
| The reports stop during a drive, and then the car reports `DRIVING` | It is the same drive, and nothing changes. **If the car ended the drive and started again in the silence, BEVO cannot see it** |
| An emergency stops the car in `GO`, and a person resets the mission and selects it again | The mission becomes `READY`, but the app offers no Go in `GO`. If the car drives, `NO_GO`. Press Stop before the reset, then arm and press Go |
| `mission_manager` restarts during a drive | It reports `OFF`, so the Go is used up. If the car drives again, `NO_GO` |
| An emergency, a lost safety heartbeat or a restart of `mission_manager` comes after the Go and before the drive | The Orin lost the Go, and it is used up. If the car drives later, `NO_GO`. If it does not, `GO_UNUSED` |
| The Orin never gets the Go, and the mission stays `READY` | `GO_UNUSED` after `go_ms`. A drive that starts before that for another reason looks correct |
| `mission_manager` runs with `auto_go`, and starts by itself at `READY` | `NO_GO`, on each run. Set `auto_go` to false on the car. The simulation refuses to start with both |
| A person sends Go from a terminal while a phone has the car armed | `NO_GO`. This is correct, because only the active phone gives Go **(b)** |
| The car never reported a mission | Arm works, and none of the three checks does. This is the car until the CAN message exists |

## The time in `READY` before a Go

The rules allow a Go only after at least 5 s in Ready (DD.3.2.2 in the 2027 rules).
`mission_manager` drops an earlier Go and does not keep it. So BEVO also accepts a Go only
if the car reported `READY`, and no other mission, for at least `ready_ms`. The default is 5,000 ms. Do not use a smaller
value on the car. Before that time, BEVO refuses the Go with `NOT_READY`, and the state
stays `ARMED`.

- **The time starts at the first `READY` that BEVO gets.** A report of another mission
  ends it.
- **Silence ends it too.** When the mission becomes unknown, the time starts again at the
  next `READY`. The rule is about the car, but BEVO cannot know what the car did in the
  silence.
- **An Arm or a Stop does not start it again**, because the rule is about the car. If the
  car was `READY` for long enough, a Go can follow the Arm at once.
- **After a restart, or when BEVO's clock goes back, the time starts again.**
- **BEVO's 5 s end after the 5 s of the car.** BEVO gets `READY` later than
  `mission_manager` enters it, and the Go needs more time to come to the Orin. So
  `mission_manager` never drops a Go that BEVO accepted, if both use 5 s. This is true
  only if BEVO gets [each report](#who-builds-what). A break in `READY` that BEVO misses
  does not start its time again. `mission_manager` then drops the Go, and BEVO latches
  with [`GO_UNUSED`](#a-go-that-starts-no-drive).
- **A slow simulation is different.** There, the checker counts real time, and
  `mission_manager` counts sim time. At 0.5 times real time, the car has only 2.5 s in
  `READY` when the checker accepts the Go, and `mission_manager` would drop it. So with
  `phone_estop:=true`, the launch sets `ready_hold_sec` of `mission_manager` to 0, and only
  the checker counts. Do not do this on the car.

## A Go that starts no drive

A Go is for a start now. If the Orin loses the Go, the car stands still, and a person
could walk to it. A drive that starts much later would still look correct to BEVO.
So the car must report `DRIVING` at most `go_ms` after BEVO accepted the Go. If it
does not, BEVO latches with `GO_UNUSED`. The default of `go_ms` is 5,000 ms.

- **Silence is no start.** BEVO accepts a Go only while the car reports `READY`, so a
  car in `GO` can report. If the reports end before the first `DRIVING`, BEVO stops
  the car after `go_ms`, also if it drives.
- **The first `DRIVING` ends the limit.** The run itself has no time limit.
- **The margin is large.** `mission_manager` reads the Go at its next tick and reports
  `DRIVING` in the same tick. It ticks at 10 Hz, so this takes at most 0.1 s, which is
  2% of `go_ms`. This number is from the code, not from a measurement. The CAN messages
  add their time in both directions, and they do not exist yet.
- **In the simulation, the tick runs in sim time.** At 0.1 times real time, one tick
  takes 1 s. That is still 20% of `go_ms`.
- **Do not add a wait after the Go.** `go_ms` starts when BEVO accepts the Go, so a wait
  on the Orin uses part of it. The 5 s in Ready are not a reason for a wait. BEVO checks
  them [before it accepts the Go](#the-time-in-ready-before-a-go).

## A relay that does not open

In `STOPPED`, BEVO sends no feed, so the relay must be open. If it reads closed,
the timer did not open it yet, or the relay or the timer failed. After an Arm, no
phone could stop the car through a relay that does not open. So BEVO refuses the
Arm with `RELAY_CLOSED`.

- **After each Stop, an Arm waits for the relay.** It reads closed until the timer
  ends and BEVO gets the next measurement.
- **If it stays closed, a Stop does not reach the car through the relay.** Use
  another way to stop the car. Do not use the phone e-stop until the relay is
  repaired.
- **An unknown relay does not refuse an Arm**, because the car cannot report it
  yet. That is also true if the relay read closed before its reports ended.
- If the car also drives, the refusal is `DRIVING`.

In `ARMED` and `GO`, BEVO feeds, so a closed relay is correct.

## A relay that opens while BEVO feeds

After an Arm, BEVO feeds, so a relay that closed must stay closed. If it opens, the
brakes hold the car. When it closes again, the car could move, and nobody armed it
again. So BEVO latches with `RELAY_OPENED`. A checker that hangs for longer than H,
but for less than `max_age_ms`, also causes this.

- **In `ARMED`, an open relay latches after it read closed.** Before that, "open" is
  correct, because the relay closes a moment after the Arm.
- **In `GO`, each open relay latches.** BEVO accepts a Go only while the relay does
  not read open.
- **Silence never latches.** If the relay reads closed, then nothing, then open, it
  opened.
- **BEVO sees only an opening that is in a report.** An opening between two reports
  stays invisible.
- **The sense line needs a filter.** A contact can bounce when it closes. Without a
  filter, a bounce can look like an opening, and the Arm ends.
- **ELC must say what the sense line measures.** It must measure this relay alone. If
  it measures the full relay chain, each other stop in that chain also latches BEVO.
  That is safe, but another open stop can then hide a relay that
  [does not open](#a-relay-that-does-not-open).

## A relay that does not close

In `ARMED`, the relay must close. If it reads open, the brakes hold the car. After
a Go, the mission would start on a car that cannot move. The car could then move
by itself at the moment that the relay closes. So BEVO refuses the Go with
`RELAY_OPEN`, and the state stays `ARMED`.

- **After each Arm, a Go waits for the relay.** It reads open until BEVO gets the
  next measurement.
- **An unknown relay does not refuse a Go**, because the car cannot report it yet.

## A Stop is easier to accept than a Go

A false stop is annoying. A missed stop is dangerous. So the checks differ:

| Check | `STOP` | `ARM` | `GO` |
| --- | --- | --- | --- |
| Signature of a paired phone | needed | needed | needed |
| Fresh challenge | **not needed** | needed | needed |
| Current epoch | **not needed** | needed | needed |
| Steady link | not needed | needed | |
| Active phone | **not needed** | | needed |
| The car's last report is not `DRIVING` | **not needed** | needed | |
| The relay does not read closed | **not needed** | needed | |
| The car reports `READY` for at least `ready_ms` | **not needed** | | needed |
| The relay does not read open | **not needed** | | needed |

- **An old Stop stops the car.** A Stop that waited 6 s in a queue is still a
  person who pressed Stop.
- **A repeated Stop acts once.** BEVO keeps the last `action` number that it
  did for each phone and session. Without this, late copies of a burst would
  stop the car again after an Arm. If BEVO restarts, it forgets the numbers.
  An old recorded Stop can then stop the car once more. We accept that.
- **A Stop without a correct signature does nothing.** This is the one check
  on Stop that can miss a stop. For the active phone the cost is small: the
  same key signs its heartbeats, and they end when Stop is pressed. The car
  then stops within the age limit. For another phone there is no second path.
  So its screen must show Stop as ready only after BEVO answers it.
- **Why not accept an unsigned Stop.** Every device on the tailnet, and every
  lost phone, could then stop the car at speed. A revoked key would have no
  effect. If false stops happen often, people learn to arm again without a
  look at the car.

## Who may release a Stop

Any paired phone may arm after any Stop **(c)**. The epoch makes sure that the
operator's screen showed the newest Stop, with the name, before the slide. It
does not make sure that the operator talked to that person. Only the name on
the screen protects them, so talk to them before you arm.

The stricter rule is that only the phone that pressed Stop can release it. We
did not choose it, because of what it costs:

- A phone that is dead or out of range can never release its Stop. The car
  then stays stopped until a person with a login on BEVO restarts the checker.
  One flat battery could end a test day.
- It needs a new command, `RELEASE`. Arm cannot do this job, because the person
  who pressed Stop would then become the active phone.
- A button at the car would be faster than a login, but ELC would have to add
  it.

Version 1 reserves the command `RELEASE` and the refusal `STOP_HELD`, so a
later change needs no new layout.

## Cases

| Case | What BEVO does |
| --- | --- |
| Replayed heartbeat, `ARM` or `GO` | The old challenge is unknown or past the limit. No effect |
| Reordered or duplicate heartbeat | The age uses the newest proof only. An older proof changes nothing |
| A late `ARM` after a Stop | The epoch does not match. Refused |
| Restart of BEVO | `STOPPED`, `BOOT`. All old challenges are unknown, and the epoch is random. No state on disk |
| Restart of the app | A new `session`. The app sends `HELLO`, which does not hold the car, so an armed car stops within the age limit |
| The app of the active phone is not in front, or a call connects | The app sends `HELLO`. `RELEASED` at once. The car stays stopped until a new Arm |
| Late, reordered or replayed `HELLO` | Its `action` is lower than that of the press that holds the car. No effect |
| New IP address or port of the phone | No effect. The key identifies the phone, and the reply goes to the newest address |
| Two phones | Each gets its own replies. The second `ARM` gets `OTHER_PHONE` or `EPOCH`. To change the active phone, press Stop, then arm on the other phone |
| Two people press Stop at the same moment | One latch. `stop_count` is 2, and each phone sees the other's name |
| Revoked key, or a phone that was never paired | Dropped, no reply, counted in the log. Its screen shows `No link` |
| `mission_manager` missed the Stop, or it stopped after `DRIVING` | The relay is open. Each Arm gets `DRIVING` until the car reports another mission |
| The relay or the timer failed, and the relay stays closed after a Stop | No feed. Each Arm gets `RELAY_CLOSED` while the relay reads closed. The app shows `Stopping`, then the [warning](#the-headline-after-a-stop) |
| A Go before the car was `READY` for 5 s | `NOT_READY`. The car stays armed, and a later press of Go works |
| The Orin did not get the Go, or it is silent after the Go | `GO_UNUSED` after `go_ms`. The car stays stopped until a new Arm |
| The relay opens in `ARMED` or `GO`, and closes again | `RELAY_OPENED`. The car stays stopped until a new Arm |
| Unknown version or kind, wrong length, `reserved` not 0 | Dropped, no reply, counted in the log |
| Flood of bad packets | No stored state and at most one log record each second for each reason. If the CPU cannot check them all, good heartbeats go missing and the car stops. The tailnet access rules must let only the phones reach this port |
| Loss of BEVO power, a crash or a hang | No feeds. The hardware timer opens the relay |

A flood can also delay a Stop from a phone that is not active. That phone
repeats Stop until BEVO confirms it.

## Pairing

A public key is not a secret, but a swapped key is a danger. So pairing needs
no secret channel. It needs two people who compare a short number.

1. The app creates its key in the Secure Enclave at the first start.
2. The app shows the public key as a QR code and as text. It also shows the
   `phone_id` as 16 hex digits.
3. Send the public key to a person who can log in to BEVO. Any channel is
   correct.
4. That person adds one line to the key list on BEVO: a name and the key in
   hex. The name has 1 to 16 letters, digits, `-` or `_`. Use the name of the
   person, because the other phones show it after a Stop. The tool prints the
   `phone_id` that it calculates.
5. Compare the 16 digits with the phone, in person or on a call. If they
   differ, delete the line.
6. Restart the checker. A restart always latches Stop.
7. Press Stop on the new phone and look for the confirmed Stop on its screen.

To revoke a phone, delete its line and restart the checker. Also remove the
phone from the tailnet. A Secure Enclave key cannot move to another device, so
a new phone needs a new pairing. The tailnet login of a person on BEVO is the
root of trust: who can edit the list can add a phone.

## Pairing with GitHub sign-in

**GitHub decides who may pair a phone. It is never in the live path.** Stop,
Arm, Go and heartbeats use only the phone's key and the list on BEVO. So the
car still stops when GitHub, the server or the sign-in is down.

This is a plan, and nothing of it is built. It needs the sign-in of
[#599](https://github.com/LonghornRacingElectric/lhre/pull/599), which is not
merged. The manual steps above stay as the fallback, so nothing waits for it.

```text
app: "Pair this phone"
  -> system browser: telemetry.lhre.org/estop/pair#key=<public key in hex>
  -> GitHub sign-in -> the page shows the 16-digit phone_id
  -> the person compares it with the app, then sends the request
  -> a second person compares it with the owner of the phone, then approves
  -> the page exports the key list -> a person installs it on BEVO over SSH
```

- **The app has no login code and no GitHub token.** The URL fragment holds the
  key. We tested the proxy of #599 with a fake GitHub and Chrome, and the
  fragment is still there after the sign-in. The proxy's log can hold the key
  then, which is safe, because the key is not a secret. If a phone loses the
  fragment, sign in first, then paste the key.
- **The comparison is a required step.** A link from another person could pair
  their key under your name. So the page sends nothing when it only opens. It
  stores the GitHub login from the proxy, and the approver must have a
  different login.
- **Two new permissions in the viewer's access matrix:** `estop.pair` and
  `estop.approve`. The suggested default is the `autonomous` team. The matrix
  also gives the `telemetry` team each permission by default.
- **Names.** Use the GitHub login if it has 16 characters or fewer. For a
  longer login, or a second phone of one person, pick a short unique name.

**BEVO does not trust the server.** Who can change the key list can add a phone
that arms the car. So BEVO never takes an unsigned list from the network. The
MQTT broker accepts clients with no login until stage 2 of ADR-046 (#599). At
first, the person who installs the list compares each new `phone_id` with its
owner again.

Later, BEVO can fetch a signed list and check it with a pinned key, as ADR-047
(#599) does for releases. A GitHub Actions job signs it with its own key after
a reviewer approves it. That key is never on the server. So BEVO refuses a
false list from the server, the broker or the network, but not a wrong phone
that the reviewer approved. Each list has a number that only goes up. Without
it, an old signed list could bring a removed phone back.

BEVO loads a list only in `STOPPED`. A load restarts the checker, so it latches
Stop. The last good list stays on BEVO's disk.

**Nobody is removed from BEVO automatically:**

| Remove from | What happens |
| --- | --- |
| The GitHub organization | The person cannot open the page after about 1 min. Their phone still works. The page cannot see that they left, so an approver must remove the phone |
| The `autonomous` team | The person can keep the permissions until the next sign-in, up to 24 h. A deny row for that person acts at once |
| The key list | The phone works until BEVO has the new list |
| The tailnet | The phone cannot reach BEVO, at once. **For a lost phone, do this first.** Without device approval, the phone can join the tailnet again, so also remove its key |

## What the app must do

The words in this section are the words of the
[iPhone app](../../ios/phone_estop/README.md). The reference phone shows the same
states in capitals, and in some places with other words.

| Phone mode | Sends |
| --- | --- |
| Open, does not hold the car | `HELLO` |
| Operator slides to arm | `ARM`, until the status shows `ARMED` for this phone, a refusal arrives or 2 s pass |
| Holds the car | `HEARTBEAT` |
| Operator presses Go | `GO`, with the same end rule. `GO` and `ARM` also prove a fresh link |
| Operator presses Stop | `STOP` only. The heartbeat ends. After a confirmed Stop, `HELLO` |

- A Stop is confirmed when a status shows `STOPPED` and copies the `seq` of a
  packet of the last press. Until then, show `Stop sent` and `Not confirmed`, and
  continue to send. An earlier press does not count.
- In the same way, a refusal ends an Arm or a Go only if it answers a packet of
  that press. An older status says nothing about it.
- On the arm screen, show the reason, `state_by` and `stop_count`. For
  example: `Stopped`, `sam and 1 more phone pressed STOP.` An Arm quotes the epoch
  of that screen, not a newer one **(c)**.
- For a slide or a long press, take the epoch when the finger lands. If the state
  changes before the end of the gesture, send nothing and say so.
- Offer Go only when the car reports `READY` for at least 5 s and the relay does not
  read open. An unknown relay does not block Go.
  - Count the 5 s on the phone, from the first status with `READY`. The status does not
    carry `ready_ms`. If BEVO uses a longer time, change the app also.
  - Until then, show the time that is left, rounded up. For example: `Go in 3 s`.
  - Start the count again when a status shows another mission, and after `No link`. An
    Arm does not start it again.
  - The phone sees `READY` after BEVO, so a Go from the app is not early. The only
    exception is a new start of BEVO's time that no status showed. BEVO then refuses the
    Go with `NOT_READY`. Show that, and offer Go again.
- In `ARMED` and `GO`, show `state_by`, for example `sam has control.` If BEVO
  names this phone but the app does not hold the car, say that this phone gave up
  control. That occurs after a restart of the app.
- If the car reports `EMERGENCY` in `ARMED` or `GO`, the headline is `Emergency`, not
  `Armed` or `Go`. Show `Press STOP. Orion needs a reset before the next run.` The
  mission stays `EMERGENCY` after a Stop, so the right order is Stop, reset, select the
  mission at the car, Arm, Go.
  An Arm before the reset shows this headline.
- BEVO accepts an Arm in `EMERGENCY`, so in `STOPPED` show `Reset Orion before you
  arm.` next to the control. If the mission and the relay are both unknown, show
  `Look at Orion before you arm.`
- Do not offer an Arm in `STOPPED` while the car reports `FINISHED`. BEVO accepts it, but
  `mission_manager` leaves `FINISHED` only for `EMERGENCY`, when the Stop reaches it, or for
  `OFF` after a reset. Say that Orion needs a reset and a mission first. The mission software
  needs no restart.
- If BEVO does not accept an Arm from this phone (`flags`, bit 1), say why. The link
  must be steady for `settle_ms`, or the car reported `DRIVING` and then became
  silent. Give only the reason that applies. A car that drives or a closed relay has
  [its own headline](#the-headline-after-a-stop).
- Below the Stop button, show whether BEVO answers now. If it does not answer, a
  Stop may not arrive.
- If a packet cannot leave the phone, show the reason. A Stop that did not leave
  shows `Not sent`, not `Stop sent`.
- If an Arm or a Go gets no answer in 2 s, say only that the answer is missing.
  BEVO can have it.
- Send heartbeats from the same thread that handles the Stop button. If the
  screen freezes, the heartbeat must stop also.
- End the hold when the app is not in front of the operator, or when a call
  connects. It does not come back by itself. A visible app sends `HELLO` then, and
  an app in the background sends nothing. A Stop goes on in each case, for as long
  as the phone lets the app run.
- Do not send `HELLO` while the app holds the car, because it
  [stops the car](#a-phone-that-gives-up-control). Put the number of the last press in
  each `HELLO` and `HEARTBEAT`. After a `HELLO`, hold the car only after a new press.
- Keep the status with the greatest `seq` of this session. Ignore an older one.
- Count the time of the next packet from the planned time of the last one. A late
  timer then does not lower the rate.
- Use a clock that also counts while the phone sleeps. With another clock, an old
  status looks new after a sleep.
- A new address or port of BEVO starts a new session. A Stop that is not
  confirmed goes on in it.
- If the phone lost its key, it needs a new pairing. That can occur after a new
  installation or a change of the signing team.
- Accept a status only from BEVO's tailnet address. The status has no
  signature. Tailscale already proves which device sent it, and BEVO holds no
  private key. A false status cannot move the car, because its challenge is
  unknown to BEVO.

The phone knows how old a status is without a common clock. The status is
newer than the phone packet whose `seq` it copies. So its age is at most the
time since the phone sent that packet.

| Status age | The screen shows |
| --- | --- |
| At most `max_age_ms` | The state, the reason, and the car's mission, relay and fault. The link numbers can be on another screen |
| More than `max_age_ms` | `No link`, and one line with the last state and its age, for example `Last seen driving, 3 s ago.` The mission and the relay are `Unknown`. Never show an old value as current |
| `max_age_ms` after the last status arrived | On the active phone also: `Orion should stop by itself, but this phone cannot see it.` BEVO cannot have a newer proof by then. Do not show "the car has stopped", because the phone cannot know that |

If the car was in `ARMED` or `GO` at that time, also show `Stop the car another way.
Press STOP too.` The phone repeats a Stop until BEVO answers, so it can still arrive.

After a break, the app may show `No link` for 1 s longer, so that a person can read the
screen on a bad link. It must never show `No link` later than the table says. An answer
to a Stop must not wait.

When the link returns, the status shows `STOPPED`, `LINK_LOST`. The operator
must arm again **(a)**. For `RELEASED`, do not say that the link was lost. Say that
the phone gave up control. On the other phones, show its name.

The link numbers are for a person, so show the greatest value of the last second.
The link age is the greatest age that the status reached. The round trip is the
time from a phone packet to the status that copies its `seq`.

### The headline after a Stop

`STOPPED` is the state of BEVO. A person reads it as "the car stands still". So
the headline also looks at the mission and the relay:

| The status shows `STOPPED`, and | Headline |
| --- | --- |
| The mission is `DRIVING`, or the relay is closed | `Stopping`. Mark the value that disagrees. Do not offer Arm |
| The mission and the relay are both unknown | `Stop is on`. BEVO does not feed the timer, but nobody measured the car. Say that the operator must look at the car |
| Anything else | `Stopped` |

- After a confirmed Stop, show `Stop received` with each of these headlines,
  until the state changes.
- Show `Stop the car another way. The car may still move.` in two cases:
  - A Stop is not confirmed 1 s after the press. If it did not leave the phone,
    do not wait.
  - The headline is `Stopping`, and the phone first saw `STOPPED` 1 s ago or
    earlier. A second Stop does not start this time again.
- The car needs some time to stop after the relay opens. No headline says that the
  wheels stand still.

## Logs for #200

BEVO writes one record for each packet that it receives. The phone writes one for
each status that it accepts, because its fields need the answer. A packet with no
answer shows in `gap_ms` on the phone and in `lost` on BEVO. All times are from
the end's own monotonic clock. No record needs a common clock.

| End | Field | Meaning |
| --- | --- | --- |
| BEVO | `gap_ms` | Time since the last packet from this phone |
| BEVO | `age_ms` | Age of the challenge in this packet |
| BEVO | `peak_age_ms` | Age that the last proof reached before this packet replaced it. **`max_age_ms` must be greater than this** |
| BEVO | `rtt_ms` | `age_ms` minus `hold_ms`: the round trip without the wait on the phone. Up to 10 ms too long |
| BEVO | `lost` | Missing `seq` numbers before this packet |
| BEVO | state changes, refusals and drops | With the reason, the phone and the epoch |
| Phone | `rtt_ms` | Time from the packet to the status that copies its `seq` |
| Phone | `gap_ms` | Time since the last status |
| Phone | presses | Time of each Stop, Arm and Go, and the time to its confirmation |

Match the two logs by `session` and `seq`.

## What the CAN message must carry

This is a request to the telemetry team and ELC. Nothing of it exists yet.

| Direction | Content | Reason |
| --- | --- | --- |
| BEVO to the Orin | Each accepted Go, once | A repeat could start the car at a later `READY` |
| Orin to BEVO | The mission, at each change and also at a steady rate | The checks of Arm, Go and each drive need it. The steady rate shows that the Orin is not silent |
| Orin to BEVO | **A drive counter.** It adds 1 each time that the mission changes to `DRIVING` | If the reports stop for some time, BEVO cannot see that the car stopped and started again. The counter shows it. Then the second drive can latch with `NO_GO` |
| Orin to BEVO | The fault | The phone shows it |
| Relay sense to BEVO | The relay, and each opening since the last report | A short opening must also latch |

- Start the drive counter at a random number each time that `mission_manager`
  starts. A restart then also changes it.
- Who sends the mission reset is still open.

## Who builds what

| Part | Owner |
| --- | --- |
| This page, the reference checker, the app | Autonomy |
| The checker on BEVO, the key list, the tailnet access rules, the UDP port number | Telemetry |
| The pairing page and its two permissions, after #599 merges (telemetry has not agreed yet) | Telemetry |
| "Pair this phone" in the app | Autonomy |
| The hardware timer, H, the relay and its sense line | ELC |
| The CAN message that carries Go to the Orin, and the car's mission and fault to BEVO | Autonomy, ELC and telemetry |

The port on BEVO must also obey these rules:

1. Call the checker immediately before each feed. Do not keep an old decision.
2. Feed from the same loop. Do not give the feed to a PWM output or a second
   thread, because that can continue after the checker hangs.
3. Read at most 64 packets between two feeds, so that a flood cannot hold the
   loop.
4. Use a receive buffer larger than 112 bytes. A smaller buffer cuts a long
   packet to a correct length.
5. Do not let a slow disk block the loop. Drop log records first.
6. The feed output must be inactive at boot.
7. Give the checker each report of the mission and the relay, in order, and call it
   after each one. If it misses the report between two drives, it sees only one
   drive. If it misses an open relay, it does not latch. If it misses a break in
   `READY`, it accepts a Go too early.
8. Use a clock that never goes back and that also counts while BEVO sleeps. On Linux
   that is `CLOCK_BOOTTIME`. `CLOCK_MONOTONIC` stops during a sleep. An old proof
   then looks fresh after it, and the feed starts again with no new Arm.

## Not proven yet

On 12/24 the app also ran on a real iPhone, against the reference checker and a
simulated car. The [README of the app](../../ios/phone_estop/README.md#results-on-a-real-iphone)
has the results. The main one: 5G through Tailscale stopped each of three drives,
so it must not be the only link.

The other checks so far are the
[tests of the reference checker](../../ros2/src/lhr_phone_estop/README.md#tests)
and Gazebo runs with the
[simulated hookup](../../ros2/src/lhr_gazebo/README.md#phone-e-stop). On 12/24
the iOS app controlled the simulated car. The app ran in an iPhone simulator on
a Mac, and Gazebo ran on a second computer in the tailnet. The median round
trip was 32 to 35 ms, and `max_age_ms` was 700. One run of each case:

| Case, at 4.6 to 5.0 m/s | From the cause to the latch | From the cause to standstill |
| --- | --- | --- |
| Stop on the app | 30 ms | 1.0 s, 2.3 m |
| The app ends. The cause is its last packet | 640 ms | 1.6 s, 5.6 m |
| Stop on a second phone | 17 ms | 1.0 s, 2.6 m |
| Stop on the app, but the mission stays `DRIVING` | 17 ms | 1.2 s, 3.8 m |

The clocks of the two computers agree to about 12 ms, so the two times from the
app have that error. In the last case, `mission_manager` was frozen, and the
heartbeat stop braked the car. The app showed `STOPPING`, then the warning, and
offered no Arm. The checker refused an Arm from another phone with `DRIVING`.

In the first case, the screen showed `STOPPED` while the car still drove at
4.7 m/s. The mission was already `EMERGENCY`, so nothing disagreed. The status
has no speed, so the app cannot show when the car stands still.

The runs do not prove these parts:

- **No real phone in Gazebo.** The real iPhone controlled only a simple simulated car.
- **No modem on the car side.** The laptop with the checker had a good connection. A
  modem on the car can make the link worse.
- **No BEVO and no relay.** A ROS node stood in for the checker on the CM5, the
  hardware timer, the relay and the CAN message.
- **No stop distance for Orion.** Gazebo has its own brake model. It also ran at
  0.92 to 0.96 of real time, but the limits of the phone and the checker run in
  real time. So a real car moves up to 9% farther during each delay.

BEVO does not stop the car in these cases yet. We tried each one with the
reference checker:

- **The relay opens and closes again between two relay reports.** Nothing latches,
  so the car can move again with no new Arm. The
  [CAN message](#what-the-can-message-must-carry) can prevent this.
- **The mission becomes silent during a drive.** The feed goes on, and BEVO cannot see
  a second drive. The drive counter in the CAN message can prevent this.
- **The relay read closed and then became silent, or BEVO restarted and the mission
  is silent.** BEVO accepts an Arm, because "unknown" does not refuse. This stays
  until the CAN message exists. After that, "unknown" can refuse an Arm.

These points are also open:

- The signing rate of the Secure Enclave and the checking rate of the CM5 are
  not measured.
- The age on two cellular links is not measured.
- The telemetry team and ELC have not reviewed this page.
