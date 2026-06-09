#!/usr/bin/env python3
"""
Browser-use CLI — drive the user's real, already-logged-in Chrome.

Usage: uv run python main.py <command> [args]
Run with no args for the command list.
"""

import os
os.environ["NODE_NO_WARNINGS"] = "1"  # silence Playwright's Node deprecation noise

import asyncio
import typer
from rich.console import Console

app = typer.Typer(
    help="Drive an existing Chrome over CDP: read pages, fill inputs, click, screenshot.",
    no_args_is_help=True,
)
console = Console()


def _show_tab(id_: str = None, title: str = None, url: str = None):
    """Print the current tab after each command so the next step has its bearings."""
    if id_ is None:
        from browser.tabs import get_current, list_tabs
        id_, url = get_current()
        if id_ is None:
            return
        tabs = {e["id"]: e for e in list_tabs()}
        title = tabs.get(id_, {}).get("title", "")
    label = title or (url[:60] if url else "")
    console.print(f"  [dim]current tab:[/dim] [bold cyan]\\[{id_}][/bold cyan] {label}")


def _require_chrome():
    from browser.chrome import is_chrome_running
    if not is_chrome_running():
        console.print("[red]✗ Chrome is not running. Run: open-chrome[/red]")
        raise typer.Exit(1)


# ── chrome lifecycle ────────────────────────────────────────────────────────

@app.command()
def profiles():
    """List the Chrome profiles (accounts) available to launch.

    When more than one exists, ask the user which one before `open-chrome` —
    don't silently default to their personal account."""
    from browser.chrome import list_profiles
    found = list_profiles()
    if not found:
        console.print("[yellow]no Chrome profiles found[/yellow]")
        return
    for pr in found:
        acct = f"  [dim]{pr['account']}[/dim]" if pr["account"] else ""
        console.print(f"  [bold]{pr['dir']}[/bold]  {pr['name']}{acct}")


@app.command()
def open_chrome(
    profile: str = typer.Option(
        "Default", "--profile", "-p",
        help="Chrome profile directory to launch, e.g. 'Default' or 'Profile 1' (see `profiles`)",
    ),
):
    """Launch Chrome with the remote-debugging port on a chosen profile (logins/cookies carry over).

    If the user has more than one profile, list them with `profiles` and ask
    which account they want before launching — don't assume the default."""
    from browser.chrome import is_chrome_running, launch_chrome, list_profiles

    if is_chrome_running():
        console.print("[green]✓ Chrome already running on port 9222[/green]")
        console.print("  [dim]To switch profile, close that Chrome first, then re-run with --profile.[/dim]")
        raise typer.Exit(0)

    valid = {p["dir"] for p in list_profiles()}
    if valid and profile not in valid:
        console.print(f"[red]✗ unknown profile {profile!r}. Available:[/red]")
        for p in list_profiles():
            acct = f" ({p['account']})" if p["account"] else ""
            console.print(f"    {p['dir']}{acct}")
        raise typer.Exit(1)

    # New session: clear the previous tab map.
    from browser.tabs import REGISTRY_FILE
    if REGISTRY_FILE.exists():
        REGISTRY_FILE.unlink()

    console.print(f"Launching Chrome (profile: {profile})...")
    if launch_chrome(wait=30.0, profile=profile):
        console.print(f"[green]✓ Chrome started on profile {profile!r}, port 9222 ready[/green]")
    else:
        console.print("[red]✗ Chrome started but debug port not responding[/red]")
        raise typer.Exit(1)


@app.command()
def chrome_status():
    """Check whether the Chrome debug port is reachable."""
    from browser.chrome import is_chrome_running, CDP_URL
    if is_chrome_running():
        console.print(f"[green]✓ Chrome reachable at {CDP_URL}[/green]")
    else:
        console.print(f"[red]✗ Chrome not reachable at {CDP_URL}[/red]")
        console.print("  Run: [bold]uv run python main.py open-chrome[/bold]")
        raise typer.Exit(1)


# ── navigation ────────────────────────────────────────────────────────────────

@app.command()
def open(
    url: str = typer.Argument(..., help="URL to open, e.g. https://github.com"),
    new_tab: bool = typer.Option(False, "--new-tab", "-t", help="open in a new tab instead of reusing the active one"),
):
    """Navigate to a URL (reuses the active tab by default)."""
    _require_chrome()
    from browser.page import open_url
    console.print(f"Opening {url} ...")
    result = asyncio.run(open_url(url, new_tab=new_tab))
    console.print(f"[green]✓ {result['title']}[/green]")
    console.print(f"  {result['url']}")
    _show_tab(result["id"], result["title"], result["url"])


@app.command()
def goto(target: str = typer.Argument(..., metavar="ID_OR_URL", help="a short tab ID (from `tabs`) or a full URL")):
    """Jump to a known tab by its short ID, or to any URL."""
    _require_chrome()
    from browser.page import goto as _goto
    result = asyncio.run(_goto(target))
    if result["ok"]:
        console.print(f"[green]✓ {result['title']}[/green]")
        _show_tab(result["id"], result["title"], result.get("url"))
    else:
        console.print(f"[red]✗ {result['error']}[/red]")
        raise typer.Exit(1)


# ── reading the page ────────────────────────────────────────────────────────

@app.command()
def get_tab_info(
    mode: str = typer.Option("text", "--mode", "-m", help="text | links | html | inputs | selector"),
    selector: str = typer.Option(None, "--selector", "-s", help="CSS selector for html/selector modes"),
    limit: int = typer.Option(2000, "--limit", "-l", help="truncate text output (0 = no limit)"),
):
    """Read the active page — the browser's Read tool.

    \b
    text      visible page text (default; start here to see what's on the page)
    links     all links as [text -> URL]
    html      page HTML; with --selector, just that element's outerHTML
    inputs    every input/select/textarea (id/class/placeholder/value)
    selector  all elements matching --selector (class + text + html preview)
    """
    _require_chrome()
    from browser.page import get_page_info
    result = asyncio.run(get_page_info(mode=mode, selector=selector))

    console.print(f"[dim]page:[/dim] {result['title']}  [dim]{result['url']}[/dim]")
    if result.get("error"):
        console.print(f"[red]✗ {result['error']}[/red]")
        raise typer.Exit(1)

    if mode == "text":
        text = result.get("content", "")
        if limit > 0 and len(text) > limit:
            text = text[:limit] + "…"
        console.print(text)
    elif mode == "links":
        for lnk in result.get("links", []):
            console.print(f"  {lnk['text']!r:25} -> {lnk['href'][:80]}")
    elif mode == "html":
        console.print((result.get("content") or "[red]not found[/red]")[:3000])
    elif mode == "inputs":
        for inp in result.get("inputs", []):
            console.print(f"  [{inp['tag']}] id={inp['id']!r} placeholder={inp['placeholder']!r} class={inp['class'][:40]!r}")
    elif mode == "selector":
        els = result.get("elements", [])
        console.print(f"{len(els)} element(s) matched")
        for i, el in enumerate(els, 1):
            console.print(f"\n  [{i}] class={el['class'][:50]!r}")
            console.print(f"      text={el['text'][:150]!r}")
    _show_tab()


@app.command("type")
def type_cmd(
    text: str = typer.Argument(..., help="text to type; use \\n for new paragraphs"),
    selector: str = typer.Option(None, "--selector", "-s", help="click this element to focus first (omit to type into the already-focused element)"),
    enter: bool = typer.Option(False, "--enter", "-e", help="after typing, wait then press Enter (commit an autocomplete/#hashtag suggestion)"),
    delay: int = typer.Option(30, "--delay", help="per-character delay ms"),
    enter_wait: int = typer.Option(900, "--enter-wait", help="ms to wait before the trailing Enter (suggestion render time)"),
):
    """Type real keystrokes — the Write for contenteditable rich editors (tiptap,
    ProseMirror…) that `fill` can't drive. Read the editor back after to verify."""
    _require_chrome()
    from browser.page import type_text
    result = asyncio.run(type_text(text, selector=selector, enter=enter, delay=delay, enter_wait=enter_wait))
    if result["ok"]:
        console.print(f"[green]✓ typed[/green]" + (" + Enter" if enter else ""))
        _show_tab(result["id"], result["title"])
    else:
        console.print(f"[red]✗ {result['error']}[/red]")
        raise typer.Exit(1)


@app.command()
def upload(
    path: str = typer.Argument(..., help="file path on the machine running Chrome, e.g. /tmp/x.webp"),
    selector: str = typer.Option("input[type=file]", "--selector", "-s", help="the file input (default: first input[type=file])"),
):
    """Upload a file into a file <input> — the Write for file pickers.

    Works even when the input is hidden behind a styled drop zone. The path is on
    the machine where Chrome runs (the home machine), not this VM. Read the page
    back after to confirm the upload/preview took."""
    _require_chrome()
    from browser.page import upload_file
    result = asyncio.run(upload_file(path, selector=selector))
    if result["ok"]:
        console.print(f"[green]✓ uploaded[/green] {path}")
        _show_tab(result["id"], result["title"])
    else:
        console.print(f"[red]✗ {result['error']}[/red]")
        raise typer.Exit(1)


@app.command()
def cookies(
    domain: str = typer.Option(None, "--domain", "-d", help="only cookies whose domain contains this, e.g. 'github'"),
):
    """List the browser's cookies (names/domain/expiry), to confirm a session persisted.

    Values are never printed — only their length — so this is safe to log.
    Look for the site's session cookie (e.g. `web_session`) and that it isn't
    expired to verify a login took. Read-only."""
    _require_chrome()
    from browser.page import get_cookies
    result = asyncio.run(get_cookies(domain=domain))
    cks = result.get("cookies", [])
    console.print(f"{result['count']} cookie(s)" + (f" for domain ~{domain!r}" if domain else ""))
    for c in cks:
        when = "session" if c["expires"] in (-1, 0) else (
            "[red]EXPIRED[/red]" if c["expired"] else "valid")
        flags = "".join(f for f, on in (("H", c["http_only"]), ("S", c["secure"])) if on)
        console.print(f"  [bold]{c['name']}[/bold]  {c['domain']}  len={c['value_len']}  {when}  {flags}")


@app.command()
def screenshot(
    out: str = typer.Option(None, "--out", "-o", help="output PNG path (default: a temp file, path printed)"),
    selector: str = typer.Option(None, "--selector", "-s", help="screenshot just this element"),
    full_page: bool = typer.Option(False, "--full-page", "-f", help="capture the whole scrollable page"),
):
    """Screenshot the page (or one element) to a PNG, then Read that file as an image.

    Use this when text views are ambiguous — to see layout, which element is
    highlighted, or whether a popup is in the way."""
    _require_chrome()
    from browser.page import screenshot as _shot
    result = asyncio.run(_shot(path=out, selector=selector, full_page=full_page))
    if result["ok"]:
        console.print(f"[green]✓ saved screenshot[/green] → {result['path']}")
        console.print(f"  [dim]Read this file to view it.[/dim]")
        _show_tab()
    else:
        console.print(f"[red]✗ {result['error']}[/red]")
        raise typer.Exit(1)


# ── acting on the page ──────────────────────────────────────────────────────

@app.command()
def fill(
    selector: str = typer.Argument(..., help="CSS selector, e.g. '#search' or '.query-input'"),
    value: str = typer.Argument(..., help="text to type"),
    press_enter: bool = typer.Option(False, "--enter", "-e", help="press Enter after (required for React/Ant tag-inputs)"),
):
    """Fill an input. Plain boxes work as-is; React/Ant tag-inputs need --enter."""
    _require_chrome()
    from browser.page import fill_input
    result = asyncio.run(fill_input(selector, value, press_enter=press_enter))
    if result["ok"]:
        actual = result.get("actual_value")
        suffix = " (Enter pressed)" if press_enter else ""
        console.print(f"[green]✓ filled {value!r}{suffix}[/green]")
        if actual is not None and actual != value:
            console.print(f"  [yellow]⚠ page now reads {actual!r} — verify before continuing[/yellow]")
        _show_tab(result["id"], result["title"])
    else:
        console.print(f"[red]✗ {result['error']}[/red]")
        raise typer.Exit(1)


@app.command()
def click(
    texts: list[str] = typer.Argument(None, help="visible texts to click in order, e.g.: 'Sign in' Continue"),
    selector: str = typer.Option(None, "--selector", "-s", help="click by CSS selector instead of text"),
    nth: int = typer.Option(0, "--nth", "-n", help="Nth match (0 = first)"),
    bias_x: float = typer.Option(None, "--bias-x", help="aim at this fraction (0..1) of the element width, e.g. 0.75 for a control on the right side of a wide host"),
    bias_y: float = typer.Option(None, "--bias-y", help="aim at this fraction (0..1) of the element height"),
):
    """Click by visible text (links, buttons, or any element with that exact text;
    one or many in order) or by CSS selector.

    Always human-like: the real pointer glides to the target along a curved,
    eased, slightly-irregular path (so sites that score pointer movement see
    human motion), then presses — which also fires closed-shadow-DOM web
    components that ignore element.click(). Falls back to a plain actionability
    click only when the element has no on-screen box. --bias-x/--bias-y aim at a
    fraction of the box (for a host wrapping several controls, e.g. a publish bar:
    --bias-x 0.75 for the right-hand button). Always read the page back after."""
    _require_chrome()
    from browser.page import human_click as _click

    last = None
    if selector:
        console.print(f"clicking selector {selector!r} [{nth}]...")
        result = asyncio.run(_click(selector=selector, nth=nth, bias_x=bias_x, bias_y=bias_y))
        if result["ok"]:
            how = f" @ {result['point']}" if result.get("point") else ""
            console.print(f"[green]✓ clicked[/green] → {result['title']}{how}")
            last = result
        else:
            console.print(f"[red]✗ {result['error']}[/red]")
            raise typer.Exit(1)
    for text in (texts or []):
        console.print(f"clicking {text!r}...")
        result = asyncio.run(_click(text=text, bias_x=bias_x, bias_y=bias_y))
        if result["ok"]:
            how = f" @ {result['point']}" if result.get("point") else ""
            console.print(f"[green]✓ clicked[/green] → {result['title']}{how}")
            last = result
        else:
            console.print(f"[red]✗ no match for {text!r}: {result['error']}[/red]")
            raise typer.Exit(1)
    if last:
        _show_tab(last["id"], last["title"])


@app.command()
def click_xy(
    x: float = typer.Argument(..., help="viewport X (CSS px)"),
    y: float = typer.Argument(..., help="viewport Y (CSS px)"),
):
    """Human-like click at absolute viewport coordinates — last resort for a
    control you can only find visually (e.g. inside closed shadow DOM)."""
    _require_chrome()
    from browser.page import click_xy as _cxy
    result = asyncio.run(_cxy(x, y))
    if result["ok"]:
        console.print(f"[green]✓ clicked[/green] @ {result['point']} → {result['title']}")
        _show_tab(result["id"], result["title"])
    else:
        console.print(f"[red]✗ {result['error']}[/red]")
        raise typer.Exit(1)


@app.command()
def box(
    selector: str = typer.Argument(..., help="CSS selector"),
):
    """Print an element's on-screen box (x,y,width,height) — to compute a click-xy point."""
    _require_chrome()
    from browser.page import get_box
    result = asyncio.run(get_box(selector))
    if result["ok"]:
        b = result["box"]
        console.print(f"  box: x={b['x']} y={b['y']} w={b['width']} h={b['height']}  "
                      f"[dim]centre=({b['x']+b['width']//2},{b['y']+b['height']//2})[/dim]")
    else:
        console.print(f"[red]✗ {result['error']}[/red]")
        raise typer.Exit(1)


# ── tab management ──────────────────────────────────────────────────────────

@app.command()
def tabs(
    all_open: bool = typer.Option(False, "--all", "-a", help="list every tab open in the browser now (incl. ones a _blank click opened), not just session-registered ones"),
):
    """List tabs with their short IDs. Default: pages visited this session.
    --all: every tab currently open in the browser (discovers background tabs)."""
    if all_open:
        _require_chrome()
        from browser.page import list_open_tabs
        result = asyncio.run(list_open_tabs())
        for t in result["tabs"]:
            console.print(f"  [bold]{t['id']}[/bold]  {t['title'] or t['url'][:60]}  [dim]{t['url'][:70]}[/dim]")
        return
    from browser.tabs import list_tabs
    entries = list_tabs()
    if not entries:
        console.print("no tabs recorded yet")
        return
    for e in entries:
        marker = " ← current" if e["current"] else ""
        console.print(f"  [bold]{e['id']}[/bold]  {e['title'] or e['url'][:60]}{marker}")


@app.command()
def focus(
    match: str = typer.Argument(..., help="URL or title substring of an already-open tab, e.g. 'creator' or 'publish'"),
):
    """Switch the active tab to an already-open one (by URL/title substring).

    Tab switching, NOT navigation — never calls goto/page.goto, so it's safe
    under a no-goto rule. Use after a target=_blank click opened a new tab."""
    _require_chrome()
    from browser.page import focus_tab
    result = asyncio.run(focus_tab(match))
    if result["ok"]:
        console.print(f"[green]✓ focused[/green] → {result['title']}")
        console.print(f"  {result['url']}")
        _show_tab(result["id"], result["title"], result["url"])
    else:
        console.print(f"[red]✗ {result['error']}[/red]")
        raise typer.Exit(1)


@app.command()
def get_current_tab():
    """Show the active tab's short ID, title, and URL."""
    from browser.tabs import get_current, list_tabs
    id_, url = get_current()
    if id_ is None:
        console.print("[yellow]no tab recorded yet — run `open <url>` first[/yellow]")
        raise typer.Exit(1)
    tabs = {e["id"]: e for e in list_tabs()}
    title = tabs.get(id_, {}).get("title", "")
    console.print(f"[bold cyan]\\[{id_}][/bold cyan] {title}")
    console.print(f"  URL: {url}")


if __name__ == "__main__":
    app()
