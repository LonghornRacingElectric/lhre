# The site

The pages that people open at the address of the tool. They show the machines
and the jobs. They read the web API of [CONTRACT.md](../../CONTRACT.md#web-api)
each 10 seconds.

One button changes something: each member can claim a computer that people sit
at (`yields`), and give it back. Nothing else on the site changes anything.

There is no build step and no package. The server sends these files as they
are. The browser asks no other site, and the
[Content-Security-Policy](https://github.com/LonghornRacingElectric/lhre/blob/main/apps/machines/lhr_machines/server/listen.py)
of the server forbids it.

| Address | Page | File |
| --- | --- | --- |
| `/?past=3h` | What is running | `now.js` |
| `/jobs?person=&machine=&state=&time=&from=&to=&q=&sort=` | All jobs | `jobs.js` |
| `/j/hil-430` | One job | `job.js` |
| `/how` | How this works, for each member of the team | `how.js` |
| `/m/hil?range=7d`, `/m/hil?from=2026-12-28T06:12&to=2026-12-28T09:40` | One machine | `machine.js` |

Each filter and each time is in the address, in Austin time. So a link in
Slack shows the same page to everybody.

| File | What it does |
| --- | --- |
| `logic.js` | The rules without the document: times, words, the time axis, who may use a machine, filters |
| `bars.js` | What stands on the time axis, without the document: the parts of each bar, and what goes first when there is less room |
| `shape.js` | The door for each answer of the server. A wrong value becomes null, and the rest stays |
| `dom.js` | Makes the document equal to a tree of plain objects |
| `parts.js` | What more than one page uses: state marks, the table of jobs, the charts |
| `claim.js` | Who may use a machine, and the button to claim a computer that people sit at |
| `pointer.js` | Exact values under the pointer, and the drag that picks a time |
| `app.js` | The address, the answers of the server, and the update |

## Rules

- All text from a machine is untrusted. Give it to `h()` as a child, and it
  stays text. Do not parse HTML, and do not write a `style` attribute. Only
  `h()` makes a node. An object from a record never becomes one.
- Each answer goes through `shape.js`, which knows the type and the limits of
  each field. A page needs a new field of the contract? Add it there first.
  Without that, the page does not get it. Each value can be null after the door.
- A page is a function from data to a tree. It does not read the document.
  So the tests can read a page without a browser.
- `dom.js` changes only what differs. Give each row of a list a `key`. Without
  a key, an update can lose the focus or the selected text.
- Each bar on a time axis has the same parts in the same order: state, person, title,
  time. The table and the list above it use the same order. With less room the time goes
  first, then the title is cut, then it goes, then the person. Add a new kind of bar in
  `bars.js`, and it follows.
- The left column of a machine says who may use it and until when. The right column
  has measured numbers only. Say each fact once in a row.
- State always has a shape and a word. The color comes second. Blue is work
  that somebody filed, amber needs a look, red is broken, grey needs nothing.
- Sizes are in `rem`, and charts multiply with `ctx.scale`. So the site follows
  the text size of the reader.
- Write "unknown" for a value that is null.
- `/how` is for a reader who has never heard of a job queue. Change it when a
  time or a step of the Beam machine changes. It repeats the 30 and 5 minutes
  and the one thread of [CONTRACT.md](../../CONTRACT.md#a-computer-that-people-sit-at-beam).
- An update can come between two clicks. So the button ignores a second click for
  a moment, and the last click counts until the server says something newer.

## Test

From `apps/machines`, with Node 22.7 or newer:

```bash
node --test lhr_machines/web/*.test.mjs
```

`shape.test.mjs` makes each value of each answer wrong in 14 ways, and draws the
pages. One wrong value must not stop a page or take away something beside it.

The tests do not cover `app.js`, `pointer.js` and the part of `dom.js` that
changes the document. Look at those in a browser after you change them: open a
row on a machine page, select text, scroll, and wait for two updates.

## Fonts

`fonts/` has the Latin part of Urbanist, Montserrat and JetBrains Mono from
Google Fonts. The SIL Open Font License of each one stands next to it.
