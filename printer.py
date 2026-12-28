"""Thin layer over python-escpos for an Epson TM-T88V (M244A).

The open_* functions return ordinary python-escpos printers, so its whole API
(text, set, image, barcode, qr, cut...) is available. This module adds USB
auto-detection, image fitting, and status calls that fail loudly instead of
guessing when the printer doesn't answer.
"""
import re
import time
from dataclasses import dataclass

import usb.core
import usb.util
from escpos.exceptions import DeviceNotFoundError
from escpos.printer import Network, Serial, Usb
from PIL import Image

PROFILE = "TM-T88V"
WIDTH_PX = 512  # printable dots across 80 mm paper
COLUMNS = 42    # characters per line in the default font
EPSON = 0x04B8
TIMEOUT = 10    # seconds


class PrinterError(Exception):
    """The printer is missing, inaccessible or not answering."""


# --- connecting ------------------------------------------------------------

def find_usb():
    """Return (vendor, product, in_ep, out_ep) of the first Epson receipt printer."""
    # Epson's vendor ID also covers scanners and inkjets, so check the interface.
    for dev in usb.core.find(find_all=True, idVendor=EPSON):
        for intf in dev[0]:
            if intf.bInterfaceClass not in (0x07, 0xFF):  # printer / vendor class
                continue
            bulk = [e.bEndpointAddress for e in intf
                    if usb.util.endpoint_type(e.bmAttributes) == usb.util.ENDPOINT_TYPE_BULK]
            ins = [a for a in bulk if a & 0x80]
            outs = [a for a in bulk if not a & 0x80]
            if ins and outs:
                return dev.idVendor, dev.idProduct, ins[0], outs[0]
    raise PrinterError("No Epson USB printer found. Is it on? Check `lsusb | grep 04b8`.")


def open_usb():
    vendor, product, in_ep, out_ep = find_usb()
    p = Usb(vendor, product, timeout=TIMEOUT * 1000, in_ep=in_ep, out_ep=out_ep,
            profile=PROFILE)
    try:
        p.open()
        usb.util.claim_interface(p.device, 0)  # python-escpos only logs access errors
    except (DeviceNotFoundError, usb.core.USBError) as e:
        p.close()
        raise PrinterError(f"Found {vendor:04x}:{product:04x} but can't open it ({e}). "
                           "Is 70-epson-escpos.rules installed?") from e
    return p


def open_network(host):
    return Network(host, timeout=TIMEOUT, profile=PROFILE)


def open_serial(device, baudrate=38400):
    return Serial(device, baudrate=baudrate, profile=PROFILE)


# --- images ----------------------------------------------------------------

def fit_image(image, width=WIDTH_PX):
    """Flatten transparency onto white and shrink to the paper width if needed."""
    if image.mode in ("RGBA", "LA", "P", "PA"):
        rgba = image.convert("RGBA")
        image = Image.new("RGBA", rgba.size, "white")
        image.alpha_composite(rgba)
    if image.mode != "1":
        image = image.convert("L")
    if image.width > width:
        height = max(1, round(image.height * width / image.width))
        image = image.convert("L").resize((width, height))
    return image


# --- talking back ----------------------------------------------------------

def _discard_old_replies(p):
    """Drop unread replies; the printer keeps them even across connections."""
    if isinstance(p, Serial):
        p.device.reset_input_buffer()
        return
    if isinstance(p, Usb):
        def read():
            return p.device.read(p.in_ep, 64, 20)
    elif isinstance(p, Network):
        p.device.settimeout(0.02)

        def read():
            return p.device.recv(64)
    else:
        return
    try:
        while len(read()):
            pass
    except (TimeoutError, usb.core.USBTimeoutError):
        pass
    finally:
        if isinstance(p, Network):
            p.device.settimeout(TIMEOUT)


def _query(p, command, complete, timeout=TIMEOUT):
    """Send a command and read until complete(reply) is true."""
    _discard_old_replies(p)
    p._raw(command)
    reply = b""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            reply += bytes(p._read())
        except TimeoutError:  # sockets
            pass
        except usb.core.USBTimeoutError:
            pass
        if complete(reply):
            return reply
        time.sleep(0.01)
    raise PrinterError(f"No complete reply to {command.hex(' ')} (got {reply.hex(' ') or 'nothing'})")


@dataclass(frozen=True)
class Status:
    online: bool
    cover_open: bool
    error: bool
    paper_low: bool
    paper_out: bool


def status(p, timeout=3):
    """Read real-time status. Works even while the printer is offline."""
    def ask(n):  # DLE EOT n
        b = _query(p, bytes([0x10, 0x04, n]), len, timeout)[0]
        if b & 0x93 != 0x12:  # bits that are fixed in every DLE EOT reply
            raise PrinterError(f"Unexpected status byte {b:#04x}")
        return b
    printer, offline, paper = ask(1), ask(2), ask(4)
    return Status(online=not printer & 0x08, cover_open=bool(offline & 0x04),
                  error=bool(offline & 0x40), paper_low=bool(paper & 0x0C),
                  paper_out=bool(paper & 0x60))


def model_name(p):
    """Ask the printer for its model name, e.g. 'TM-T88V'."""
    answer = re.compile(rb"_([^\0]*)\0")  # the reply is framed as _..NUL
    reply = _query(p, b"\x1dIC", answer.search)  # GS I 67
    return answer.search(reply)[1].decode("ascii")


def wait_until_done(p, timeout=30):
    """Block until the printer has worked through everything sent so far."""
    # GS r is queued behind earlier data, so its reply means that data was processed.
    b = _query(p, b"\x1dr\x01", len, timeout)[0]
    if b & 0x90:  # bits that are always 0 in a GS r reply
        raise PrinterError(f"Unexpected reply {b:#04x} while waiting for the printer")
