from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import time
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Callable

from .models import DeviceInfo


def print(*args, **kwargs):
    msg = " ".join(map(str, args))
    end = kwargs.get("end", "\n")
    try:
        sys.stdout.buffer.write((msg + end).encode("utf-8", errors="ignore"))
        sys.stdout.flush()
    except Exception:
        pass


class AdbError(RuntimeError):
    pass


ROOT_DIR = Path(__file__).resolve().parents[1]
SCRCPY_DIR = ROOT_DIR / "tools" / "scrcpy"


def _tool_path(name: str) -> str:
    path = shutil.which(name)
    if not path:
        raise AdbError(f"Không tìm thấy '{name}' trong PATH.")
    return path


def _common_scrcpy_paths() -> list[Path]:
    candidates: list[Path] = []
    for env_name in ("ProgramFiles", "ProgramFiles(x86)", "LocalAppData"):
        env_value = os.environ.get(env_name)
        if not env_value:
            continue
        base = Path(env_value)
        candidates.extend(
            [
                base / "scrcpy" / "scrcpy.exe",
                base / "scrcpy" / "scrcpy-win64-v2.5" / "scrcpy.exe",
                base / "scrcpy.exe",
            ]
        )
    return candidates


def resolve_scrcpy(explicit_path: str = "") -> str | None:
    if explicit_path:
        path = Path(explicit_path).expanduser()
        if path.is_dir():
            path = path / "scrcpy.exe"
        if path.exists():
            return str(path)

    local_scrcpy = SCRCPY_DIR / "scrcpy.exe"
    if local_scrcpy.exists():
        return str(local_scrcpy)

    if SCRCPY_DIR.exists():
        for candidate in SCRCPY_DIR.rglob("scrcpy.exe"):
            return str(candidate)

    env_path = os.environ.get("SCRCPY_PATH", "").strip()
    if env_path:
        path = Path(env_path).expanduser()
        if path.is_dir():
            path = path / "scrcpy.exe"
        if path.exists():
            return str(path)

    which_path = shutil.which("scrcpy") or shutil.which("scrcpy.exe")
    if which_path:
        return which_path

    for candidate in _common_scrcpy_paths():
        if candidate.exists():
            return str(candidate)
    return None


def _run(command: list[str], timeout: int = 30, check: bool = True) -> str:
    completed = subprocess.run(
        command,
        check=False,
        capture_output=True,
        text=True,
        timeout=timeout,
        creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
    )
    if check and completed.returncode != 0:
        stderr = completed.stderr.strip() or completed.stdout.strip()
        raise AdbError(stderr or "Lệnh ADB thất bại.")
    return completed.stdout.strip()


def _adb(*args: str, timeout: int = 30, check: bool = True) -> str:
    return _run([_tool_path("adb"), *args], timeout=timeout, check=check)


def adb_shell(serial: str, *args: str, timeout: int = 30, check: bool = True) -> str:
    return _adb("-s", serial, "shell", *args, timeout=timeout, check=check)


def list_devices() -> list[DeviceInfo]:
    output = _adb("devices", "-l")
    devices: list[DeviceInfo] = []
    for line in output.splitlines()[1:]:
        line = line.strip()
        if not line:
            continue
        parts = line.split()
        if len(parts) < 2:
            continue

        serial = parts[0]
        state = parts[1]
        model = ""
        android_version = ""
        for token in parts[2:]:
            if token.startswith("model:"):
                model = token.split(":", 1)[1].replace("_", " ")

        if state == "device":
            try:
                model = model or adb_shell(serial, "getprop", "ro.product.model", timeout=10)
                android_version = adb_shell(serial, "getprop", "ro.build.version.release", timeout=10)
            except AdbError:
                pass

        devices.append(
            DeviceInfo(
                serial=serial,
                state=state,
                model=model,
                android_version=android_version,
            )
        )
    return devices


def launch_scrcpy(serial: str, scrcpy_path: str = "", quality: str = "balanced") -> tuple[subprocess.Popen | None, int, int]:
    state = _adb("-s", serial, "get-state", timeout=10).strip()
    if state != "device":
        raise AdbError(f"ADB does not see device '{serial}' as ready (state: {state or 'unknown'}).")

    scrcpy = resolve_scrcpy(scrcpy_path)
    if not scrcpy:
        raise AdbError(
            "Không tìm thấy scrcpy. Hãy chạy bootstrap.bat để tải scrcpy tự động hoặc cài scrcpy rồi thêm vào PATH."
        )
    # Try to query device physical size so we can open scrcpy with correct
    # aspect ratio and a reasonable on-screen size.
    window_args: list[str] = []
    try:
        out = _adb("-s", serial, "shell", "wm", "size", timeout=5)
        m = re.search(r"(\d+)x(\d+)", out)
        if m:
            width, height = int(m.group(1)), int(m.group(2))
            max_dim = 1080
            scale = min(1.0, max_dim / max(width, height)) if max(width, height) > 0 else 1.0
            win_w = max(1, int(width * scale))
            win_h = max(1, int(height * scale))
            window_args = ["--render-fit=letterbox", "--window-width", str(win_w), "--window-height", str(win_h)]
    except Exception:
        # If anything goes wrong, fall back to default launch without sizing flags.
        window_args = ["--render-fit=letterbox"]

    # Ensure scrcpy finds the same adb by prefixing its directory on PATH.
    env = None
    adb_path = shutil.which("adb") or shutil.which("adb.exe")
    if adb_path:
        adb_dir = str(Path(adb_path).parent)
        env = os.environ.copy()
        env["PATH"] = adb_dir + os.pathsep + env.get("PATH", "")
        # Also set ADB env var so scrcpy can pick the exact adb executable.
        env["ADB"] = adb_path

    if quality == "low":
        perf_args = [
            "--no-audio",
            "--max-fps",
            "15",
            "--video-bit-rate",
            "2M",
            "--max-size",
            "480",
            "--no-mipmaps",
        ]
    else:
        perf_args = [
            "--no-audio",
            "--max-fps",
            "20",
            "--video-bit-rate",
            "3M",
            "--max-size",
            "640",
        ]
    args = [scrcpy, "-s", serial, *window_args, *perf_args, "--window-title", serial]
    proc = subprocess.Popen(args, env=env)
    # return process and the requested window size (if any)
    if window_args and "--window-width" in window_args:
        try:
            idx_w = window_args.index("--window-width") + 1
            idx_h = window_args.index("--window-height") + 1
            win_w = int(window_args[idx_w])
            win_h = int(window_args[idx_h])
        except Exception:
            win_w, win_h = 0, 0
    else:
        win_w, win_h = 0, 0
    return proc, win_w, win_h


def set_wifi(serial: str, enabled: bool) -> None:
    adb_shell(serial, "svc", "wifi", "enable" if enabled else "disable", timeout=20)


def connect_wifi(serial: str, ssid: str, password: str) -> bool:
    set_wifi(serial, True)
    time.sleep(2)
    e_ssid = ssid.replace("'", "'\\''")
    e_pass = password.replace("'", "'\\''")
    adb_shell(serial, "cmd", "wifi", "connect-network", f"'{e_ssid}'", "wpa2", f"'{e_pass}'", timeout=30)
    time.sleep(3)
    try:
        ping = adb_shell(serial, "ping", "-c", "1", "-W", "3", "8.8.8.8", timeout=10)
        return "1 received" in ping or "1 packets received" in ping
    except Exception:
        return False

def open_facebook(serial: str) -> None:
    adb_shell(serial, "input", "keyevent", "224", check=False, timeout=5) # Đánh thức màn hình
    adb_shell(serial, "am", "start", "-n", "com.facebook.katana/.LoginActivity", check=False, timeout=10)
    adb_shell(serial, "monkey", "-p", "com.facebook.katana", "-c", "android.intent.category.LAUNCHER", "1", check=False, timeout=10)

def open_link(serial: str, url: str) -> None:
    escaped = url.replace("'", "'\\''")
    adb_shell(serial, "am", "start", "-a", "android.intent.action.VIEW", "-d", f"'{escaped}'", check=False, timeout=10)

def input_text(serial: str, text: str) -> None:
    escaped = text.replace(" ", "%s").replace("'", "'\\''")
    adb_shell(serial, "input", "text", f"'{escaped}'", check=False, timeout=10)

def swipe(serial: str, direction: str) -> None:
    if direction == "up":
        adb_shell(serial, "input", "swipe", "500", "1500", "500", "500", "300", check=False, timeout=10)
    elif direction == "down":
        adb_shell(serial, "input", "swipe", "500", "500", "500", "1500", "300", check=False, timeout=10)

def tap(serial: str, x: int, y: int) -> None:
    adb_shell(serial, "input", "tap", str(x), str(y), check=False, timeout=10)

def keyevent(serial: str, keycode: int) -> None:
    adb_shell(serial, "input", "keyevent", str(keycode), check=False, timeout=10)


def set_clipboard_text(serial: str, text: str) -> None:
    """Best-effort clipboard setter.

    Tries the modern `cmd clipboard set` form first, then falls back to a few
    common variants. If none work, the caller can still fall back to `input text`.
    """
    candidates = [
        ("cmd", "clipboard", "set", text),
        ("cmd", "clipboard", "set", f"'{text}'"),
        ("cmd", "clipboard", "set", "text", text),
    ]
    last_error: Exception | None = None
    for args in candidates:
        try:
            adb_shell(serial, *args, check=False, timeout=10)
            return
        except Exception as exc:
            last_error = exc
    if last_error:
        raise AdbError(f"Không đặt được clipboard: {last_error}")


def paste_text(serial: str, text: str) -> None:
    """Paste text into the focused control using clipboard + paste key."""
    try:
        set_clipboard_text(serial, text)
        time.sleep(0.2)
        keyevent(serial, 279)  # KEYCODE_PASTE
    except Exception:
        input_text(serial, text)


def replace_focused_text(serial: str, text: str, clear_presses: int = 120) -> None:
    """Clear the currently focused EditText and type new text directly.

    This avoids clipboard state and replaces any pre-filled value in the field.
    """
    try:
        keyevent(serial, 123)  # move cursor to end
    except Exception:
        pass
    for _ in range(max(1, clear_presses)):
        try:
            keyevent(serial, 67)  # backspace
        except Exception:
            break
    time.sleep(0.2)
    input_text(serial, text)


def parse_proxy_spec(proxy: str) -> tuple[str, str, str, str]:
    parts = [part.strip() for part in proxy.strip().split(":", 3)]
    while len(parts) < 4:
        parts.append("")
    host, port, username, password = parts[:4]
    if not host or not port:
        raise AdbError("Proxy phải có dạng host:port hoặc host:port:user:pass.")
    if username.lower() in {"random", "trống", "trong", "none", "null"}:
        username = ""
    if password.lower() in {"random", "trống", "trong", "none", "null"}:
        password = ""
    return host, port, username, password


def _ui_dump(serial: str) -> str:
    adb_shell(serial, "uiautomator", "dump", "/sdcard/window_dump.xml", check=False, timeout=15)
    time.sleep(0.8)
    return adb_shell(serial, "cat", "/sdcard/window_dump.xml", check=False, timeout=10)


def _center_from_bounds(bounds: str) -> tuple[int, int] | None:
    match = re.search(r"\[(\d+),(\d+)\]\[(\d+),(\d+)\]", bounds or "")
    if not match:
        return None
    left, top, right, bottom = map(int, match.groups())
    return (left + right) // 2, (top + bottom) // 2


def tap_node(serial: str, node: ET.Element) -> bool:
    bounds = node.attrib.get("bounds", "")
    center = _center_from_bounds(bounds)
    if not center:
        return False
    tap(serial, center[0], center[1])
    return True


def _find_launchable_package(serial: str, keywords: tuple[str, ...]) -> str:
    output = adb_shell(serial, "pm", "list", "packages", check=False, timeout=15)
    packages = [line.split(":", 1)[1].strip() for line in output.splitlines() if line.startswith("package:")]
    lowered_keywords = tuple(keyword.lower() for keyword in keywords)
    for package in packages:
        lower = package.lower()
        if any(keyword in lower for keyword in lowered_keywords):
            return package
    raise AdbError("Không tìm thấy package proxy phù hợp trên máy.")


def _resolve_launcher_component(serial: str, package: str) -> str:
    output = adb_shell(
        serial,
        "cmd",
        "package",
        "resolve-activity",
        "--brief",
        "-a",
        "android.intent.action.MAIN",
        "-c",
        "android.intent.category.LAUNCHER",
        package,
        check=False,
        timeout=15,
    )
    lines = [line.strip() for line in output.splitlines() if line.strip()]
    for line in reversed(lines):
        if "/" in line and not line.startswith("{") and not line.startswith("priority="):
            return line
    return f"{package}/.Splash_Activity"


def _launch_proxy_app(serial: str, package: str = "") -> str:
    if not package:
        package = _find_launchable_package(serial, ("college", "proxy"))
    adb_shell(serial, "am", "force-stop", package, check=False, timeout=10)
    time.sleep(0.5)
    try:
        adb_shell(serial, "input", "keyevent", "3", check=False, timeout=5)
    except Exception:
        pass
    component = _resolve_launcher_component(serial, package)
    try:
        adb_shell(serial, "am", "start", "-W", "-n", component, check=False, timeout=20)
    except Exception:
        adb_shell(serial, "monkey", "-p", package, "-c", "android.intent.category.LAUNCHER", "1", check=False, timeout=15)
    return package


def _fill_proxy_form(serial: str, host: str, port: str, username: str = "", password: str = "") -> None:
    xml_text = _ui_dump(serial)
    root = ET.fromstring(xml_text)
    edit_boxes: list[tuple[int, int]] = []
    field_centers: dict[str, tuple[int, int]] = {}
    start_button: tuple[int, int] | None = None

    for node in root.iter("node"):
        text = (node.attrib.get("text") or "").strip().lower()
        class_name = (node.attrib.get("class") or "").strip().lower()
        resource_id = (node.attrib.get("resource-id") or "").strip().lower()
        bounds = node.attrib.get("bounds") or ""
        center = _center_from_bounds(bounds)
        if not center:
            continue
        if resource_id.endswith("id/edittext_address"):
            field_centers["host"] = center
            continue
        if resource_id.endswith("id/edittext_port"):
            field_centers["port"] = center
            continue
        if resource_id.endswith("id/edittext_username"):
            field_centers["username"] = center
            continue
        if resource_id.endswith("id/edittext_password"):
            field_centers["password"] = center
            continue
        if resource_id.endswith("id/proxy_start_button"):
            start_button = center
            continue
        if "edittext" in class_name:
            edit_boxes.append(center)
            continue
        if not start_button and text and ("start proxy service" in text or text == "start" or "start service" in text):
            start_button = center

    values = {
        "host": host,
        "port": port,
        "username": username,
        "password": password,
    }

    ordered_keys = ["host", "port", "username", "password"]
    for index, key in enumerate(ordered_keys):
        value = values[key]
        if not value:
            continue
        target = field_centers.get(key)
        if target is None and index < len(edit_boxes):
            target = edit_boxes[index]
        if target is None:
            continue
        x, y = target
        tap(serial, x, y)
        time.sleep(0.4)
        replace_focused_text(serial, value)
        time.sleep(0.4)

    if start_button:
        tap(serial, start_button[0], start_button[1])
    else:
        adb_shell(serial, "input", "keyevent", "66", check=False, timeout=5)


def _proxy_connection_ok(serial: str) -> bool:
    try:
        ping = adb_shell(serial, "ping", "-c", "1", "8.8.8.8", check=False, timeout=10)
        if "1 packets transmitted" in ping and ("1 received" in ping or "1 packets received" in ping):
            return True
        if "1 packets transmitted" in ping and "0 received" not in ping:
            return True
    except Exception:
        pass
    try:
        dump = _ui_dump(serial).lower()
        return any(token in dump for token in ("connected", "running", "started", "service"))
    except Exception:
        return False


def _find_and_tap_button(serial: str, keywords: list[str]) -> bool:
    """Search UI dump for a node whose text or resource-id matches keywords and tap the best candidate.

    Matching preference: exact matches > partial matches, and clickable nodes are preferred.
    """
    try:
        xml_text = _ui_dump(serial)
        root = ET.fromstring(xml_text)
    except Exception:
        return False

    lowered_keywords = [k.lower() for k in keywords]
    candidates: list[tuple[int, bool, tuple[int, int], str, str]] = []
    for node in root.iter("node"):
        text = (node.attrib.get("text") or "").strip()
        ltext = text.lower()
        resource_id = (node.attrib.get("resource-id") or "").strip()
        lrid = resource_id.lower()
        content_desc = (node.attrib.get("content-desc") or "").strip()
        lcdesc = content_desc.lower()
        bounds = node.attrib.get("bounds") or ""
        center = _center_from_bounds(bounds)
        if not center:
            continue
        clickable = (node.attrib.get("clickable") or "false").lower() == "true"
        score = 0
        for k in lowered_keywords:
            if k == ltext or k == lrid or lrid.endswith(k) or k == lcdesc:
                score += 20
            elif k in ltext or k in lrid or k in lcdesc:
                score += 8
        if score > 0:
            # clickable nodes slightly preferred
            candidates.append((score + (5 if clickable else 0), clickable, center, text, resource_id))

    if not candidates:
        # As a broader fallback, look for Button-like nodes (class contains 'button')
        btns: list[tuple[tuple[int,int], bool]] = []
        for node in root.iter("node"):
            cls = (node.attrib.get("class") or "").lower()
            bounds = node.attrib.get("bounds") or ""
            center = _center_from_bounds(bounds)
            if not center:
                continue
            clickable = (node.attrib.get("clickable") or "false").lower() == "true"
            if "button" in cls or cls.endswith("button"):
                btns.append((center, clickable))
        if btns:
            # prefer clickable button
            btns.sort(key=lambda b: 1 if b[1] else 0, reverse=True)
            tap(serial, btns[0][0][0], btns[0][0][1])
            time.sleep(0.6)
            return True
        return False


def _open_facebook_and_reset(serial: str) -> None:
    adb_shell(serial, "input", "keyevent", "224", check=False, timeout=5)
    adb_shell(serial, "am", "force-stop", "com.facebook.katana", check=False, timeout=10)
    time.sleep(0.8)
    try:
        adb_shell(serial, "input", "keyevent", "3", check=False, timeout=5)
    except Exception:
        pass
    try:
        component = _resolve_launcher_component(serial, "com.facebook.katana")
        adb_shell(serial, "am", "start", "-W", "-n", component, check=False, timeout=20)
    except Exception:
        adb_shell(serial, "monkey", "-p", "com.facebook.katana", "-c", "android.intent.category.LAUNCHER", "1", check=False, timeout=10)


def open_facebook_and_reset(serial: str) -> None:
    _open_facebook_and_reset(serial)


def get_screen_size(serial: str) -> tuple[int, int]:
    output = adb_shell(serial, "wm", "size", check=False, timeout=10)
    match = re.search(r"(\d+)x(\d+)", output)
    if match:
        width, height = int(match.group(1)), int(match.group(2))
        return min(width, height), max(width, height)
    return 1080, 1920


def get_xml_dump(serial: str) -> str:
    return _ui_dump(serial)


def _tap_profile_copy_link(serial: str, xml_settings: str, width: int, height: int) -> bool:
    """Tap the Copy link button using broader matching around the profile-link section."""
    try:
        root = ET.fromstring(xml_settings)
    except Exception:
        root = None

    if root is not None:
        profile_bounds: tuple[int, int, int, int] | None = None
        button_candidates: list[tuple[int, int, tuple[int, int]]] = []
        lower_region_candidates: list[tuple[int, int, tuple[int, int]]] = []

        for node in root.iter("node"):
            text = (node.attrib.get("text") or "").strip().lower()
            desc = (node.attrib.get("content-desc") or "").strip().lower()
            resource_id = (node.attrib.get("resource-id") or "").strip().lower()
            class_name = (node.attrib.get("class") or "").strip().lower()
            clickable = (node.attrib.get("clickable") or "false").lower() == "true"
            bounds = node.attrib.get("bounds") or ""
            center = _center_from_bounds(bounds)
            if not center:
                continue
            _, cy = center

            if any(token in text for token in ("your profile link", "liên kết trang cá nhân", "profile link")) or any(
                token in desc for token in ("your profile link", "liên kết trang cá nhân", "profile link")
            ):
                match = re.match(r"\[(\d+),(\d+)\]\[(\d+),(\d+)\]", bounds)
                if match:
                    profile_bounds = tuple(map(int, match.groups()))  # type: ignore[arg-type]

            if any(token in text for token in ("copy link", "sao chép liên kết", "copy profile link")) or any(
                token in desc for token in ("copy link", "sao chép liên kết", "copy profile link")
            ) or "copy" in resource_id or "share" in resource_id:
                button_candidates.append((center[1], center[0], center))

            # Fallback broader than text: any clickable/button-like control in the lower part of the screen.
            if cy >= int(height * 0.72) and (clickable or "button" in class_name):
                lower_region_candidates.append((center[1], center[0], center))

        if button_candidates:
            button_candidates.sort(key=lambda item: (item[0], item[1]), reverse=True)
            tap(serial, button_candidates[0][2][0], button_candidates[0][2][1])
            time.sleep(0.6)
            return True

        if lower_region_candidates:
            lower_region_candidates.sort(key=lambda item: (item[0], item[1]), reverse=True)
            tap(serial, lower_region_candidates[0][2][0], lower_region_candidates[0][2][1])
            time.sleep(0.6)
            return True

        if profile_bounds:
            bx1, by1, bx2, by2 = profile_bounds
            tap_x = (bx1 + bx2) // 2
            tap_y = by2 + max(12, int((height - by2) * 0.03))
            tap(serial, tap_x, tap_y)
            time.sleep(0.6)
            return True

    # Fallback: tap lower area near the profile-link section, not a fixed hard coordinate.
    tap(serial, int(width * 0.5), int(height * 0.68))
    time.sleep(0.6)
    return False


def _read_clipboard_text(serial: str) -> str:
    parts: list[str] = []
    for command in (
        ("cmd", "clipboard", "get"),
        ("am", "broadcast", "-a", "clipper.get"),
        ("service", "call", "clipboard", "1"),
        ("service", "call", "clipboard", "2"),
        ("service", "call", "clipboard", "3"),
        ("content", "query", "--uri", "content://clipboard/clip"),
    ):
        try:
            parts.append(adb_shell(serial, *command, timeout=10, check=False))
        except Exception:
            parts.append("")
    return " ".join(parts)


def _try_copy_link_sweep(serial: str, width: int, height: int) -> str:
    """Try a small sweep of taps around the bottom center and return clipboard text if a link appears."""
    x_candidates = [int(width * ratio) for ratio in (0.35, 0.45, 0.50, 0.55, 0.65)]
    y_candidates = [int(height * ratio) for ratio in (0.60, 0.64, 0.68, 0.72, 0.76)]

    for y in y_candidates:
        for x in x_candidates:
            tap(serial, x, y)
            time.sleep(0.7)
            clipboard = _read_clipboard_text(serial)
            clip_match = re.search(r'(https?://[^\s\)]+)', clipboard)
            if clip_match:
                return clipboard
            if re.search(r'id=(\d{10,20})', clipboard) or re.search(r'(1000\d{11}|615\d{11,12}|\d{14,20})', clipboard):
                return clipboard
    return ""


def _capture_device_screenshot(serial: str) -> Path | None:
    """Capture a PNG screenshot from the device and return the local path."""
    local_path = Path(tempfile.gettempdir()) / f"fb_profile_{serial}_{int(time.time() * 1000)}.png"
    remote_path = f"/sdcard/{local_path.name}"
    try:
        adb_shell(serial, "screencap", "-p", remote_path, check=False, timeout=20)
        _adb("-s", serial, "pull", remote_path, str(local_path), check=False, timeout=30)
        try:
            adb_shell(serial, "rm", remote_path, check=False, timeout=10)
        except Exception:
            pass
        if local_path.exists() and local_path.stat().st_size > 0:
            return local_path
    except Exception:
        pass
    try:
        local_path.unlink(missing_ok=True)
    except Exception:
        pass
    return None


def _read_profile_ocr_text(serial: str) -> str:
    """Read the current device screen with OCR and return all detected text."""
    screenshot_path = _capture_device_screenshot(serial)
    if not screenshot_path:
        return ""

    try:
        from rapidocr_onnxruntime import RapidOCR

        ocr = RapidOCR()
        result, _ = ocr(str(screenshot_path))
        if not result:
            return ""
        lines: list[str] = []
        for item in result:
            if len(item) >= 2 and item[1]:
                lines.append(str(item[1]))
        return "\n".join(lines)
    except Exception:
        return ""
    finally:
        try:
            screenshot_path.unlink(missing_ok=True)
        except Exception:
            pass


def _extract_fb_name_from_ocr(serial: str) -> str:
    """Try to extract the visible Facebook display name from the profile screenshot."""
    screenshot_path = _capture_device_screenshot(serial)
    if not screenshot_path:
        return ""

    stop_phrases = (
        "profile settings",
        "follow settings",
        "profile status",
        "archive",
        "view as",
        "lock profile",
        "activity log",
        "manage posts",
        "review posts and tags",
        "privacy center",
        "search",
        "turn on professional mode",
        "share profile",
        "your profile link",
        "your personalized link on facebook",
        "add cover photo",
        "thinking about",
        "add to story",
        "edit profile",
        "people you may know",
        "friends",
        "bạn bè",
        "người theo dõi",
        "tùy chọn",
        "chỉnh sửa",
        "profile",
        "story",
        "like",
        "comment",
        "share",
    )

    try:
        from rapidocr_onnxruntime import RapidOCR

        ocr = RapidOCR()
        result, _ = ocr(str(screenshot_path))
        if not result:
            return ""

        candidates: list[tuple[int, int, str]] = []
        for item in result:
            if len(item) < 2:
                continue
            text = str(item[1]).strip()
            if not text:
                continue
            box = item[0]
            try:
                y1 = int(box[0][1])
                y2 = int(box[2][1])
            except Exception:
                continue

            lower = text.lower().strip()
            if y1 < 650 or y1 > 1100:
                continue
            if len(text) < 2 or len(text) > 40:
                continue
            if not any(ch.isalpha() for ch in text):
                continue
            if any(phrase in lower for phrase in stop_phrases):
                continue
            if re.search(r"\d", text):
                continue
            if any(symbol in text for symbol in ("/", "http", "://", "@", "#", "|")):
                continue

            candidates.append((y1, y2, text))

        if not candidates:
            return ""

        candidates.sort(key=lambda item: (item[0], len(item[2])), reverse=True)
        return candidates[0][2].strip()
    except Exception:
        return ""
    finally:
        try:
            screenshot_path.unlink(missing_ok=True)
        except Exception:
            pass


def get_fb_info(serial: str, extra_delay: float = 0.0, return_home: bool = True) -> tuple[str, str]:
    open_facebook_and_reset(serial)
    width, height = get_screen_size(serial)
    fb_uid = "Trống"
    fb_name = "Trống"

    # --- BƯỚC 1: ẤN VÀO DẤU 3 GẠCH (MENU) ---
    print(f"[{serial}] Bước 1: Tìm và ấn icon 3 gạch (Menu)...")
    xml_home = get_xml_dump(serial)
    menu_clicked = False

    if xml_home:
        try:
            root = ET.fromstring(xml_home)
            for node in root.iter('node'):
                desc = node.attrib.get('content-desc', '').lower()
                text = node.attrib.get('text', '').lower()
                if "menu, tab" in desc or desc == "menu" or desc == "trình đơn":
                    menu_clicked = tap_node(serial, node)
                    break
        except Exception:
            pass

    if not menu_clicked:
        tap(serial, int(width * 0.9), int(height * 0.1))
    time.sleep(6 + extra_delay)

    # --- BƯỚC 2: BẤM VÀO TÊN TÀI KHOẢN ---
    print(f"[{serial}] Bước 2: Bấm vào tên để vào trang cá nhân...")
    xml_menu = get_xml_dump(serial)
    name_clicked = False

    if xml_menu:
        try:
            root_menu = ET.fromstring(xml_menu)
            for node in root_menu.iter('node'):
                desc = node.attrib.get('content-desc', '').lower()
                text = node.attrib.get('text', '').lower()
                if "xem trang cá nhân" in desc or "see your profile" in desc or "xem trang cá nhân" in text or "see your profile" in text:
                    name_clicked = tap_node(serial, node)
                    break
        except Exception:
            pass

    if not name_clicked:
        tap(serial, int(width * 0.5), int(height * 0.15))
    time.sleep(6 + extra_delay)

    # --- BƯỚC 3: LẤY TÊN FACEBOOK & BẤM 3 CHẤM ---
    print(f"[{serial}] Bước 3: Đọc Tên Facebook và bấm dấu 3 chấm (...) ...")
    time.sleep(3 + extra_delay)
    xml_profile = get_xml_dump(serial)
    dots_clicked = False

    if xml_profile:
        try:
            root_profile = ET.fromstring(xml_profile)
            texts_info = []
            ref_bounds = None

            for node in root_profile.iter('node'):
                text = node.attrib.get('text', '').strip()
                desc = node.attrib.get('content-desc', '').strip()
                bounds_str = node.attrib.get('bounds', '')
                val = text if text else desc
                val_lower = val.lower()

                m = re.match(r'\[(\d+),(\d+)\]\[(\d+),(\d+)\]', bounds_str)
                if m:
                    x1, y1, x2, y2 = map(int, m.groups())
                    if val:
                        texts_info.append({"text": val, "y1": y1, "y2": y2})

                    if val_lower in ["add to story", "thêm vào tin", "edit profile", "chỉnh sửa trang cá nhân"]:
                        if not ref_bounds:
                            ref_bounds = (x1, y1, x2, y2)
                        elif y1 < ref_bounds[1] + 10:
                            ref_bounds = (x1, y1, x2, y2)

            if ref_bounds:
                candidate_names = []
                for item in texts_info:
                    if item["y2"] <= ref_bounds[1] + 10:
                        candidate_names.append(item)

                candidate_names.sort(key=lambda x: x["y2"], reverse=True)
                for item in candidate_names:
                    t = item["text"]
                    tl = t.lower()
                    if t.isdigit() or len(t) < 2 or "..." in t:
                        continue
                    ignore_kws = ['friends', 'bạn bè', 'chỉnh sửa', 'người theo dõi', 'tùy chọn', 'cover', 'ảnh bìa', 'profile', 'story']
                    if any(kw in tl for kw in ignore_kws):
                        continue
                    fb_name = t
                    break

            if fb_name == "Trống":
                ocr_name = _extract_fb_name_from_ocr(serial)
                if ocr_name:
                    fb_name = ocr_name
                    print(f"[{serial}] OCR đọc được tên Facebook: {fb_name}")

            if ref_bounds:
                _, y1, _, y2 = ref_bounds
                cy = (y1 + y2) // 2
                tap(serial, int(width * 0.91), cy)
                dots_clicked = True
                print(f"[{serial}] Đã click 3 chấm tại ({int(width*0.91)}, {cy})")

        except Exception as e:
            print(f"[{serial}] Lỗi bắt tọa độ: {e}")

    if fb_name == "Trống":
        ocr_name = _extract_fb_name_from_ocr(serial)
        if ocr_name:
            fb_name = ocr_name
            print(f"[{serial}] OCR đọc được tên Facebook: {fb_name}")

    if not dots_clicked:
        tap(serial, int(width * 0.91), int(height * 0.55))
    time.sleep(5 + extra_delay)

    # --- BƯỚC 4: TRÍCH XUẤT UID FACEBOOK TỪ LINK ---
    print(f"[{serial}] Bước 4: Tìm khối giao diện Link Profile và giã nút Copy Link...")
    try:
        adb_shell(serial, "input", "keyevent", "224", check=False, timeout=5)
    except Exception:
        pass

    fb_uid = "Trống"
    time.sleep(3 + extra_delay)

    print(f"[{serial}] Đang dò tìm khối hiển thị Link trên màn hình...")
    xml_settings = ""
    for _ in range(3):
        xml_settings = get_xml_dump(serial)
        if xml_settings:
            break
        time.sleep(2 + extra_delay)

    ocr_text = _read_profile_ocr_text(serial)
    if ocr_text:
        ocr_preview = ocr_text.replace("\n", " | ")
        print(f"[{serial}] OCR preview: {ocr_preview[:350]}")
        m_ocr_url = re.search(r'https?://[^\s\)\"]+', ocr_text)
        if m_ocr_url:
            ocr_url = m_ocr_url.group(0)
            m_ocr_uid = re.search(r'id=(\d{10,20})', ocr_url)
            if m_ocr_uid:
                fb_uid = m_ocr_uid.group(1)
                print(f"[{serial}] OCR đọc thẳng được UID trên màn hình: {fb_uid}")
                if return_home:
                    try:
                        adb_shell(serial, "input", "keyevent", "3", check=False, timeout=5)
                    except Exception:
                        pass
                return fb_uid, fb_name
            m_ocr_number = re.search(r'(1000\d{11}|615\d{11,12}|\d{14,20})', ocr_url)
            if m_ocr_number:
                fb_uid = m_ocr_number.group(1)
                print(f"[{serial}] OCR đọc được số UID trên màn hình: {fb_uid}")
                if return_home:
                    try:
                        adb_shell(serial, "input", "keyevent", "3", check=False, timeout=5)
                    except Exception:
                        pass
                return fb_uid, fb_name

    m_id = re.search(r'id=*(\d{10,20})', xml_settings)
    if m_id:
        fb_uid = m_id.group(1)
        print(f"[{serial}] Bắt được luôn UID trên màn hình: {fb_uid}")
    else:
        copy_btn_pattern = r'(?:text|content-desc)="[^"]*(copy link|sao chép liên kết|copy profile link)[^"]*".*?bounds="\[(\d+),(\d+)\]\[(\d+),(\d+)\]'
        copy_match = re.search(copy_btn_pattern, xml_settings, re.IGNORECASE)
        time.sleep(2)

        # Nếu node không hiện rõ trong XML, thử quét vài tọa độ quanh nút Copy link và kiểm tra clipboard ngay sau mỗi tap.
        if fb_uid == "Trống":
            sweep_clipboard = _try_copy_link_sweep(serial, width, height)
            if sweep_clipboard:
                print(f"[{serial}] [SWEEP] Đã nhận được nội dung clipboard sau khi quét tọa độ nút Copy Link.")
                full_clipboard = sweep_clipboard
                clean_text = full_clipboard.replace(".", "").replace("'", "").replace("\x00", "")

        time.sleep(1)
        tap_x = int(width * 0.5)
        tap_y = int(height * 0.68)

        if copy_match:
            bx1, by1, bx2, by2 = map(int, copy_match.groups()[1:5])
            tap_x = (bx1 + bx2) // 2
            tap_y = (by1 + by2) // 2
            print(f"[{serial}] Phát hiện đích danh nút Copy Link tại tọa độ ({tap_x}, {tap_y}).")
        else:
            link_block_pattern = r'(?:text|content-desc)="[^"]*(profile link|liên kết trang cá nhân|liên kết đến trang cá nhân)[^"]*".*?bounds="\[(\d+),(\d+)\]\[(\d+),(\d+)\]'
            block_match = re.search(link_block_pattern, xml_settings, re.IGNORECASE)

            if block_match:
                bx1, by1, bx2, by2 = map(int, block_match.groups()[1:5])
                print(f"[{serial}] Phát hiện tảng khối Link tại toạ độ y1={by1} đến y2={by2}.")
                tap_x = (bx1 + bx2) // 2
                tap_y = by2 - int((by2 - by1) * 0.15)
                print(f"[{serial}] Nút Copy Link suy luận là nằm ở: ({tap_x}, {tap_y})")
            else:
                print(f"[{serial}] Không thấy tảng Link hay nút Copy, đành băm tự động vào 88% màn hình.")

        if not _tap_profile_copy_link(serial, xml_settings, width, height):
            print(f"[{serial}] Băm toạ độ ({tap_x}, {tap_y})...")
            tap(serial, tap_x, tap_y)
        time.sleep(3)

        try:
            adb_shell(serial, "input", "keyevent", "224", check=False, timeout=5)
        except Exception:
            pass

        print(f"[{serial}] Bắt đầu cạy miệng Clipboard từ bộ nhớ đệm Android...")

        search_match = re.search(r'text="[^"]*?(search|tìm kiếm)[^"]*?".*?bounds="\[(\d+),(\d+)\]\[(\d+),(\d+)\]"', xml_settings, re.IGNORECASE)
        if search_match:
            sx1, sy1, sx2, sy2 = map(int, search_match.groups()[1:5])
            print(f"[{serial}] [BYPASS CLIPBOARD] Chui vào mục Search ({(sx1+sx2)//2}, {(sy1+sy2)//2}) để mượn ô điền chữ...")
            tap(serial, (sx1 + sx2) // 2, (sy1 + sy2) // 2)
            time.sleep(2)

            print(f"[{serial}] Bấm vào thanh gõ chữ trên đỉnh và gọi lệnh PASTE...")
            tap(serial, int(width * 0.5), int(height * 0.1))
            time.sleep(1)
            keyevent(serial, 279)
            time.sleep(1.5)

            xml_pasted = get_xml_dump(serial)
            if xml_pasted:
                m_pasted = re.search(r'(https?://[^\s\("<]+|1000\d{11}|615\d{11,12})', xml_pasted)
                if m_pasted:
                    clip_6 = m_pasted.group(1)
                    print(f"[{serial}] [BYPASS] Quá hay! Đã lấy ép hiển thị được link dán ra màn hình: {clip_6}")
                else:
                    clip_6 = ""

            keyevent(serial, 4)
            time.sleep(1)
        else:
            clip_6 = ""

        clip_1 = ""
        clip_2 = ""
        clip_3 = ""
        clip_4 = ""
        clip_5 = ""
        clip_7 = ""
        clipboard_probe = _read_clipboard_text(serial)
        if clipboard_probe:
            full_clipboard = clipboard_probe
            clean_text = full_clipboard.replace(".", "").replace("'", "").replace("\x00", "")
        else:
            clip_1 = adb_shell(serial, "cmd", "clipboard", "get", timeout=10, check=False)
            clip_2 = adb_shell(serial, "am", "broadcast", "-a", "clipper.get", timeout=10, check=False)
            clip_3 = adb_shell(serial, "service", "call", "clipboard", "1", timeout=10, check=False)
            clip_4 = adb_shell(serial, "service", "call", "clipboard", "2", timeout=10, check=False)
            clip_5 = adb_shell(serial, "service", "call", "clipboard", "3", timeout=10, check=False)
            clip_7 = adb_shell(serial, "content", "query", "--uri", "content://clipboard/clip", timeout=10, check=False)

            full_clipboard = f"{clip_1} {clip_2} {clip_3} {clip_4} {clip_5} {clip_6} {clip_7}"
            clean_text = full_clipboard.replace(".", "").replace("'", "").replace("\x00", "")

        if fb_uid == "Trống":
            preview = (full_clipboard or "").strip()
            if preview:
                print(f"[{serial}] Clipboard preview: {preview[:350]}")

    m_link = None
    if 'clip_6' in locals() and clip_6 and "http" in clip_6:
        m_link = re.search(r'(https?://[^\s\)]+)', clip_6)

    if not m_link:
        m_link = re.search(r'(https?://[^\s\)]+)', full_clipboard)

    if m_link and "facebook.com" in m_link.group(1):
        share_link = m_link.group(1)
        print(f"[{serial}] Link nằm trong Clipboard là dạng mã hoá/Share: {share_link}")
        print(f"[{serial}] Đang ném link lên trình duyệt nội bộ của máy tính để check UID đích...")
        try:
            import importlib

            selenium = importlib.import_module("selenium")
            webdriver = selenium.webdriver
            Service = importlib.import_module("selenium.webdriver.chrome.service").Service
            ChromeDriverManager = importlib.import_module("webdriver_manager.chrome").ChromeDriverManager
            Options = importlib.import_module("selenium.webdriver.chrome.options").Options

            print(f"[{serial}] Bật trình duyệt Chrome tại máy tính đi đến link Share...")
            options = Options()
            options.add_argument('--headless')
            options.add_argument('--disable-gpu')
            options.add_argument('--no-sandbox')
            options.add_argument('--log-level=3')
            options.add_argument('--silent')

            service = Service(ChromeDriverManager().install())
            driver = webdriver.Chrome(service=service, options=options)
            driver.set_page_load_timeout(30)
            driver.get(share_link)
            time.sleep(3)

            final_url = driver.current_url
            html_content = driver.page_source
            driver.quit()

            print(f"[{serial}] [URL ĐÍCH TRÊN CHROME]: {final_url}")

            m_final = re.search(r'(?:id=|\/)(\d{10,20})', final_url)
            if m_final:
                fb_uid = m_final.group(1)
                print(f"[{serial}] [THÀNH CÔNG] Chrome tự giải mã ra UID trên thanh địa chỉ: {fb_uid}")
            else:
                m_html = re.search(r'"userID"\s*:\s*"(\d{10,20})"', html_content)
                if not m_html:
                    m_html = re.search(r'fb://profile/(\d{10,20})', html_content)
                if not m_html:
                    m_html = re.search(r'"entity_id"\s*:\s*"(\d{10,20})"', html_content)

                if m_html:
                    fb_uid = m_html.group(1)
                    print(f"[{serial}] [THÀNH CÔNG] Dùng Chrome quét sâu vào mã nguồn trang web lấy được UID: {fb_uid}")
                else:
                    print(f"[{serial}] [LỖI] Trình duyệt đã vào link {final_url} nhưng vẫn bị che UID.")

        except Exception as e:
            print(f"[{serial}] [THẤT BẠI] Lỗi giả lập Chrome: {e}. Đang thử bằng CURL ngoại vi...")
            try:
                startupinfo = None
                if os.name == "nt":
                    startupinfo = subprocess.STARTUPINFO()
                    startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW
                curl_out = subprocess.check_output(
                    ["curl", "-s", "-L", "-A", "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/120.0.0.0 Safari/537.36", share_link],
                    timeout=15,
                    startupinfo=startupinfo
                ).decode('utf-8', errors='ignore')

                m_html = re.search(r'"userID"\s*:\s*"(\d{10,20})"', curl_out)
                if not m_html:
                    m_html = re.search(r'"entity_id"\s*:\s*"(\d{10,20})"', curl_out)
                if not m_html:
                    m_html = re.search(r'fb://profile/(\d{10,20})', curl_out)

                if m_html:
                    fb_uid = m_html.group(1)
                    print(f"[{serial}] [THÀNH CÔNG] CURL quét sâu vào mã nguồn trang web lấy được UID: {fb_uid}")
            except Exception as curl_err:
                print(f"[{serial}] [THẤT BẠI] Lỗi CURL nốt: {curl_err}")

    if fb_uid == "Trống":
        m = re.search(r'id=(\d{10,20})', full_clipboard)
        if not m:
            m = re.search(r'id=(\d{10,20})', clean_text)

        if m:
            fb_uid = m.group(1)
            print(f"[{serial}] SIÊU HOÀN HẢO! Đã lấy chuẩn UID sau nút băm tọa độ: {fb_uid}")
        else:
            nums = re.findall(r'(1000\d{11}|615\d{11,12}|\d{14,20})', full_clipboard)
            if not nums:
                nums = re.findall(r'(1000\d{11}|615\d{11,12}|\d{14,20})', clean_text)

            if nums:
                fb_uid = nums[-1]
                print(f"[{serial}] Lấy được dãy UID khủng trong lõi Clipboard: {fb_uid}")
            else:
                m2 = re.search(r'facebook\.com/([A-Za-z0-9._\-]+)', full_clipboard)
                if m2 and "profile.php" not in m2.group(1) and "help" not in m2.group(1) and "share" not in m2.group(1):
                    fb_uid = m2.group(1)
                    print(f"[{serial}] Link Facebook hiển thị Username ảo chữ, đã lấy: {fb_uid}")

    if fb_uid == "Trống" and len(full_clipboard) > 10:
        print(f"[{serial}] Lấy thất bại. Không tìm thấy UID trên thiết bị này.")

    if fb_uid != "Trống":
        fb_uid = re.sub(r'[^A-Za-z0-9._\-]', '', fb_uid)

    if return_home:
        try:
            adb_shell(serial, "input", "keyevent", "3", check=False, timeout=5)
        except Exception:
            pass

    return fb_uid, fb_name

    # sort by score desc, clickable desc
    candidates.sort(key=lambda t: (t[0], 1 if t[1] else 0), reverse=True)
    best = candidates[0]
    # If best candidate isn't clickable, look for a nearby clickable node and tap that instead
    if not best[1]:
        bx, by = best[2]
        # find any clickable node within 120px
        nearby_clickables: list[tuple[int, tuple[int,int]]] = []
        for node in root.iter("node"):
            cbounds = node.attrib.get("bounds") or ""
            ccenter = _center_from_bounds(cbounds)
            if not ccenter:
                continue
            cclick = (node.attrib.get("clickable") or "false").lower() == "true"
            if not cclick:
                continue
            dx = abs(ccenter[0] - bx)
            dy = abs(ccenter[1] - by)
            if dx <= 120 and dy <= 120:
                nearby_clickables.append((dx + dy, ccenter))
        if nearby_clickables:
            nearby_clickables.sort(key=lambda t: t[0])
            tap(serial, nearby_clickables[0][1][0], nearby_clickables[0][1][1])
            time.sleep(0.6)
            return True

    tap(serial, best[2][0], best[2][1])
    time.sleep(0.6)
    return True


def follow_facebook_page(serial: str, url: str) -> bool:
    """Open a Facebook Page link and try to tap the Follow/Like button.

    Returns True if a likely tap was performed.
    """
    open_link(serial, url)
    time.sleep(4)
    # Prefer exact 'follow' phrases first
    keywords = ["follow", "theo dõi", "theo doi", "follow page", "like"]
    if _find_and_tap_button(serial, keywords):
        time.sleep(1)
        return True
    # Fallback: try a top-center tap (covers many layouts)
    try:
        tap(serial, 540, 200)
        time.sleep(0.6)
        return True
    except Exception:
        return False


def join_facebook_group(serial: str, url: str) -> bool:
    """Open a Facebook Group link and try to tap the Join/Request button.

    Returns True if a likely tap was performed.
    """
    open_link(serial, url)
    time.sleep(4)
    # Prefer explicit join-group phrases
    keywords = ["join group", "join", "tham gia nhóm", "tham gia", "request to join"]
    if _find_and_tap_button(serial, keywords):
        time.sleep(1)
        return True
    # Fallback: try tapping top-center (many group UIs use a large centered button)
    try:
        tap(serial, 540, 200)
        time.sleep(0.6)
        return True
    except Exception:
        return False


def _emit_progress(progress: Callable[[str], None] | None, message: str) -> None:
    if not progress:
        return
    try:
        progress(message)
    except Exception:
        pass


def set_proxy(serial: str, proxy: str) -> None:
    proxy = proxy.strip()
    if not proxy:
        raise AdbError("Proxy trống.")
    adb_shell(serial, "settings", "put", "global", "http_proxy", proxy, timeout=20)


def connect_college_proxy(
    serial: str,
    proxy: str = "",
    package: str = "",
    progress: Callable[[str], None] | None = None,
) -> bool:
    try:
        _emit_progress(progress, "Dang mo College Proxy...")
        package = _launch_proxy_app(serial, package)
        _emit_progress(progress, f"Da mo {package}")
        time.sleep(2)
        if proxy.strip():
            _emit_progress(progress, "Dang dien proxy da luu...")
            host, port, username, password = parse_proxy_spec(proxy)
            _fill_proxy_form(serial, host, port, username, password)
            time.sleep(2)
        else:
            _emit_progress(progress, "Khong co proxy trong ho so, thu bam Start...")
            # If proxy is not provided, still tap Start so the existing app state can connect.
            try:
                _fill_proxy_form(serial, "", "", "", "")
            except Exception:
                pass
        _emit_progress(progress, "Dang bat Start Proxy Service...")
        time.sleep(3)
        ok = _proxy_connection_ok(serial)
        _emit_progress(progress, "Ket noi OK" if ok else "Ket noi chua xac nhan duoc")
        return ok
    except Exception as exc:
        _emit_progress(progress, f"Ket noi proxy that bai: {exc}")
        return False
        

def clear_proxy(serial: str) -> None:
    adb_shell(serial, "settings", "delete", "global", "http_proxy", timeout=20)


def set_location(serial: str, lat: float, lon: float, open_map: bool = True) -> None:
    """Best-effort: enable location service and open a geo: URI on the device.

    Note: fully overriding device GPS for apps requires mock-location tooling and
    developer options on the device; this helper performs non-destructive steps
    that generally make the device show the requested location (opens Maps).
    """
    try:
        adb_shell(serial, "svc", "location", "enable", timeout=10, check=False)
    except Exception:
        pass
    if open_map:
        uri = f"geo:{lat},{lon}"
        adb_shell(serial, "am", "start", "-a", "android.intent.action.VIEW", "-d", uri, check=False, timeout=10)


def batch_connect_proxy_with_location(
    serials: list[str],
    proxies: list[str],
    locations: list[tuple[float, float]] | None = None,
    delay_between: float = 3.0,
    verify: bool = True,
) -> dict:
    """Apply (optionally) a location to each device, then set proxy sequentially.

    - `serials`: list of device serials to operate on (order matters).
    - `proxies`: list of proxy strings; assigned round-robin if shorter than devices.
    - `locations`: optional list of (lat,lon) tuples; assigned round-robin if provided.
    - `delay_between`: seconds to wait between devices to avoid ADB overload.
    - `verify`: if True, read back `settings get global http_proxy` after setting.

    Returns a dict mapping serial -> result dict with keys `set_location`, `set_proxy`, `verify_proxy`.
    """
    results: dict = {}
    if not serials:
        return results
    for idx, serial in enumerate(serials):
        res: dict = {"set_location": None, "set_proxy": None, "verify_proxy": None}
        proxy = proxies[idx % len(proxies)] if proxies else ""
        loc = None
        if locations:
            loc = locations[idx % len(locations)]
        # Apply location if provided
        try:
            if loc:
                lat, lon = float(loc[0]), float(loc[1])
                set_location(serial, lat, lon)
                res["set_location"] = "ok"
            else:
                res["set_location"] = "skipped"
        except Exception as e:
            res["set_location"] = f"error: {e}"
        # Apply proxy
        try:
            if not proxy:
                raise AdbError("No proxy string provided")
            set_proxy(serial, proxy)
            res["set_proxy"] = "ok"
        except Exception as e:
            res["set_proxy"] = f"error: {e}"
        # Verify proxy
        if verify:
            try:
                cur = adb_shell(serial, "settings", "get", "global", "http_proxy", check=False, timeout=6)
                res["verify_proxy"] = cur.strip()
            except Exception as e:
                res["verify_proxy"] = f"error: {e}"
        results[serial] = res
        time.sleep(delay_between)
    return results
