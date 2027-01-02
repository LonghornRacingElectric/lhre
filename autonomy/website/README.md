# Autonomous website

The public website of LHR Autonomous, <https://autonomous.lhre.org>. The
main page is for everyone: sponsors, new members and employers. The ten
reports behind it are for engineers, and show how each part of the system
works, with real data.

The site is static. `build.py` makes HTML files from the sources in this
folder, and Cloudflare serves them. It runs no code on a server of ours, so
a busy day on the site cannot slow down telemetry.

## Build it

You need Python 3.12 or newer, Node.js 20 or newer, and git.

```bash
cd autonomy/website
pip install -r requirements.txt
npm ci
python build.py              # all pages, into dist/
python build.py perception   # one page, faster while you write
python -m http.server --directory dist 8000
```

Then open <http://localhost:8000>.

`node --test "src/*.test.mjs"` tests the button for light and dark.

The build stops with a list of problems when a page has an unknown
reference, a figure that the text never names, a missing file, a dead link
or a word from the `BANNED` list. Fix the list to zero.

## Publish it

Cloudflare builds and publishes `main`. The settings of the
`lhr-autonomous` Worker are:

| Setting | Value |
| --- | --- |
| Root directory | `autonomy/website` |
| Build command | `pip install -r requirements.txt && npm ci && python build.py` |
| Deploy command | `npx wrangler deploy` |
| Build watch path | `autonomy/website/*` |

Only merged changes in this folder start a build. Preview builds of other
branches are off, because a build can use the deploy key of the team. So
build the site on your computer, and look at it in light mode, in dark mode
and on a phone before you merge.

## What is where

| Path | What it holds |
| --- | --- |
| `build.py` | The build. `PIN` is the commit that all code links and code excerpts use |
| `videos.py`, `videos.json` | The clips and their hashes |
| `src/template.html`, `src/site.css` | The frame and the look of all pages |
| `src/theme.js` | Light or dark: the system decides until a person clicks the button. The styles ask for `data-scheme` on `<html>`, never for `prefers-color-scheme`. `on-light` and `on-dark` show one of two pictures |
| `src/core.js`, `src/chart.js` | The menu, the clips and the charts |
| `src/seasons.json` | The timeline of each season |
| `src/team.json` | The people, and the team of each semester |
| `src/pages/<key>/` | One page: `page.json`, `page.html`, `charts.js`, `data/`, `media/`, `share.html`, `share.jpg` |
| `share.py`, `src/share.css` | Make the link preview of each page |
| `src/pages/_example/` | Each component once. Copy from it. The site does not show it |
| `media/`, `fonts/` | Files that more than one page uses |

### Clips

The clips are not in git, because they would make each clone of the repo
33 MB larger for good. They are files of the
[`autonomous-website-media`](https://github.com/LonghornRacingElectric/lhre/releases/tag/autonomous-website-media)
release. The build downloads them and compares their hashes.

To add a clip, put it in the `media/` folder of its page and run:

```bash
python videos.py add src/pages/<key>/media/<name>.mp4
```

This uploads the clip and updates `videos.json`. Commit `videos.json`. Use
H.264 without sound, at 50 or 60 frames per second and less than 9 MB.

### Link previews

Chat apps, LinkedIn and email show a picture for each link. Each page has its
own picture, `share.jpg`, in its folder. The build fails without it.

1. Write the words in `share` of `page.json`: `title`, `line`, and the width
   and size of the text in pixels.
2. Write the picture in `share.html`. Use the real data or the real pictures
   of the page.
3. Install Pillow and Chrome, and run `python share.py <key>`.
4. Look at `share.jpg` at full size and at 500 px. Commit it.

The pictures are in git because the Cloudflare build has no Chrome.

## Write a report

Write for an engineer who knows what a LiDAR, a Kalman filter and a tire
model are.

- Write like a strong systems paper: the problem, the method, the choices
  and their reasons, the results, and what broke.
- Give the mechanism. Show equations with the real symbols, parameters with
  units, rates and thresholds.
- Say the conditions of a result once, next to the number. An example is
  "35 runs in Gazebo, five seeds". Do not add disclaimers after that.
- Make no false claim. Do not call a simulated result a real one, or a bench
  measurement a measurement on the car. Leave out what is not done.
- Put the source of each new number in the PR: a file and line, a data file
  or a PR.
- Plot real data. When a curve comes from a formula, say so in the caption.

Keep these off the site: machine names and addresses, access details, open
security or safety problems, GPS coordinates, and names outside the team
section. The repo is public too, so keep them out of the sources.

Do not remove or blur a name or a logo on the car in a picture.

### Macros

| Write | Result |
| --- | --- |
| `<section id="x" data-toc="Short name"><h2>` | A numbered section. `<h3>` gets 1.1, 1.2 |
| `\( x_k \)` and `\[ ... \]` | LaTeX as MathML. `<div class="eq" id="eq-x">\[...\]</div>` gets a number |
| `<figure id="fig-x">...<figcaption>` | A numbered figure. `class="wide"` also uses the margin |
| `<figure id="tab-x">` | A numbered table |
| `{{ref:fig-x}}` | "Figure 3" as a link |
| `{{cite:key}}` | A source from `refs` in `page.json` |
| `{{code:path#L10-L20\|label}}` | A link to the file at the pinned commit |
| `{{excerpt:path:12-40\|Caption.}}` | Those lines of the file, with colors |
| `{{pr:634}}`, `{{to:planning#section}}` | A link to a PR, a link to another page |
| `{{m}}file.webp`, `{{site}}file.webp` | A file of this page, a shared file |

The charts are `xy`, `hbars`, `hist`, `strip` and `plot`. The top of
`src/chart.js` lists their options. One color keeps one meaning on a page.

### Move the pinned commit

`PIN` keeps old text and old code together. When you update a report, set
`PIN` to a newer commit of `main`, then check each excerpt on all pages,
because its lines may have moved.

## Start a new semester

`src/team.json` has two parts. `people` holds the name and the links of each
person, one time. `terms` holds the team of each semester, newest first. The
main page shows the first one, and folds the others below "Earlier semesters".

1. Copy the first entry of `terms` to the top, and change `term` and `text`.
2. Change the people, as `[key, role]`. The groups in `with` can have other
   names, and there can be more or fewer of them.
3. Do not change an old semester, because people keep the credit for it.

Ask each new person before their name goes into this file, because the repo is
public. The picture comes from GitHub, or from `photo` if the person has one.

## Start a new season

The first entry of `src/seasons.json` is the current season. The main page
shows its timeline. A season is two semesters, so also add the semester.

1. Copy the last `dist/` of the old season to `archive/<season>/`, for
   example `archive/2026-27/`. The build serves it at `/<season>/`, so links
   in resumes and emails still have a target. Then run `python videos.py add`
   with the clips in that copy.
2. Put a new entry at the top of `src/seasons.json`. Each `road` step is
   `[state, date, text]`, and the state is `done`, `now` or `next`.
3. Change the two sentences that say "first year": the opening in
   `src/pages/home/page.html` and `summary` in its `page.json`.
4. Update the reports and `PIN`. Build, and look at each page.

## Rights

The license of the repo covers the code of the site. It does not cover the
pictures and the clips. The photos belong to their photographers, and the
marks on the car belong to their owners. BeamNG content is shown courtesy
of BeamNG GmbH. The STIX Two Math font has its own
[license](https://github.com/LonghornRacingElectric/lhre/blob/main/autonomy/website/fonts/STIX-LICENSE.txt).
