"""
Chrome management — launch with debug port, connect via CDP.
"""

import os
import subprocess
import time
import shutil
from pathlib import Path

import socket


def _detect_chrome_bin() -> str:
    """Find the Chrome/Chromium binary: $CHROME_BIN > common paths > PATH lookup."""
    if os.environ.get("CHROME_BIN") and Path(os.environ["CHROME_BIN"]).exists():
        return os.environ["CHROME_BIN"]
    for candidate in (
        "/opt/google/chrome/chrome",
        "/usr/bin/google-chrome",
        "/usr/bin/google-chrome-stable",
        "/usr/bin/chromium",
        "/usr/bin/chromium-browser",
        "/snap/bin/chromium",
    ):
        if Path(candidate).exists():
            return candidate
    found = shutil.which("google-chrome") or shutil.which("chromium") or shutil.which("chrome")
    return found or "/opt/google/chrome/chrome"


CHROME_BIN = _detect_chrome_bin()
CHROME_CONFIG = Path.home() / ".config/google-chrome"   # the user-data-dir holding all profiles
DEBUG_PROFILE = Path("/tmp/chrome-debug")
DEBUG_PORT = 9222
CDP_URL = f"http://localhost:{DEBUG_PORT}"  # must be 'localhost', not IP — Chrome rejects IP host headers


def list_profiles() -> list[dict]:
    """List the user's Chrome profiles with friendly names/accounts.

    Reads `Local State`'s info_cache (dir -> {name, user_name}). Falls back to
    bare directory scanning if that file is missing or unreadable.
    """
    import json
    profiles = []
    state = CHROME_CONFIG / "Local State"
    if state.exists():
        try:
            cache = json.loads(state.read_text()).get("profile", {}).get("info_cache", {})
            for d, meta in cache.items():
                if (CHROME_CONFIG / d).exists():
                    profiles.append({
                        "dir": d,
                        "name": meta.get("name") or d,
                        "account": meta.get("user_name") or meta.get("gaia_name") or "",
                    })
        except Exception:
            pass
    if not profiles:  # fallback: scan dirs that look like profiles
        for d in sorted(CHROME_CONFIG.glob("*")):
            if d.is_dir() and (d.name == "Default" or d.name.startswith("Profile ")):
                profiles.append({"dir": d.name, "name": d.name, "account": ""})
    return profiles


def _detect_display() -> str:
    """Pick a usable X display: env var > first socket in /tmp/.X11-unix > :0."""
    if os.environ.get("DISPLAY"):
        return os.environ["DISPLAY"]
    sockets = sorted(Path("/tmp/.X11-unix").glob("X*"))
    if sockets:
        return f":{sockets[0].name[1:]}"
    return ":0"


def _detect_xauthority() -> str | None:
    """Find the Xauthority file: env var > ~/.Xauthority > mutter/gdm xwayland auth."""
    if os.environ.get("XAUTHORITY") and Path(os.environ["XAUTHORITY"]).exists():
        return os.environ["XAUTHORITY"]
    home_xauth = Path.home() / ".Xauthority"
    if home_xauth.exists():
        return str(home_xauth)
    # Wayland/Mutter puts it in /run/user/<uid>/.mutter-Xwaylandauth.*
    uid = os.getuid()
    candidates = sorted(Path(f"/run/user/{uid}").glob("*.xauth*")) + \
                 sorted(Path(f"/run/user/{uid}").glob(".mutter-Xwaylandauth*")) + \
                 sorted(Path(f"/run/user/{uid}").glob(".xwayland-auth*"))
    if candidates:
        return str(candidates[0])
    return None


def is_chrome_running() -> bool:
    try:
        with socket.create_connection(("127.0.0.1", DEBUG_PORT), timeout=2):
            return True
    except OSError:
        return False


def prepare_profile(profile: str = "Default") -> Path:
    """Copy the chosen real Chrome profile into the temp user-data-dir.

    Chrome refuses remote debugging on the live profile directory, so we work on
    a copy under /tmp/chrome-debug. Each profile is copied once (skipped if the
    copy already exists). The top-level `Local State` is copied too so Chrome
    shows the right account name. Returns the temp user-data-dir.
    """
    src = CHROME_CONFIG / profile
    if not src.exists():
        raise FileNotFoundError(f"Chrome profile not found: {src}")

    DEBUG_PROFILE.mkdir(parents=True, exist_ok=True)
    dest = DEBUG_PROFILE / profile
    if not dest.exists():
        shutil.copytree(src, dest)
    # Keep Local State fresh so account names/avatars resolve.
    state = CHROME_CONFIG / "Local State"
    if state.exists():
        shutil.copy2(state, DEBUG_PROFILE / "Local State")
    return DEBUG_PROFILE


def launch_chrome(wait: float = 30.0, headless: bool = False, profile: str = "Default") -> bool:
    """Launch Chrome with remote debugging on the given profile. Returns True if port is up."""
    profile_dir = prepare_profile(profile)
    display = _detect_display()
    print(f"[debug] headless={headless}")
    print(f"[debug] DISPLAY={display}")
    print(f"[debug] profile_dir={profile_dir}")
    print(f"[debug] profile={profile!r} exists={(profile_dir / profile).exists()}")

    flags = [
        CHROME_BIN,
        f"--remote-debugging-port={DEBUG_PORT}",
        "--remote-debugging-address=127.0.0.1",
        f"--user-data-dir={profile_dir}",
        f"--profile-directory={profile}",
        "--disable-blink-features=AutomationControlled",
        "--no-first-run",
        "--disable-session-crashed-bubble",
        "--disable-infobars",
        "--hide-crash-restore-bubble",
        "--no-sandbox",
        "--proxy-server=http://127.0.0.1:17890",
        "--disable-dev-shm-usage",
    ]
    if headless:
        flags += ["--headless=new", "--disable-gpu"]
    else:
        flags += ["--restore-last-session"]

    env = {**os.environ}
    if not headless:
        env["DISPLAY"] = display
        xauth = _detect_xauthority()
        if xauth:
            env["XAUTHORITY"] = xauth
            print(f"[debug] XAUTHORITY={xauth}")
        else:
            print("[debug] XAUTHORITY: not found")

    print(f"[debug] launching: {' '.join(flags[:4])} ...")
    proc = subprocess.Popen(
        flags,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    print(f"[debug] chrome PID={proc.pid}")

    deadline = time.time() + wait
    while time.time() < deadline:
        if is_chrome_running():
            # stop capturing output before dismiss
            proc.stdout.close()
            proc.stderr.close()
            _dismiss_dialogs()
            return True
        time.sleep(0.5)

    # timed out — collect whatever Chrome printed
    try:
        proc.stdout.close()
        stderr_out = proc.stderr.read(4096).decode(errors="replace")
        if stderr_out:
            print(f"[debug] chrome stderr:\n{stderr_out}")
        proc.stderr.close()
    except Exception:
        pass
    print(f"[debug] chrome still alive: {proc.poll() is None}")
    return False


def _dismiss_dialogs():
    """Attach over CDP and auto-dismiss Chrome's built-in restore/crash bubbles."""
    import asyncio

    async def _do():
        try:
            from playwright.async_api import async_playwright
            p = await async_playwright().start()
            browser = await p.chromium.connect_over_cdp(CDP_URL)
            context = browser.contexts[0]
            await asyncio.sleep(1.5)  # let the bubbles render
            for page in context.pages:
                # dismiss native JS dialogs
                page.on("dialog", lambda d: asyncio.ensure_future(d.dismiss()))
                # click common "restore / confirm / dismiss" buttons (English + Chinese UIs)
                for text in ["Restore", "OK", "Got it", "确认", "知道了", "关闭", "不恢复"]:
                    btn = page.get_by_role("button", name=text).first
                    if await btn.count() > 0:
                        try:
                            await btn.click()
                        except Exception:
                            pass
            await p.stop()
        except Exception:
            pass  # CDP may not be fully ready during startup — ignore silently

    asyncio.run(_do())


def get_cdp_url() -> str:
    return CDP_URL
