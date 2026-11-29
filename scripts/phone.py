#!/usr/bin/env python3
"""Read or operate an authorized USB-connected phone."""
import argparse
from contextlib import contextmanager
import http.client
import json
import os
from pathlib import Path
import re
import select
import shutil
import subprocess
import sys
import tempfile
import time
import uuid
import xml.etree.ElementTree as ET

HERE = Path(__file__).resolve().parent
NETWORK_ERRORS = (OSError, http.client.HTTPException, ValueError)


class PhoneError(Exception):
    pass


def command(*args, timeout=18):
    result = subprocess.run(args, capture_output=True, text=True, timeout=timeout)
    if result.returncode:
        raise PhoneError(result.stderr.strip() or f"{args[0]} exited with status {result.returncode}")
    return result.stdout


def find_usb_module(config):
    if config.get("usbmux_module"):
        return Path(config["usbmux_module"]).expanduser().resolve()
    appium = Path(os.environ.get("APPIUM_HOME", Path.home() / ".appium"))
    driver = appium / "node_modules" / "appium-xcuitest-driver"
    for path in (driver / "node_modules" / "appium-ios-device", appium / "node_modules" / "appium-ios-device"):
        if (path / "package.json").is_file():
            return path.resolve()
    raise PhoneError("appium-ios-device was not found. Set ios.usbmux_module in local config.")


class Android:
    def __init__(self, serial, app):
        if serial and (":" in serial or serial.startswith("adb-")):
            raise PhoneError("Use a wired Android USB serial for this helper.")
        self.target = ("-s", serial) if serial else ("-d",)
        self.app = app

    def run(self, *args):
        return command("adb", *self.target, *args)

    def check_app(self):
        state = self.run("shell", "dumpsys", "activity", "activities")
        matches = re.findall(
            r"(?:topResumedActivity|mResumedActivity)[^\n]*\bu\d+\s+([\w.]+)/", state
        )
        if not matches or set(matches) != {self.app}:
            raise PhoneError("Foreground Android app could not be confirmed. Open the target app on the phone.")

    def source(self):
        self.check_app()
        try:
            xml = self.run("exec-out", "uiautomator", "dump", "/dev/tty")
            return parse_tree(xml, "hierarchy")
        except (PhoneError, ET.ParseError):
            # Some builds only return the dump when passed an actual file.
            path = f"/data/local/tmp/phone-ui-{uuid.uuid4().hex}.xml"
            try:
                self.run("shell", "uiautomator", "dump", path)
                return parse_tree(self.run("exec-out", "cat", path), "hierarchy")
            finally:
                try:
                    self.run("shell", "rm", "-f", path)
                except (PhoneError, OSError, subprocess.TimeoutExpired):
                    pass

    def tap(self, point):
        self.check_app()
        self.run("shell", "input", "tap", *(str(value) for value in point))

    def scroll(self, root):
        self.check_app()
        window = root.find("./node")
        bounds = box(window, "android") if window is not None else None
        if not bounds:
            raise PhoneError("Android viewport bounds are unavailable.")
        x, y, width, height = bounds
        mid = x + width // 2
        self.run("shell", "input", "swipe", str(mid), str(y + height * 4 // 5),
                 str(mid), str(y + height // 4), "480")


class IOS:
    def __init__(self, port, app):
        self.port = port
        self.app = app
        self.session = None

    def request(self, path, method="GET", data=None, timeout=15):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=timeout)
        try:
            body = json.dumps(data).encode() if data is not None else None
            conn.request(method, path, body=body,
                         headers={"Content-Type": "application/json", "Connection": "close"})
            response = conn.getresponse()
            result = json.loads(response.read())
            if response.status != 200:
                error = result.get("value", {}).get("error", response.status)
                raise PhoneError(f"WebDriverAgent returned {error} for {method} {path.rsplit('/', 1)[-1]}.")
            return result
        finally:
            conn.close()

    def call(self, path, data=None):
        method = "GET" if data is None else "POST"
        payload = self.request(f"/session/{self.session}{path}", method, data)
        return payload["value"]

    def check_app(self):
        info = self.call("/wda/activeAppInfo")
        if info.get("bundleId") != self.app:
            raise PhoneError("Foreground iPhone app could not be confirmed. Open the target app on the phone.")

    def source(self):
        self.check_app()
        return ET.fromstring(self.call("/source"))

    def tap(self, point):
        self.check_app()
        self.call("/wda/tap/0", {"x": point[0], "y": point[1]})

    def scroll(self, _root):
        self.check_app()
        self.call("/wda/swipe", {"direction": "up"})


def stop(proc):
    if proc and proc.poll() is None:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()


@contextmanager
def ios_session(config, args):
    device = config.get("device")
    test = Path(config.get("xctestrun") or ".").expanduser().resolve()
    if not device or not test.is_file():
        raise PhoneError("Set ios.device and ios.xctestrun in local config.")
    module = find_usb_module(config)
    bridge = runner = phone = None
    with tempfile.TemporaryFile(mode="w+b") as log:
        try:
            if args.launch:
                command("xcrun", "devicectl", "device", "process", "launch", "--device", device,
                        "--timeout", "10", args.app)
            runner = subprocess.Popen(
                ["xcodebuild", "test-without-building", "-xctestrun", str(test),
                 "-destination", f"platform=iOS,id={device}", "-destination-timeout", "12"],
                stdout=log, stderr=log, env={**os.environ, "USE_PORT": "8100"},
            )
            bridge = subprocess.Popen(
                ["node", str(HERE / "wda_bridge.cjs"), str(module), device],
                stdout=subprocess.PIPE, stderr=log, text=True,
            )
            if not select.select([bridge.stdout], [], [], 5)[0] or not (port := bridge.stdout.readline().strip()).isdigit():
                raise PhoneError("USB bridge startup failed. Verify Node and ios.usbmux_module.")
            phone = IOS(int(port), args.app)
            print("Waiting for the iPhone test runner. Keep it unlocked.", file=sys.stderr, flush=True)
            deadline = time.monotonic() + args.startup_timeout
            while time.monotonic() < deadline and runner.poll() is None:
                try:
                    if phone.request("/status", timeout=1)["value"].get("ready"):
                        break
                except NETWORK_ERRORS:
                    pass
                time.sleep(0.4)
            else:
                log.seek(0)
                detail = log.read().decode(errors="replace").lower()
                if "device is locked" in detail or "unlock " in detail:
                    raise PhoneError("Xcode is waiting for the iPhone to be unlocked.")
                if "not been explicitly trusted" in detail or "invalid code signature" in detail:
                    raise PhoneError("Check the WebDriverAgent signature and trust on the iPhone.")
                raise PhoneError("WebDriverAgent did not start. Check the signed build, pairing and developer mode.")
            caps = {"forceAppLaunch": False, "shouldTerminateApp": False}
            if args.launch:
                caps["bundleId"] = args.app
            for attempt in range(3):
                try:
                    result = phone.request("/session", "POST", {"capabilities": {"alwaysMatch": caps}})
                    break
                except NETWORK_ERRORS:
                    if attempt == 2:
                        raise
                    time.sleep(0.4)
            phone.session = result.get("sessionId") or result.get("value", {}).get("sessionId")
            if not phone.session:
                raise PhoneError("WebDriverAgent did not return a session ID.")
            yield phone
        finally:
            if phone and phone.session:
                try:
                    phone.request(f"/session/{phone.session}", "DELETE", timeout=4)
                except (PhoneError, *NETWORK_ERRORS):
                    pass
            stop(runner)
            stop(bridge)


def parse_tree(output, tag):
    start, end = output.find(f"<{tag}"), output.rfind(f"</{tag}>")
    if start < 0 or end < 0:
        raise PhoneError("The Android accessibility dump is empty.")
    return ET.fromstring(output[start:end + len(tag) + 3])


def box(node, platform):
    if platform == "ios":
        try:
            return tuple(int(float(node.attrib[key])) for key in ("x", "y", "width", "height"))
        except (KeyError, ValueError):
            return None
    bounds = re.fullmatch(r"\[(-?\d+),(-?\d+)\]\[(-?\d+),(-?\d+)\]", node.get("bounds", ""))
    if not bounds:
        return None
    x1, y1, x2, y2 = map(int, bounds.groups())
    return x1, y1, x2 - x1, y2 - y1


def items(tree, platform, app):
    keys = ("label", "name") if platform == "ios" else ("text", "content-desc")
    for node in tree.iter():
        if platform == "ios" and node.get("visible") != "true":
            continue
        if platform == "android" and (node.tag != "node" or node.get("package") != app):
            continue
        bounds = box(node, platform)
        if not bounds or bounds[2] <= 0 or bounds[3] <= 0:
            continue
        for key in keys:
            value = node.get(key, "").strip()
            if value:
                yield value, bounds


def inspect(phone, args):
    pattern = re.compile(args.filter) if args.filter else None
    seen_pages = set()
    found = {}
    tapped = False
    for index in range(args.pages):
        tree = phone.source()
        controls = list(items(tree, args.platform, args.app))
        if not controls:
            raise PhoneError("No visible labeled controls were reported by the target app.")
        if args.tap_label and index == 0:
            targets = {bounds for name, bounds in controls if name == args.tap_label}
            if len(targets) != 1:
                raise PhoneError(f"Tap requires one exact visible target. Found {len(targets)}.")
            x, y, width, height = targets.pop()
            phone.tap((x + width // 2, y + height // 2))
            tapped = True
            time.sleep(0.45)
            tree = phone.source()
            controls = list(items(tree, args.platform, args.app))
        labels = tuple(dict.fromkeys(name for name, _ in controls))
        if labels in seen_pages:
            break
        seen_pages.add(labels)
        for name in labels:
            if not pattern or pattern.search(name):
                found[name] = None
        if index + 1 < args.pages:
            phone.scroll(tree)
            time.sleep(0.45)
    print(json.dumps({"app": args.app, "pages": len(seen_pages), "tapped": tapped,
                      "labels": list(found)[:args.limit], "matches": len(found)}, ensure_ascii=False))


def setup_parser():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, default=HERE.parent / "config.local.json")
    sub = parser.add_subparsers(dest="action", required=True)
    sub.add_parser("devices", help="List available device tools and their device inventory")
    read = sub.add_parser("read", help="Read the target app, optionally scrolling or tapping a named control")
    read.add_argument("platform", choices=("android", "ios"))
    read.add_argument("--app", required=True, help="Expected package or bundle ID")
    read.add_argument("--launch", action="store_true", help="Launch the specified iPhone app")
    read.add_argument("--filter", help="Return labels matching this regular expression")
    read.add_argument("--limit", type=int, default=24)
    read.add_argument("--pages", type=int, default=1)
    read.add_argument("--tap-label", help="Tap one exact visible label, then read the resulting page")
    read.add_argument("--startup-timeout", type=int, default=75, help="Seconds to wait for the iPhone test runner")
    return parser


def main():
    parser = setup_parser()
    args = parser.parse_args()
    if args.action == "devices":
        for executable, options in (("adb", ("devices", "-l")), ("xcrun", ("devicectl", "list", "devices"))):
            if shutil.which(executable):
                print(command(executable, *options).rstrip())
        return
    if not (1 <= args.pages <= 25 and 1 <= args.limit <= 250 and 5 <= args.startup_timeout <= 180):
        parser.error("Supported ranges are pages 1–25, limit 1–250 and startup timeout 5–180 seconds.")
    if args.launch and args.platform != "ios":
        parser.error("--launch applies to iPhone only.")
    config = json.loads(args.config.read_text()) if args.config.exists() else {}
    cfg = config.get(args.platform, {})
    if args.platform == "android":
        inspect(Android(cfg.get("serial"), args.app), args)
    else:
        with ios_session(cfg, args) as phone:
            inspect(phone, args)


if __name__ == "__main__":
    try:
        main()
    except (PhoneError, OSError, subprocess.TimeoutExpired, http.client.HTTPException,
            ET.ParseError, ValueError, re.error) as exc:
        sys.exit(str(exc))
