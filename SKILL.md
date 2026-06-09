---
name: browser-use
description: >
  Drive the user's own already-open, already-logged-in Chrome from the command
  line — read pages, fill forms, click buttons, navigate, and screenshot any
  website. Works by attaching to a real Chrome over CDP (port 9222) and reusing
  its real profile, so logins, cookies, and 2FA sessions all carry over and
  nothing needs re-authenticating. Use this skill whenever a task means
  operating a website in a browser: "log into X and check Y", "go to this admin
  page and toggle Z", "fill out this form on site W", "grab the table from that
  internal dashboard", "click through this multi-step flow", "is there a
  notification on my account", or scraping/automating any page that sits behind
  a login. Trigger it even when the user names a specific site rather than the
  word "browser" — if the work happens on a web page they're signed into, this
  is the tool. (For purely public pages with no login and no interaction, a
  plain WebFetch may be simpler; this skill shines when state, auth, or clicking
  is involved.)
---

# Browser-use — drive a real Chrome from the CLI

This skill gives you a small command-line tool that attaches to the user's
**existing Chrome** over the DevTools Protocol (CDP). Because it reuses their
real browser profile, every site they're already logged into stays logged in —
no passwords, no re-auth, no fresh headless session that trips bot detection.

## Mental model: the browser is a filesystem you can read and write

The commands deliberately mirror your own toolchain. Reason about a web page the
same way you reason about code:

| Browser command | Analogous to | What it does |
|---|---|---|
| `get-tab-info` | **Read** | inspect the page (text / links / inputs / html / selector) |
| `screenshot` | **Read (image)** | see layout and visual state when text isn't enough |
| `fill` | **Write** | type into an input |
| `click` | running a command | trigger a page action / navigate |
| `open`, `goto` | **cd** | move to a URL or a known tab |
| `tabs`, `get-current-tab` | **ls / pwd** | see where you are |

### The one rule that matters most

**Never decide "it worked" from a command's exit code. Read the page back and
confirm from the actual DOM.** A click can return success while a modal silently
swallowed it; a fill can populate the input visually while the framework's
state never updated. After any action that changes the page, verify with
`get-tab-info` before moving on — the text output tells you page title, visible
content, and current URL, which is enough for the vast majority of checks.
Reach for `screenshot` only when visual layout itself is the question (e.g., is
a dropdown open, are two buttons visually overlapping, does a chart render
correctly). Don't screenshot just to confirm text you could read with
`get-tab-info`.

## Operating doctrine: explore vs. re-use

Every flow has two regimes. **Optimize for success rate first, total action
count second** — a flow that lands reliably beats a shorter one that trips
detection or misclicks.

**Explore — the first time through any flow** (a site/page/step you have no
recorded SOP for):
- **Strict read→act→read loop. One act at a time.** Read the page, do exactly
  one action (`fill`/`click`), then read back and confirm the DOM
  changed the way you expected — *before* the next act.
- **Never batch multiple acts blind.** Firing several clicks/fills in one go
  without reading between them is how you misfire, and how sites flag scripted
  bursts (and get you rate-limited or banned). Slower-but-verified wins.
- Discover selectors with `get-tab-info --mode selector/inputs/html`; never
  guess. Confirm a selector matches before acting on it.
- **As you go, write down the SOP**: the exact ordered steps, the selectors that
  worked, the read-back signal that proved each step, and any gotcha. The SOP is
  the output of exploration.

**Re-use — once an SOP exists** for this flow:
- Follow the recorded steps. You may chain deterministic steps with `&&` (read
  once at the end) where the SOP says it's safe, but still read back at each
  decision point and at the end.
- If a step's read-back doesn't match the SOP, you've fallen out of re-use →
  drop back to explore for that step, fix it, and update the SOP.

SOPs are **site/task-specific and live with the project that owns the flow**
(e.g. `your-project/sop/login.md`, `.../publish.md`), *not* here. This skill
stays **generic** — primitives only. Specific flows (how to log in to a given
site, how to publish a post there) belong in that project's SOP.

## Self-evolution: improve the tool as you use it

This tool is expected to get better through use. Treat friction as a signal:

- When a command can't do what a step needs, or a read view buries the thing you
  need (e.g. base64 `data:` URIs drowning the HTML), **fix the tool**, don't
  work around it inline. Prefer extending an existing command or adding a new
  generic one over one-off Playwright scripts.
- Keep additions **generic** (a `cookies` reader, an `upload`, a `box`) —
  anything site-specific is an SOP, not a command.
- After a flow, **reflect**: what failed or needed a retry? what was slower than
  it should be? what almost tripped detection? Turn each answer into either a
  tool change or an SOP note.
- The loop is: edit the skill's `scripts/`, deploy to wherever Chrome runs (if
  that's a remote machine, copy the changed files over), verify the change, and
  **update this SKILL.md** so the next run inherits the improvement.

## Setup (once per session)

All commands run from the skill's `scripts/` directory via `uv`:

```bash
cd <skill-path>/scripts
uv run python main.py <command>
```

Start every session by making sure Chrome is up with the debug port:

```bash
uv run python main.py chrome-status     # already running?
uv run python main.py profiles          # which accounts exist?
uv run python main.py open-chrome --profile "Profile 1"   # launch the chosen one
```

**Pick the right account first.** Many people keep several Chrome profiles
(e.g. a personal and a work Google account), and which one is "logged in" to a
given site differs between them. Before launching, run `profiles` to see what's
available. **If there's more than one, ask the user which account to use** —
don't silently default to `Default` (often the personal account). Pass the
chosen directory to `open-chrome --profile "<dir>"`. With a single profile,
plain `open-chrome` is fine.

`open-chrome` copies the chosen profile to `/tmp/chrome-debug` the first time
(Chrome refuses remote debugging on the live profile directory) and launches in
headed mode so the user can watch and intervene. It auto-dismisses the "restore
session" / crash bubbles.

To **switch profiles**, the running debug Chrome must be closed first — a single
debug port serves one profile at a time. `open-chrome` tells you if Chrome is
already up.

> First run only: `uv run playwright install chromium` if Playwright complains
> about missing browsers. The CLI talks to the user's *system* Chrome, but
> Playwright still needs its driver.

## Command reference

```bash
# Chrome lifecycle
uv run python main.py profiles                 # list accounts (ask user if >1)
uv run python main.py open-chrome              # launch Default profile + clear tab map
uv run python main.py open-chrome -p "Profile 1"  # launch a specific profile
uv run python main.py chrome-status            # is the debug port up?

# Navigate
uv run python main.py open https://github.com  # reuse active tab
uv run python main.py open <url> --new-tab      # or open a fresh tab
uv run python main.py goto <ID>                 # jump to a known tab by short ID
uv run python main.py goto <url>                # ...or any URL

# Read the page
uv run python main.py get-tab-info                              # visible text (start here)
uv run python main.py get-tab-info --mode links                # all links
uv run python main.py get-tab-info --mode inputs               # all form fields
uv run python main.py get-tab-info --mode selector -s ".row"   # elements matching a selector
uv run python main.py get-tab-info --mode html -s "#main"      # one element's HTML (data: URIs stripped)
uv run python main.py screenshot                               # PNG of the viewport (then Read it)
uv run python main.py screenshot -s ".chart" -o /tmp/c.png     # one element
uv run python main.py screenshot --full-page                   # whole scrollable page
uv run python main.py cookies                                  # list cookies — confirm a login persisted
uv run python main.py cookies -d github                       # only one domain's cookies (look for the session cookie)

# Act on the page
uv run python main.py fill "#search" "playwright"              # plain input
uv run python main.py fill ".tag-input" "AI" --enter           # React/Ant tag-input (needs Enter)
uv run python main.py type --selector ".tiptap" "line1\nline2" # contenteditable rich editor (fill can't); \n = Enter
uv run python main.py type "#ai" --enter                       # type into focused elem, wait, Enter (commit a #hashtag)
uv run python main.py upload /tmp/pic.webp                     # set a file on a file <input> (even hidden ones)
uv run python main.py click "Sign in"                          # by visible text (human pointer by default)
uv run python main.py click "Filters" "Apply"                  # several, in order
uv run python main.py click --selector ".modal-close"          # by CSS selector
uv run python main.py click --selector ".item" --nth 2         # the 3rd match
uv run python main.py click --selector ".bar" --bias-x 0.75    # aim at the right-hand control inside a wide host
uv run python main.py click-xy 677 726                         # human click at absolute coords (shadow-DOM last resort)

# Geometry / tabs
uv run python main.py box ".toolbar .submit"   # an element's on-screen box (x/y/w/h + centre) → compute click-xy
uv run python main.py tabs                     # pages visited this session
uv run python main.py tabs --all               # every tab open now (finds a _blank-opened background tab)
uv run python main.py focus "creator"          # switch active tab to an open one by URL/title (NOT navigation)
uv run python main.py get-current-tab          # where am I now
```

## How to explore an unfamiliar page

You won't know a new site's selectors in advance — discover them, don't guess.
This is the same loop you'd use to understand unfamiliar code:

1. `get-tab-info` (text) — what's on the page, what state is it in? This is
   almost always sufficient; prefer it over screenshots for any question that
   text can answer.
2. `get-tab-info --mode inputs` — find the fields you need to fill.
3. `get-tab-info --mode selector -s "<guess>"` — confirm a selector exists and
   see what it actually matches *before* you act on it.
4. `get-tab-info --mode links` — find navigation targets.
5. `screenshot` — only when layout itself matters: is a dropdown visually open,
   are elements overlapping, does a chart or image render correctly. Not as a
   substitute for reading text you could get from `get-tab-info`.

Prefer these tools over writing one-off inline Playwright scripts. The tools
keep you honest about reading state back, and they're already battle-tested for
the connect/dismiss/verify dance.

## Chaining commands to reduce round-trips

Every separate Bash call costs a tool round-trip. When you already know the
next step regardless of what the page shows, chain commands in one call with
`&&` and read the result once at the end:

```bash
# Navigate and immediately read — no reason to split these
uv run python main.py open https://example.com && uv run python main.py get-tab-info

# Click then verify — one call, one read
uv run python main.py click "Sign in" && sleep 1 && uv run python main.py get-tab-info

# Fill a field and confirm it took
uv run python main.py fill "#email" "user@example.com" && uv run python main.py get-tab-info --mode inputs

# Multi-step form: fill several fields, then read once at the end
uv run python main.py fill "#first" "Ada" && \
uv run python main.py fill "#last" "Lovelace" && \
uv run python main.py click "Submit" && sleep 1 && \
uv run python main.py get-tab-info
```

**When to chain vs. when to stop and look first:**

- **Chain freely** when the sequence is deterministic — you'd take the same next
  action no matter what the page currently says (e.g., open → read, fill → verify,
  click a known button → check result).
- **Stop and read first** when the next action depends on what's on the page —
  e.g., you don't know which selector to use, the page might have branched to an
  error state, or you need to find a link whose text you don't know in advance.

The `sleep 1` after a click is a lightweight guard for pages that animate or
redirect; omit it for pages you know respond instantly.

## Filling inputs: the tag-input trap

Plain `<input>` boxes take a direct value — `fill "#sel" "value"` is enough.

Many modern sites (anything built on React, Ant Design, or similar) use
**tag-input** widgets where the visible box is a façade. Setting `.value`
directly doesn't fire the component's `onChange`, so the field *looks* filled
but the app never registered it. For those, use `--enter`, which types
character-by-character and presses Enter to commit the tag:

```bash
uv run python main.py fill ".search-component-input" "machine learning" --enter
```

If you fill a box and the page doesn't react, suspect this and retry with
`--enter`. The CLI prints the value it reads back from the field so you can
catch a mismatch immediately.

## Clicking reliably

`click "text"` tries the most specific match first (exact link, exact button),
then loose role matches, then falls back to **any element** whose exact text
matches (covers clickable `<div>`/`<li>`/role-less widgets — e.g. a QR
a "Refresh" overlay `<div>`), so plain cases just work. When several elements share the
text, or the target has no stable text, switch to `--selector` (optionally with
`--nth`). After a click that should navigate or open something, **read the page
back** — don't assume.

**`click` is always human-like.** It glides the real pointer to a randomized
point inside the target along a curved, eased, slightly-irregular Bézier path
(accelerate then decelerate, per-move jitter, uneven timing, different every
call) — so sites that score pointer movement for bot detection see human motion,
not a teleport. The coordinate press also fires closed-shadow-DOM web components
that ignore `element.click()`. It auto-falls back to a plain actionability click
only when the element has no on-screen box. For a host that wraps several
controls, `click --bias-x/-y` aims at a fraction of the box; when nothing is
locatable (closed shadow DOM), `box` + `click-xy` clicks measured absolute
coordinates.

Common friction and fixes:

| Symptom | Likely cause / fix |
|---|---|
| click "succeeds" but nothing changed | a modal/overlay intercepted it — `screenshot`, close the overlay first |
| can't find a button by text | it may be an icon button — find it via `--mode selector` and click `--selector` |
| filled field has no effect | tag-input — retry with `--enter` |
| element is off-screen | screenshot/element-shot scrolls it into view; for actions, the page lazy-loads — scroll may be needed |

## Login walls — stop, don't improvise

If a page turns out to be a **login/auth screen** (URL contains `login`/`signin`,
or the text shows "sign in" / "log in" / a password field where you expected
content), the user's session has expired. **Do not attempt to type credentials
or work around it.** Stop and tell the user:

> This page is asking me to log in — your session looks expired. Please sign in
> in the Chrome window, then tell me and I'll continue.

Resume once they confirm. Automating someone's credentials is exactly the kind
of thing to leave to the human. Once they say they're in, **verify before
continuing**: the login overlay should be gone (`get-tab-info --mode selector -s
".login-container"` → 0 matches) *and* the session cookie should be present
(`cookies -d <site>` shows the site's session cookie, valid, not expired) — the
DOM alone can look logged-in transiently, the cookie is the durable proof.

## Architecture (for when you need to extend it)

```
scripts/
├── main.py            # Typer CLI — thin command layer
└── browser/
    ├── chrome.py      # launch Chrome w/ debug port, CDP connection, binary/display autodetect
    ├── page.py        # the generic page primitives (open/read/fill/click/screenshot)
    └── tabs.py        # short-ID ↔ URL registry, fcntl-locked (safe across parallel agents)
```

- The CLI never closes the user's Chrome — it detaches the CDP session
  (`p.stop()`), because `browser.close()` would kill their windows.
- Tab IDs persist in `scripts/.current_tab.json`, cleared on each `open-chrome`.
  This lets a chain of commands keep operating on the same tab, and lets
  parallel agents each address a specific tab by ID.
- This skill is intentionally **site-agnostic**. If you're automating a
  specific site repeatedly and accumulate site-specific knowledge (stable
  selectors, multi-step flows, quirks), that belongs in a *separate*
  site-specific skill that calls these same primitives — keep this one general.
