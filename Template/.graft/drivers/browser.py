"""Manage only the isolated Edge process started by this GRAFT invocation."""

import json
import os
import shutil
import socket
import subprocess
import sys
import time
from contextlib import ExitStack, contextmanager
from pathlib import Path
from threading import RLock

from core.config import load_settings
from core.project_files import write_text_atomic
from drivers.cdp import (CDPConnection, CDPConnectionError, browser_connection, close_page_if_unchanged,
                         close_provider_tabs, debugger_path, page_targets, read_cdp_json)
from drivers.provider_tabs import ordered_provider_tabs
from drivers.targets import PROVIDER_PAGES, matches_provider
from drivers.windows import layout_edge_windows, loopback_listener_pids, place_edge_windows, process_identity


class BrowserError(RuntimeError):
    """Edge could not be started or its managed window could not be shown."""


_STARTUP_TIMEOUT = 10
_RESTORE_GRACE = 1.5
_LAYOUTS = ("hidden", "tiled", "swapped", "maximized")


def find_edge():
    if executable := shutil.which("msedge"):
        return Path(executable)
    roots = (
        Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")),
        Path(os.environ.get("ProgramFiles", r"C:\Program Files")),
    )
    for root in roots:
        executable = root / "Microsoft" / "Edge" / "Application" / "msedge.exe"
        if executable.is_file():
            return executable
    raise BrowserError("Microsoft Edge (msedge.exe) was not found")


def profile_directory(project_dir, value):
    local_data = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
    if value.strip():
        profile = Path(os.path.expandvars(value.strip())).expanduser()
        profile = (project_dir / profile).resolve()
    else:
        profile = (local_data / "Graft" / "edge-profile").resolve()
    for edition in ("Edge", "Edge Beta", "Edge Dev", "Edge SxS"):
        personal = (local_data / "Microsoft" / edition / "User Data").resolve()
        if profile.is_relative_to(personal):
            raise BrowserError("browser_profile_dir must be separate from the personal Edge profile")
    return profile


def edge_arguments(executable, port, profile, background):
    position = "-2400,100" if background else "100,100"
    return [str(executable), f"--remote-debugging-port={port}", "--remote-debugging-address=127.0.0.1",
            f"--user-data-dir={profile}", f"--window-position={position}", "--window-size=1280,800",
            "--disable-features=CalculateNativeWinOcclusion,IntensiveWakeUpThrottling", "--disable-background-timer-throttling",
            "--disable-backgrounding-occluded-windows", "--disable-renderer-backgrounding",
            "--no-first-run", "--no-default-browser-check", "--disable-sync", "about:blank"]


def prepare_profile_preferences(profile):
    profile = Path(profile).resolve()
    path = profile / "Default" / "Preferences"
    if path.resolve() != path:
        raise BrowserError("The Edge Preferences path must stay inside the isolated profile")
    try:
        preferences = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        preferences = {}
    if not isinstance(preferences, dict):
        raise BrowserError("The isolated Edge Preferences must contain a JSON object")
    profile_settings = preferences.setdefault("profile", {})
    if not isinstance(profile_settings, dict):
        raise BrowserError("The profile section of Edge Preferences must contain a JSON object")
    if preferences.get("credentials_enable_service") is not False or profile_settings.get("password_manager_enabled") is not False:
        preferences["credentials_enable_service"] = False
        profile_settings["password_manager_enabled"] = False
        write_text_atomic(path, json.dumps(preferences, ensure_ascii=False, indent=2) + "\n")


def _port_open(port):
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=0.2):
            return True
    except OSError:
        return False


def _wait(process, timeout):
    try:
        process.wait(timeout=timeout)
        return True
    except subprocess.TimeoutExpired:
        return False


def _stop_owned_process(process):
    if process.poll() is not None:
        return
    system_root = Path(os.environ.get("SystemRoot", r"C:\Windows"))
    taskkill = system_root / "System32" / "taskkill.exe"
    try:
        subprocess.run([str(taskkill), "/PID", str(process.pid), "/T", "/F"], check=False, timeout=3,
                       stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                       creationflags=subprocess.CREATE_NO_WINDOW)
    except (OSError, subprocess.TimeoutExpired):
        pass
    if process.poll() is None:
        process.terminate()
    if not _wait(process, 2):
        raise BrowserError(f"Edge PID {process.pid} did not exit")


class BrowserManager:
    def __init__(self, project_dir):
        self._project_dir = Path(project_dir)
        self._process = None
        self._port = None
        self._connection = None
        self._window_record = None
        self._layout = -1
        self.side_targets = set()
        self._lifecycle = RLock()
        self.notify_warning = lambda message: print(message, file=sys.stderr)

    @property
    def owns_browser(self):
        return self._process is not None and self._process.poll() is None

    def _record_path(self, settings):
        profile = profile_directory(self._project_dir, settings["browser_profile_dir"])
        return profile / f"graft-edge-{settings['cdp_port']}.json"

    def ensure_browser_running(self, *, for_login=False):
        with self._lifecycle:
            self._ensure_browser_running(for_login=for_login)

    def _ensure_browser_running(self, *, for_login):
        settings = load_settings()
        port = settings["cdp_port"]
        if type(port) is not int or not 1 <= port <= 65535:
            raise BrowserError("cdp_port must be an integer from 1 to 65535")
        if _port_open(port):
            return
        if not settings["auto_launch_browser"] and not for_login:
            raise BrowserError(f"CDP port {port} is closed and auto_launch_browser is off")

        self.close_managed_browser()
        try:
            profile = profile_directory(self._project_dir, settings["browser_profile_dir"])
            executable = find_edge()
            prepare_profile_preferences(profile)
            background = settings["background_browser"] and not for_login
            self._process = subprocess.Popen(edge_arguments(executable, port, profile, background),
                                             stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                             stderr=subprocess.DEVNULL, creationflags=subprocess.CREATE_NO_WINDOW)
            self._port = port
            self._await_edge(background)
            self._prepare_provider_tabs()
            with process_identity(self._process.pid) as created:
                record = {"pid": self._process.pid, "created": created}
                path = self._record_path(settings)
                write_text_atomic(path, json.dumps(record) + "\n")
                self._window_record = (path, record)
        except (OSError, ValueError, CDPConnectionError) as error:
            self.close_managed_browser()
            raise BrowserError(f"Could not launch Edge on CDP port {port}: {error}") from error
        except BaseException:
            self.close_managed_browser()
            raise

    def _connect_owned_edge(self, deadline):
        pid, port = self._process.pid, self._port
        owners = loopback_listener_pids(port)
        if not owners:
            return
        if owners != {pid}:
            raise BrowserError(f"CDP port {port} was taken by another process during launch")
        try:
            budget = max(0.01, min(0.4, deadline - time.monotonic()))
            version = read_cdp_json(port, "/json/version", timeout=budget)
            path = debugger_path(version["webSocketDebuggerUrl"], port, "browser")
            budget = max(0.01, min(0.4, deadline - time.monotonic()))
            connection = CDPConnection(port, path, timeout=budget)
        except (CDPConnectionError, ValueError, KeyError, TypeError, AttributeError):
            return
        try:
            if self._process.poll() is not None or loopback_listener_pids(port) != {pid}:
                raise BrowserError(f"Could not verify Edge ownership of CDP port {port}")
        except BaseException:
            connection.close()
            raise
        self._connection = connection

    def _await_edge(self, background):
        deadline = time.monotonic() + _STARTUP_TIMEOUT
        hidden = not background
        while time.monotonic() < deadline:
            if self._process.poll() is not None:
                raise BrowserError("Edge exited before CDP was ready. The isolated profile may already be in use.")
            if not hidden:
                hidden = place_edge_windows(self._process.pid, visible=False)
            if self._connection is None:
                self._connect_owned_edge(deadline)
            if self._connection is not None and hidden:
                return
            time.sleep(max(0, min(0.1, deadline - time.monotonic())))
        if self._connection is None:
            raise BrowserError(f"Edge did not expose CDP on port {self._port} within 10 seconds")

    def _prepare_provider_tabs(self):
        deadline = time.monotonic() + _RESTORE_GRACE
        while True:
            tabs = page_targets(self._port)
            missing = [provider for provider in PROVIDER_PAGES
                       if not any(tab.get("id") not in self.side_targets and matches_provider(tab.get("url"), provider)
                                  for tab in tabs)]
            remaining = deadline - time.monotonic()
            if not missing or remaining <= 0:
                break
            time.sleep(min(0.2, remaining))

        created = set()
        for provider in missing:
            url, _ = PROVIDER_PAGES[provider]
            target = self._connection.call("Target.createTarget", url=url)
            target_id = target.get("targetId") if isinstance(target, dict) else None
            if not isinstance(target_id, str) or not target_id:
                raise CDPConnectionError(f"CDP did not return a target ID for {provider}")
            created.add(target_id)

        tabs = page_targets(self._port) if created else tabs
        for provider in PROVIDER_PAGES:
            provider_tabs = ordered_provider_tabs(self._port, tabs, provider, excluded=self.side_targets)
            if provider_tabs:
                keeper, _ = provider_tabs[0]
                close_provider_tabs(self._port, self._connection, provider, keep=keeper["id"], excluded=self.side_targets)
        for tab in tabs:
            target_id = tab.get("id")
            if tab.get("url") == "about:blank" and isinstance(target_id, str) and target_id and target_id not in created:
                close_page_if_unchanged(self._port, self._connection, tab)

    @contextmanager
    def _managed_pid(self):
        path = self._window_record[0] if self.owns_browser and self._window_record else self._record_path(load_settings())
        try:
            record = json.loads(path.read_text(encoding="utf-8"))
            pid, created = record["pid"], record["created"]
            if type(pid) is not int or pid < 1 or type(created) is not int:
                pid = None
        except (OSError, KeyError, TypeError, ValueError):
            pid = None
        if pid is None:
            yield None
            return
        with ExitStack() as stack:
            try:
                actual_created = stack.enter_context(process_identity(pid))
            except OSError:
                actual_created = None
            yield pid if actual_created == created else None

    def _position_managed_window(self, *, visible):
        deadline = time.monotonic() + 5
        try:
            with self._managed_pid() as pid:
                if pid is None:
                    return False
                while time.monotonic() < deadline:
                    if place_edge_windows(pid, visible=visible):
                        return True
                    time.sleep(0.1)
        except OSError:
            return False
        raise BrowserError("Could not find the managed Edge window")

    def show_browser(self):
        if not self._position_managed_window(visible=True):
            self.ensure_browser_running(for_login=True)
            if not self._position_managed_window(visible=True):
                raise BrowserError("The CDP port is in use without a managed GRAFT window")

    show_browser_for_login = show_browser

    def hide_browser(self):
        if not self._position_managed_window(visible=False):
            raise BrowserError("No managed GRAFT Edge window is running")
        self._layout = 0

    def _arrange(self, layout):
        with self._managed_pid() as pid:
            if pid is None or not layout_edge_windows(pid, layout):
                raise BrowserError("No managed GRAFT Edge window is running")

    def tile(self):
        self._arrange("tiled")
        self._layout = 1
        return _LAYOUTS[self._layout]

    def rotate(self):
        next_layout = (self._layout + 1) % len(_LAYOUTS)
        layout = _LAYOUTS[next_layout]
        if layout == "hidden":
            self.hide_browser()
        else:
            self._arrange(layout)
        self._layout = next_layout
        return layout

    @contextmanager
    def side_tab(self, port, url):
        with browser_connection(port) as connection:
            result = connection.call("Target.createTarget", url=url, background=True)
        target = result.get("targetId")
        if not isinstance(target, str) or not target:
            raise BrowserError("Could not open the GRAFT-BTW tab")
        self.side_targets.add(target)
        try:
            yield target
        finally:
            try:
                with browser_connection(port) as connection:
                    connection.call("Target.closeTarget", targetId=target)
            except CDPConnectionError as error:
                self.notify_warning(f"Warning: Could not close GRAFT-BTW: {error}")
            finally:
                self.side_targets.discard(target)

    def close_managed_browser(self):
        with self._lifecycle:
            self._close_managed_browser()

    def _close_managed_browser(self):
        process, connection = self._process, self._connection
        self._process = self._connection = self._port = None
        if self._window_record is not None:
            path, record = self._window_record
            self._window_record = None
            try:
                if json.loads(path.read_text(encoding="utf-8")) == record:
                    path.unlink(missing_ok=True)
            except (OSError, ValueError):
                pass
        if process is None:
            return

        try:
            if connection is not None and process.poll() is None:
                try:
                    connection.call("Browser.close", response_timeout=1)
                except CDPConnectionError:
                    pass  # Edge may close the socket before acknowledging the command.
                if _wait(process, 3):
                    return
        finally:
            try:
                if connection is not None:
                    connection.close()
            finally:
                try:
                    _stop_owned_process(process)
                except (OSError, BrowserError) as error:
                    self.notify_warning(f"Warning: Could not close managed Edge: {error}")
