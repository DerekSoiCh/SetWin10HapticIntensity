import argparse
import ctypes
from ctypes import wintypes
import sys
import time
import hid
import logging
from pathlib import Path

# Goodix 汇顶 GXTP5100 (gt7868q芯片参数)
VID = 0x27C6
PID = 0x01E9
REPORT_ID = 0x09

FILE_SHARE_READ = 0x00000001
FILE_SHARE_WRITE = 0x00000002
OPEN_EXISTING = 3
DESIRED_ACCESS = 0

INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value

# 必须使用 use_last_error=True 加载涉及错误码的 DLL。
kernel32 = ctypes.WinDLL("kernel32.dll", use_last_error=True)
hid_dll = ctypes.WinDLL("hid.dll", use_last_error=True)

kernel32.CreateFileW.argtypes = [
    wintypes.LPCWSTR,  # lpFileName
    wintypes.DWORD,    # dwDesiredAccess
    wintypes.DWORD,    # dwShareMode
    ctypes.c_void_p,   # lpSecurityAttributes
    wintypes.DWORD,    # dwCreationDisposition
    wintypes.DWORD,    # dwFlagsAndAttributes
    wintypes.HANDLE,   # hTemplateFile
]
kernel32.CreateFileW.restype = wintypes.HANDLE

kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
kernel32.CloseHandle.restype = wintypes.BOOL

hid_dll.HidD_SetFeature.argtypes = [
    wintypes.HANDLE,
    ctypes.c_void_p,
    wintypes.DWORD,
]
hid_dll.HidD_SetFeature.restype = wintypes.BOOLEAN

def enable_logging() -> Path:
    LOG_FILE = (
        Path.home()
        / "AppData"
        / "Local"
        / "SetWin10HapticIntensity"
        / "log_SetWin10HapticIntensity.log"
    )
    LOG_FILE.parent.mkdir(
        parents=True,
        exist_ok=True
    )
    logging.basicConfig(
        filename=LOG_FILE,
        level=logging.INFO,
        format="%(asctime)s | %(levelname)s | %(message)s",
        encoding="utf-8"
    )
    return LOG_FILE

def log_print(message, level = "info", write_log : bool = False):
    print(message)
    if not write_log:
        return
    if level == "error":
        logging.error(message)
    else:
        logging.info(message)

def find_touchpad_path(verbose: bool = True, write_log : bool = False) -> str | None:
    """查找 GXTP5100 的 Col02 顶层集合。"""

    if verbose:
        log_print("Looking for GXTP5100 & Col02...", write_log = write_log)

    for device in hid.enumerate(VID, PID):
        raw_path = device.get("path")

        if isinstance(raw_path, bytes):
            path = raw_path.decode("utf-8", errors="strict")
        else:
            path = str(raw_path)

        if verbose and write_log:
            log_print(
                f"VID={device.get('vendor_id', 0):04X} "
                f"PID={device.get('product_id', 0):04X} "
                f"UsagePage={device.get('usage_page')} "
                f"Usage={device.get('usage')} "
                f"Path={path}",
                write_log = write_log
            )

        # Windows 返回的路径通常是小写，但不应依赖大小写。
        if "col02" in path.casefold():
            return path

    return None


def wait_for_touchpad(timeout_seconds: int, verbose: bool = True, write_log : bool = False) -> str | None:
    """开机或唤醒后循环等待 HID 设备完成枚举。"""

    deadline = time.monotonic() + timeout_seconds
    attempt = 1

    while True:
        path = find_touchpad_path(verbose=verbose and attempt == 1, write_log = write_log)
        if path:
            return path

        if time.monotonic() >= deadline:
            return None

        if verbose and write_log:
            log_print(f"Touchpad not ready; retrying... attempt={attempt}", write_log = write_log)

        attempt += 1
        time.sleep(1)


def attenuation_from_percent(intensity: int, write_log: bool = False) -> int:
    if not 0 <= intensity <= 100:
        if write_log:
            log_print("Intensity must be between 0 and 100.", level = "error", write_log = write_log)
        raise ValueError("Intensity must be between 0 and 100.")

    # 100% -> 1，75% -> 26，50% -> 51，25% -> 76，0% -> 100
    return min(100, 101 - intensity)


def set_haptic(intensity: int, target_path: str, verbose: bool = True, write_log: bool = False) -> bool:
    val = attenuation_from_percent(intensity, write_log)

    # 已验证有效的 Feature Report：
    # byte 0 = Report ID 9
    # byte 1 = attenuation
    payload = (ctypes.c_ubyte * 2)(REPORT_ID, val)
    payload_length = 2

    ctypes.set_last_error(0)

    handle = kernel32.CreateFileW(
        target_path,
        DESIRED_ACCESS,
        FILE_SHARE_READ | FILE_SHARE_WRITE,
        None,
        OPEN_EXISTING,
        0,
        None,
    )

    if handle == INVALID_HANDLE_VALUE:
        error = ctypes.get_last_error()
        if write_log:
            log_print(f"ERROR: CreateFileW failed; Win32 error={error}", level = "error", write_log = write_log)
        return False

    try:
        if write_log:
            log_print(
                f"Sending Feature Report: "
                f"[0x{REPORT_ID:02X}, 0x{val:02X}]",
                write_log = write_log
            )

        ctypes.set_last_error(0)

        result = hid_dll.HidD_SetFeature(
            handle,
            ctypes.cast(payload, ctypes.c_void_p),
            payload_length,
        )

        if not result:
            error = ctypes.get_last_error()
            if write_log:
                log_print(f"ERROR: HidD_SetFeature failed; Win32 error={error}", level = "error", write_log = write_log)
            return False

        log_print(f"SUCCESS: haptic feedback intensity set to {intensity}%", write_log = write_log)
        return True

    finally:
        if not kernel32.CloseHandle(handle):
            error = ctypes.get_last_error()
            if write_log:
                log_print(f"WARNING: CloseHandle failed; Win32 error={error}", level = "error", write_log = write_log)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Set Goodix GXTP5100 touchpad haptic feedback intensity."
    )
    parser.add_argument(
        "intensity",
        nargs="?",
        type=int,
        default=100,
        help="Haptic intensity from 0 to 100. Default: 100.",
    )
    parser.add_argument(
        "--wait",
        type=int,
        default=30,
        metavar="SECONDS",
        help="Wait for the touchpad after boot/resume. Default: 30.",
    )
    parser.add_argument(
        "--quiet",
        action="store_true",
        help="Suppress device enumeration details.",
    )
    parser.add_argument(
        "--log",
        action="store_true",
        help="Enable log. No logs(Default)."
    )
    return parser.parse_args()


def main() -> int:
    args = parse_args()  
    write_log = args.log
    verbose = not args.quiet
    
    if write_log:
        enable_logging()
    
    if not 0 <= args.intensity <= 100:
        log_print("ERROR: intensity must be between 0 and 100.", level = "error", write_log = write_log)
        return 2
    
    path = wait_for_touchpad(
        timeout_seconds = max(0, args.wait),
        verbose = verbose,
        write_log = write_log
    )

    if not path:
        log_print(f"ERROR: GXTP5100 Col02 was not found within {args.wait} seconds.", level = "error", write_log = write_log)
        return 3

    if verbose:
        log_print(f"Target path: {path}", write_log = write_log)
        
    return 0 if set_haptic(args.intensity, path, verbose = verbose, write_log = write_log) else 4

if __name__ == "__main__":
    sys.exit(main())