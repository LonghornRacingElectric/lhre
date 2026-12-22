# Boards

One directory per ECU on the car. [VCU/](VCU/README.md) is the reference
layout. Bring up a new board with the scaffolder — don't copy VCU's
`BUILD.bazel` by hand, it exists so boards can't drift apart:

```bash
bazel run //tools:new_board -- boards/<Name>/<Name>.ioc
```

(The `--` separates Bazel's options from the script's; full recipe in
[CONTRIBUTING.md](../CONTRIBUTING.md#adding-a-new-board).) That one command
yields a working board: the `BUILD.bazel`, compiling starter files for the
app library, host test, host sim, and firmware entry point, and the VS Code
debug setup. The starters blink an LED and pass their test as-is —
customize from there.

`bazel build //boards:all_firmware` builds every ECU's flashable images —
each new board's `:release` gets added to that filegroup.

Every board follows the same ownership split, which is what makes CubeMX
regeneration safe (see
[CONTRIBUTING.md](../CONTRIBUTING.md#regenerating-cubemx-code-safely)):

| Path     | Owned by  | Contents                                                          |
| -------- | --------- | ----------------------------------------------------------------- |
| `Core/`  | CubeMX    | Generated peripheral init. Never hand-edit or format.             |
| `Board/` | us        | `main.cpp`, clock config, LHAL adapter wiring.                    |
| `App/`   | us        | Application logic against LHAL only — runs in host tests and sims too. |
| `sil/`   | us        | VCU only: software-in-the-loop code. Host only, never in the firmware. It holds the rig that drives `App/` from a car model ([VCU/sil](VCU/sil/README.md)) and the node wrappers for [tools/sil](../tools/sil/README.md). |

There are no per-year board directories: when hardware is scrapped, its
directory is deleted on `main` (history and season branches keep it — see
[CONTRIBUTING.md](../CONTRIBUTING.md#season-policy)).
