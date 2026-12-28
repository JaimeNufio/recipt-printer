"""Runs on the real printer: pytest --hardware

Passing means the printer accepted and processed each job. Whether it *looks*
right is for a person to judge: every section prints what to expect.
The tests share one strip of paper, cut at the end.
"""
import time

import pytest
from PIL import Image, ImageDraw

import printer

pytestmark = pytest.mark.hardware


def expect(p, text):
    p.set(align="left", bold=True, normal_textsize=True)
    p.text(f"\n> {text}\n")
    p.set(bold=False)


def finish(p):
    printer.wait_until_done(p)
    assert printer.status(p).online


def test_is_a_tm_t88v(real):
    assert printer.model_name(real) == "TM-T88V"


def test_is_ready(real):
    s = printer.status(real)
    assert s.online and not (s.cover_open or s.error or s.paper_out), s


def test_leftover_replies_are_ignored(connect):
    # Unread replies stay queued in the printer, even across connections.
    p = connect()
    p._raw(b"\x1dIC")
    time.sleep(0.2)
    p.close()
    p = connect()
    try:
        assert printer.status(p).online
        p._raw(b"\x1dIC")
        time.sleep(0.2)
        printer.wait_until_done(p)
        assert printer.model_name(p) == "TM-T88V"
    finally:
        p.close()


def test_text(real):
    expect(real, "exactly one full line of digits")
    real.text("1234567890" * 4 + "12\n")
    expect(real, "bold, underlined, centred, right, big")
    real.set(bold=True)
    real.text("bold\n")
    real.set(bold=False, underline=1)
    real.text("underlined\n")
    real.set(underline=0, align="center")
    real.text("centred\n")
    real.set(align="right")
    real.text("right\n")
    real.set(align="left", double_width=True, double_height=True)
    real.text("big\n")
    expect(real, "e-acute n-tilde u-umlaut euro")
    real.text("é ñ ü €\n")
    finish(real)


def test_full_width_image(real):
    expect(real, "box with all 4 sides and an X")
    im = Image.new("1", (printer.WIDTH_PX, 128), 1)
    d = ImageDraw.Draw(im)
    d.rectangle((0, 0, 511, 127), outline=0, width=3)
    d.line((0, 0, 511, 127), fill=0, width=2)
    d.line((0, 127, 511, 0), fill=0, width=2)
    real.image(im)
    finish(real)


def test_greyscale_image(real):
    expect(real, "smooth fade, black to white")
    real.image(Image.linear_gradient("L").rotate(90).resize((printer.WIDTH_PX, 100)))
    finish(real)


def test_tall_image_has_no_seam(real):
    expect(real, "one unbroken diagonal, no gaps")
    im = Image.new("1", (printer.WIDTH_PX, 1100), 1)  # sent in two pieces
    ImageDraw.Draw(im).line((0, 0, 511, 1099), fill=0, width=6)
    real.image(im)
    finish(real)


def test_codes(real):
    expect(real, "scans as 4006381333931")
    real.barcode("4006381333931", "EAN13")
    expect(real, "scans as: hello from python")
    real.qr("hello from python", native=True, size=6)
    finish(real)


def test_separate_jobs_with_reconnects(connect):
    for n in range(1, 4):
        p = connect()
        try:
            if n == 1:
                expect(p, "jobs 1, 2, 3 in order, no cuts")
            p.text(f"job {n}\n")
            finish(p)
        finally:
            p.close()


def test_cut(real):
    expect(real, "paper is cut below this line")
    real.cut()
    finish(real)


# --- needs a person: pytest --interactive -s

def wait_for(check, message, seconds=60):
    print(f"\n*** {message} (waiting up to {seconds}s)", flush=True)
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if check():
            return
        time.sleep(0.5)
    pytest.fail(f"Timed out: {message}")


@pytest.mark.interactive
def test_notices_cover(real):
    wait_for(lambda: printer.status(real).cover_open, "OPEN the paper cover")
    assert not printer.status(real).online
    wait_for(lambda: printer.status(real).online, "CLOSE the paper cover")


@pytest.mark.interactive
def test_recovers_from_power_cycle(connect):
    def reachable():
        try:
            p = connect()
        except Exception:
            return False
        try:
            return printer.status(p, timeout=1).online
        except Exception:
            return False
        finally:
            p.close()

    assert reachable()
    wait_for(lambda: not reachable(), "Turn the printer OFF")
    wait_for(reachable, "Turn the printer ON")
    p = connect()
    try:
        p.text("back after power cycle\n")
        p.cut()
        finish(p)
    finally:
        p.close()
