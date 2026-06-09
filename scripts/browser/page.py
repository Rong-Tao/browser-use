"""
Generic page operations over an existing Chrome (via CDP).

These are website-agnostic primitives. The design mirrors Claude Code's own
toolchain so the model can reason about the browser the same way it reasons
about a filesystem:

    read    ≈ Read      (inspect page content in several views)
    fill    ≈ Write      (type into an input)
    click   ≈ navigation (trigger a page action)
    goto    ≈ cd          (move to a URL / tab)

Golden rule baked into every command: never trust a function's return value to
decide "it worked" — read the page back and confirm from the actual DOM.
"""

import asyncio
import os
import re
os.environ.setdefault("NODE_NO_WARNINGS", "1")
from playwright.async_api import async_playwright

from browser.chrome import get_cdp_url
from browser.tabs import register, get_current

# Inline data: URIs (base64 images/fonts) can be hundreds of KB and bury the
# real markup. Reading HTML to find selectors never needs the bytes — collapse
# them to a short marker so the structure stays legible.
_DATA_URI_RE = re.compile(r'data:[^"\')\s]{40,}')


def _strip_data_uris(html):
    if not html:
        return html
    return _DATA_URI_RE.sub("data:<stripped>", html)


def _human_path(start, end):
    """A smooth, slightly-irregular pointer path from start to end.

    Not a teleport and not a straight line: a cubic Bézier with randomized
    control points (so the route curves and bows differently each time), sampled
    with ease-in-out timing (the pointer accelerates then decelerates), plus a
    little per-sample jitter and uneven dwell between samples. Returns a list of
    (x, y, dt_ms) — dt is how long to pause *after* moving to that point.
    """
    import math, random
    sx, sy = start
    ex, ey = end
    dist = math.hypot(ex - sx, ey - sy)
    n = max(12, min(40, int(dist / 9) + random.randint(4, 10)))

    # Control points pushed off the straight line by a perpendicular bow, with
    # independent random magnitude/sign per control point → a different arc each call.
    dx, dy = ex - sx, ey - sy
    plen = max(1.0, math.hypot(dx, dy))
    px, py = -dy / plen, dx / plen  # unit perpendicular
    bow = random.uniform(0.08, 0.22) * dist
    c1 = (sx + dx * 0.30 + px * bow * random.uniform(0.4, 1.0) * random.choice((1, -1)),
          sy + dy * 0.30 + py * bow * random.uniform(0.4, 1.0) * random.choice((1, -1)))
    c2 = (sx + dx * 0.65 + px * bow * random.uniform(0.2, 0.8) * random.choice((1, -1)),
          sy + dy * 0.65 + py * bow * random.uniform(0.2, 0.8) * random.choice((1, -1)))

    def bezier(t):
        u = 1 - t
        x = u**3 * sx + 3 * u**2 * t * c1[0] + 3 * u * t**2 * c2[0] + t**3 * ex
        y = u**3 * sy + 3 * u**2 * t * c1[1] + 3 * u * t**2 * c2[1] + t**3 * ey
        return x, y

    pts = []
    for i in range(1, n + 1):
        u = i / n
        t = u * u * (3 - 2 * u)  # smoothstep → ease-in-out (accelerate, decelerate)
        x, y = bezier(t)
        if i < n:  # jitter all but the final landing point
            j = max(0.4, 2.2 * math.sin(math.pi * u))  # most wobble mid-flight
            x += random.uniform(-j, j)
            y += random.uniform(-j, j)
        # Slower at the ends, quicker in the middle — and never perfectly even.
        speed = 0.4 + math.sin(math.pi * u)  # 0.4 .. 1.4
        dt = random.uniform(5, 16) / speed
        pts.append((x, y, dt))
    return pts


# Many sites probe navigator.webdriver to gate automation; hide it on new pages.
HIDE_WEBDRIVER = (
    "Object.defineProperty(navigator, 'webdriver', {get: () => undefined})"
)

# Internal Chrome pages we never want to treat as the user's "active" tab.
_INTERNAL_PREFIXES = ("devtools://", "chrome://newtab", "chrome-extension://", "about:blank")


async def _connect():
    """Open a CDP session to the running Chrome and return (playwright, browser, context)."""
    p = await async_playwright().start()
    browser = await p.chromium.connect_over_cdp(get_cdp_url())
    context = browser.contexts[0]
    return p, browser, context


async def _done(p):
    """Detach from CDP without closing the user's Chrome.

    Note: browser.close() would tear down the user's session — always p.stop()."""
    await p.stop()


async def _active_page(context):
    """Pick the tab the user is 'on' right now, website-agnostic.

    Strategy, in order:
      1. The URL we last registered as current (tabs registry) — keeps a chain
         of commands acting on the same page even when several tabs are open.
      2. Otherwise the front-most *visible* real tab.
      3. Otherwise the last real tab; if none, a fresh tab.
    """
    pages = [pg for pg in context.pages
             if not pg.url.startswith(_INTERNAL_PREFIXES)]

    _, cur_url = get_current()
    if cur_url:
        for pg in pages:
            if pg.url == cur_url:
                return pg

    for pg in reversed(pages):
        try:
            if await pg.evaluate("document.visibilityState") == "visible":
                return pg
        except Exception:
            continue

    if pages:
        return pages[-1]
    page = await context.new_page()
    await page.add_init_script(HIDE_WEBDRIVER)
    return page


# ── navigation ────────────────────────────────────────────────────────────────

async def open_url(url: str, new_tab: bool = False) -> dict:
    """Navigate to a URL. Reuses the active tab unless new_tab=True."""
    p, browser, context = await _connect()
    if new_tab:
        page = await context.new_page()
        await page.add_init_script(HIDE_WEBDRIVER)
    else:
        page = await _active_page(context)
    await page.goto(url, wait_until="domcontentloaded")
    await page.wait_for_timeout(1500)
    title = await page.title()
    final_url = page.url
    id_ = register(final_url, title)
    await _done(p)
    return {"ok": True, "title": title, "url": final_url, "id": id_}


async def goto(target: str) -> dict:
    """Jump to a short tab-ID (from `tabs`) or a full URL."""
    from browser.tabs import resolve, set_current
    # A registered short ID resolves to a URL; otherwise treat target as a URL.
    url = resolve(target)
    if url:
        result = await open_url(url)
        set_current(target)
        return result
    if "://" in target or target.startswith("www."):
        if target.startswith("www."):
            target = "https://" + target
        return await open_url(target)
    return {"ok": False, "error": f"'{target}' is neither a known tab ID nor a URL"}


async def list_open_tabs() -> dict:
    """Every *real* tab currently open in the browser (not just session-registered
    ones), each registered so it gets a short ID. Use to discover a tab that a
    target=_blank click opened in the background."""
    p, browser, context = await _connect()
    _, cur_url = get_current()
    out = []
    for pg in context.pages:
        if pg.url.startswith(_INTERNAL_PREFIXES):
            continue
        try:
            title = await pg.title()
        except Exception:
            title = ""
        id_ = register(pg.url, title)
        out.append({"id": id_, "url": pg.url, "title": title})
    # register() moves "current" to the last page; restore the prior current.
    if cur_url:
        for t in out:
            if t["url"] == cur_url:
                from browser.tabs import set_current
                set_current(t["id"])
                break
    await _done(p)
    return {"ok": True, "tabs": out}


async def focus_tab(match: str) -> dict:
    """Make an already-open tab the active one, matched by URL/title substring.

    This is tab *switching*, not navigation — it never calls goto/page.goto, so
    it's allowed under a "no goto except the first homepage open" rule. Prefers a
    visible match when several fit.
    """
    from browser.tabs import set_current
    p, browser, context = await _connect()
    cands = [pg for pg in context.pages if not pg.url.startswith(_INTERNAL_PREFIXES)]
    m = match.lower()
    matches = []
    for pg in cands:
        try:
            title = await pg.title()
        except Exception:
            title = ""
        if m in pg.url.lower() or m in (title or "").lower():
            matches.append((pg, title))
    if not matches:
        await _done(p)
        return {"ok": False, "error": f"no open tab matches {match!r}"}
    # Prefer a visible one.
    chosen = matches[0]
    for pg, title in matches:
        try:
            if await pg.evaluate("document.visibilityState") == "visible":
                chosen = (pg, title); break
        except Exception:
            continue
    pg, title = chosen
    try:
        await pg.bring_to_front()
    except Exception:
        pass
    id_ = register(pg.url, title)
    set_current(id_)
    await _done(p)
    return {"ok": True, "id": id_, "url": pg.url, "title": title}


# ── reading the page (the browser's Read tool) ──────────────────────────────────

async def get_page_info(mode: str = "text", selector: str = None) -> dict:
    """Inspect the active page. Modes:

      text      visible innerText (default) — the fastest way to see what's there
      links     every <a> as {text, href}
      html      full page HTML, or one element's outerHTML with --selector
      inputs    every input/select/textarea with id/class/placeholder/value
      selector  all elements matching a CSS selector (class/text/html preview)
    """
    p, browser, context = await _connect()
    page = await _active_page(context)
    title = await page.title()
    url = page.url

    if mode == "text":
        content = await page.evaluate("() => document.body.innerText")
        result = {"mode": "text", "content": content}
    elif mode == "links":
        links = await page.evaluate("""() =>
            [...document.querySelectorAll('a')]
            .map(a => ({text: a.innerText.trim(), href: a.href}))
            .filter(l => l.text && l.href && l.text.length < 60)
        """)
        result = {"mode": "links", "links": links}
    elif mode == "html":
        if selector:
            content = await page.evaluate(
                "(sel) => { const el = document.querySelector(sel); return el ? el.outerHTML : null; }",
                selector,
            )
        else:
            content = await page.content()
        result = {"mode": "html", "selector": selector, "content": _strip_data_uris(content)}
    elif mode == "inputs":
        inputs = await page.evaluate("""() =>
            [...document.querySelectorAll('input, select, textarea')]
            .map(el => ({
                tag: el.tagName, type: el.type, id: el.id,
                class: el.className, placeholder: el.placeholder,
                value: el.value, name: el.name
            }))
        """)
        result = {"mode": "inputs", "inputs": inputs}
    elif mode == "selector":
        if not selector:
            result = {"mode": "selector", "error": "selector mode needs --selector"}
        else:
            elements = await page.evaluate(
                """(sel) => [...document.querySelectorAll(sel)].map(el => ({
                    class: el.className,
                    text: el.innerText.trim().substring(0, 300),
                    html: el.outerHTML.substring(0, 500)
                }))""",
                selector,
            )
            for el in elements:
                el["html"] = _strip_data_uris(el.get("html"))
            result = {"mode": "selector", "selector": selector, "elements": elements}
    else:
        result = {"mode": mode, "error": f"unknown mode: {mode}"}

    result.update({"title": title, "url": url})
    await _done(p)
    return result


async def screenshot(path: str = None, selector: str = None, full_page: bool = False) -> dict:
    """Capture the page (or one element) to a PNG so Claude can read it as an image.

    A picture resolves ambiguity that text dumps can't — layout, which of three
    identical-looking buttons is highlighted, whether a modal is covering things.
    """
    import tempfile
    p, browser, context = await _connect()
    page = await _active_page(context)

    if not path:
        fd, path = tempfile.mkstemp(suffix=".png", prefix="browser-shot-")
        os.close(fd)

    try:
        if selector:
            el = page.locator(selector).first
            if await el.count() == 0:
                await _done(p)
                return {"ok": False, "error": f"no element matches: {selector}"}
            await el.scroll_into_view_if_needed()
            await el.screenshot(path=path)
        else:
            await page.screenshot(path=path, full_page=full_page)
    except Exception as e:
        await _done(p)
        return {"ok": False, "error": str(e)}

    title = await page.title()
    url = page.url
    register(url, title)
    await _done(p)
    return {"ok": True, "path": path, "title": title, "url": url}


# ── acting on the page (Write + navigation) ─────────────────────────────────────

async def fill_input(selector: str, value: str, press_enter: bool = False) -> dict:
    """Type into an input.

    Plain text boxes: a direct fill() is enough.
    React/Ant 'tag-input' components only register a value via per-character
    keystrokes followed by Enter — pass press_enter=True for those, otherwise
    the field looks filled in the DOM but the component's onChange never fired.
    """
    import random
    p, browser, context = await _connect()
    page = await _active_page(context)

    el = page.locator(selector).first
    if await el.count() == 0:
        await _done(p)
        return {"ok": False, "error": f"no element matches: {selector}"}

    await page.wait_for_timeout(random.randint(300, 600))
    try:
        await el.click(timeout=8000)
        if press_enter:
            await el.type(value, delay=50)
            await page.wait_for_timeout(300)
            await el.press("Enter")
            await page.wait_for_timeout(500)
        else:
            await el.fill(value, timeout=8000)
    except Exception as e:
        await _done(p)
        msg = str(e).splitlines()[0]
        if "not visible" in str(e) or "Timeout" in msg:
            msg = (f"found {selector!r} but couldn't type into it (hidden, "
                   "disabled, or covered). Screenshot to inspect, or pick the "
                   "actual visible field via --mode inputs.")
        return {"ok": False, "error": msg}
    await page.wait_for_timeout(random.randint(200, 400))

    # Read the value back so the caller can verify it actually landed.
    try:
        actual = await el.input_value()
    except Exception:
        actual = None
    title = await page.title()
    url = page.url
    id_ = register(url, title)
    await _done(p)
    return {"ok": True, "selector": selector, "value": value,
            "actual_value": actual, "id": id_, "title": title}


async def _onscreen(page, loc):
    """True if loc is visible AND its centre sits inside the viewport.

    Plain is_visible() isn't enough: sites hide duplicate widgets by parking them
    off-screen (e.g. left:-9999px) — those still report visible and have a box,
    so a coordinate click would fire into empty space."""
    try:
        if not await loc.is_visible():
            return False
        box = await loc.bounding_box()
        if not box or box["width"] < 1 or box["height"] < 1:
            return False
        vp = page.viewport_size or {"width": 1280, "height": 900}
        cx, cy = box["x"] + box["width"] / 2, box["y"] + box["height"] / 2
        return -2 <= cx <= vp["width"] + 2 and -2 <= cy <= vp["height"] + 2
    except Exception:
        return False


async def _pick(page, loc):
    """From a possibly-multi-match locator, prefer the first on-screen match,
    then the first merely-visible one, then the first at all."""
    n = await loc.count()
    if n == 0:
        return None
    for i in range(min(n, 25)):
        if await _onscreen(page, loc.nth(i)):
            return loc.nth(i)
    for i in range(min(n, 25)):
        try:
            if await loc.nth(i).is_visible():
                return loc.nth(i)
        except Exception:
            pass
    return loc.first


async def _resolve_clickable(page, text=None, selector=None, nth=0):
    """Resolve a click target to a single locator, or None if nothing matches.

    Prefers the first **on-screen** match (visible + centre inside the viewport)
    so hidden/off-screen duplicate widgets don't get picked over the real one.

    selector: the nth element matching a CSS selector. nth>0 is taken literally;
              nth==0 means "the first usable (on-screen) one".
    text:     most specific first — exact link role, exact button role, loose
              role matches, has-text on a/button/span, then any element whose
              exact (then loose) text matches (smallest matching element).
    """
    if selector:
        loc = page.locator(selector)
        if await loc.count() == 0:
            return None
        if nth:
            return loc.nth(nth) if await loc.count() > nth else None
        return await _pick(page, loc)
    for cand in (
        page.get_by_role("link", name=text, exact=True),
        page.get_by_role("button", name=text, exact=True),
        page.get_by_role("link", name=text),
        page.get_by_role("button", name=text),
        page.locator(f"a:has-text('{text}'), button:has-text('{text}'), span:has-text('{text}')"),
        page.get_by_text(text, exact=True),
        page.get_by_text(text),
    ):
        if await cand.count():
            picked = await _pick(page, cand)
            if picked is not None:
                return picked
    return None


def _click_error(e):
    msg = str(e).splitlines()[0]
    if "not visible" in str(e) or "Timeout" in msg:
        msg = ("element matched but isn't clickable (hidden, zero-size, or "
               "covered by an overlay). Screenshot to see what's there, or "
               "target the visible element instead.")
    return msg


async def click_link(text: str = None, selector: str = None, nth: int = 0) -> dict:
    """Click a link/button/any-text element via Playwright's actionability click.

    Fast and robust (auto-scrolls, waits for visibility, retries), but teleports
    the pointer to the element centre — no human-like trajectory. For flows where
    anti-bot heuristics watch pointer movement, use human_click instead.
    """
    import random
    p, browser, context = await _connect()
    page = await _active_page(context)

    link = await _resolve_clickable(page, text=text, selector=selector, nth=nth)
    if link is None:
        await _done(p)
        what = f"selector: {selector}" if selector else f"text: {text!r}"
        return {"ok": False, "error": f"no element found with {what}"}

    await page.wait_for_timeout(random.randint(800, 1800))
    try:
        await link.click(timeout=8000)
    except Exception as e:
        await _done(p)
        return {"ok": False, "error": _click_error(e)}
    await page.wait_for_timeout(2000)

    title = await page.title()
    url = page.url
    id_ = register(url, title)
    await _done(p)
    return {"ok": True, "id": id_, "title": title, "url": url}


async def click_xy(x: float, y: float) -> dict:
    """Human-like click at absolute viewport coordinates (CSS px).

    Last resort when no locator works — e.g. a control inside closed shadow DOM
    that you can only locate visually from a screenshot. Glides the real pointer
    there along the same curved/eased path, then presses. Read the page back."""
    import random
    p, browser, context = await _connect()
    page = await _active_page(context)
    try:
        start = (random.uniform(0.2, 0.8) * (page.viewport_size or {"width": 1280})["width"],
                 random.uniform(0.2, 0.8) * (page.viewport_size or {"height": 900})["height"])
        for (px, py, dt) in _human_path(start, (x, y)):
            await page.mouse.move(px, py)
            await page.wait_for_timeout(dt)
        await page.wait_for_timeout(random.randint(60, 180))
        await page.mouse.down()
        await page.wait_for_timeout(random.randint(40, 110))
        await page.mouse.up()
    except Exception as e:
        await _done(p)
        return {"ok": False, "error": str(e).splitlines()[0]}
    await page.wait_for_timeout(2000)
    title = await page.title(); url = page.url
    id_ = register(url, title); await _done(p)
    return {"ok": True, "id": id_, "title": title, "url": url, "point": [round(x), round(y)]}


async def get_box(selector: str) -> dict:
    """Return the on-screen bounding box (x,y,width,height, CSS px) of the first
    on-screen match — to compute an exact click point for click-xy."""
    p, browser, context = await _connect()
    page = await _active_page(context)
    loc = await _pick(page, page.locator(selector))
    if loc is None:
        await _done(p)
        return {"ok": False, "error": f"no element matches: {selector}"}
    box = await loc.bounding_box()
    await _done(p)
    if not box:
        return {"ok": False, "error": "element has no box (hidden/zero-size)"}
    return {"ok": True, "box": {k: round(v) for k, v in box.items()}}


async def human_click(text: str = None, selector: str = None, nth: int = 0,
                     bias_x: float = None, bias_y: float = None) -> dict:
    """Click like a human: move the real pointer along a jittery multi-step path
    to a point inside the target, hover, then press/release.

    Same targeting as `click` (text or --selector). bias_x/bias_y (0..1) aim at a
    specific fraction of the element box instead of a random near-centre point —
    needed when one element wraps several controls (e.g. a publish bar whose host
    contains both "save draft" on the left and "publish" on the right: bias_x≈0.75
    hits publish). Because it presses at real coordinates, it also triggers
    closed-shadow-DOM web components that ignore element.click(). Read back after.
    """
    import random
    p, browser, context = await _connect()
    page = await _active_page(context)

    link = await _resolve_clickable(page, text=text, selector=selector, nth=nth)
    if link is None:
        await _done(p)
        what = f"selector: {selector}" if selector else f"text: {text!r}"
        return {"ok": False, "error": f"no element found with {what}"}

    try:
        await link.scroll_into_view_if_needed(timeout=8000)
        box = await link.bounding_box()
    except Exception as e:
        await _done(p)
        return {"ok": False, "error": _click_error(e)}

    if not box or box["width"] < 1 or box["height"] < 1:
        # No usable box (zero-size / detached) — fall back to actionability click.
        try:
            await link.click(timeout=8000)
        except Exception as e:
            await _done(p)
            return {"ok": False, "error": _click_error(e)}
        title = await page.title(); url = page.url
        id_ = register(url, title); await _done(p)
        return {"ok": True, "id": id_, "title": title, "url": url, "human": False}

    # Aim at the requested fraction of the box, else a randomized point off centre.
    fx = bias_x if bias_x is not None else random.uniform(0.35, 0.65)
    fy = bias_y if bias_y is not None else random.uniform(0.35, 0.65)
    tx = box["x"] + box["width"] * fx
    ty = box["y"] + box["height"] * fy

    # Start from a plausible prior cursor position (each CLI call connects fresh,
    # so the engine's pointer is at 0,0 — begin somewhere near the target's side
    # of the viewport instead of always the corner).
    vp = page.viewport_size or {"width": 1280, "height": 900}
    start = (random.uniform(0.2, 0.8) * vp["width"], random.uniform(0.2, 0.8) * vp["height"])

    try:
        # Curved, eased, jittery glide to the target.
        for (x, y, dt) in _human_path(start, (tx, ty)):
            await page.mouse.move(x, y)
            await page.wait_for_timeout(dt)
        await page.wait_for_timeout(random.randint(60, 180))  # hover settle
        await page.mouse.down()
        await page.wait_for_timeout(random.randint(40, 110))  # press dwell
        await page.mouse.up()
    except Exception as e:
        await _done(p)
        return {"ok": False, "error": _click_error(e)}
    await page.wait_for_timeout(2000)

    title = await page.title()
    url = page.url
    id_ = register(url, title)
    await _done(p)
    return {"ok": True, "id": id_, "title": title, "url": url, "human": True,
            "point": [round(tx), round(ty)]}


async def type_text(text: str, selector: str = None, enter: bool = False,
                    delay: int = 30, enter_wait: int = 900) -> dict:
    """Type real keystrokes into the focused element (the Write for rich editors).

    For contenteditable editors (tiptap/ProseMirror, Quill, etc.) where `fill`
    can't set value. `\\n` in the text becomes an Enter press (new paragraph).
    --selector clicks that element first to focus it; omit it to type into
    whatever is already focused (so you can append tags after a body without
    moving the caret). --enter waits enter_wait ms then presses Enter — used to
    commit an autocomplete/topic suggestion (e.g. a #hashtag) after it pops up.
    Read the editor back afterwards to confirm the text landed.
    """
    p, browser, context = await _connect()
    page = await _active_page(context)

    if selector:
        loc = await _pick(page, page.locator(selector))
        if loc is None:
            await _done(p)
            return {"ok": False, "error": f"no element matches: {selector}"}
        try:
            await loc.click(timeout=8000)
        except Exception as e:
            await _done(p)
            return {"ok": False, "error": _click_error(e)}
        await page.wait_for_timeout(250)

    segs = text.split("\\n")  # CLI passes literal backslash-n for newlines
    try:
        for i, seg in enumerate(segs):
            if seg:
                await page.keyboard.type(seg, delay=delay)
            if i < len(segs) - 1:
                await page.keyboard.press("Enter")
                await page.wait_for_timeout(120)
        if enter:
            await page.wait_for_timeout(enter_wait)  # let the suggestion dropdown render
            await page.keyboard.press("Enter")
            await page.wait_for_timeout(300)
    except Exception as e:
        await _done(p)
        return {"ok": False, "error": str(e).splitlines()[0]}

    title = await page.title(); url = page.url
    id_ = register(url, title); await _done(p)
    return {"ok": True, "id": id_, "title": title}


async def upload_file(paths, selector: str = "input[type=file]") -> dict:
    """Set files on a file <input> (the only way to 'type' into one).

    Works even when the input is visually hidden (sites overlay a styled drop
    zone over a real input[type=file]) — Playwright sets the files directly. Pass
    one path or several. Read the page back after to confirm the preview appeared.
    """
    if isinstance(paths, str):
        paths = [paths]
    p, browser, context = await _connect()
    page = await _active_page(context)
    el = page.locator(selector).first
    if await el.count() == 0:
        await _done(p)
        return {"ok": False, "error": f"no file input matches: {selector}"}
    try:
        await el.set_input_files(paths)
    except Exception as e:
        await _done(p)
        return {"ok": False, "error": str(e).splitlines()[0]}
    await page.wait_for_timeout(1500)
    title = await page.title(); url = page.url
    id_ = register(url, title); await _done(p)
    return {"ok": True, "files": paths, "id": id_, "title": title, "url": url}


# ── session inspection ──────────────────────────────────────────────────────────

async def get_cookies(domain: str = None) -> dict:
    """List the browser context's cookies, optionally filtered by domain substring.

    Useful to confirm a login actually persisted (look for the site's session
    cookie, e.g. a `session` / `web_session` / `sid` cookie) and to see expiry —
    a thing the DOM can't tell you. Read-only: never edits or clears anything.
    """
    import time
    p, browser, context = await _connect()
    cookies = await context.cookies()
    await _done(p)
    if domain:
        d = domain.lower()
        cookies = [c for c in cookies if d in (c.get("domain") or "").lower()]
    now = time.time()
    out = []
    for c in cookies:
        exp = c.get("expires", -1)
        out.append({
            "name": c.get("name"),
            "domain": c.get("domain"),
            "value_len": len(c.get("value") or ""),
            "expires": exp,
            "expired": (exp not in (-1, 0) and exp < now),
            "http_only": c.get("httpOnly"),
            "secure": c.get("secure"),
        })
    return {"ok": True, "count": len(out), "cookies": out}
