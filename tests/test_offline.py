"""What we send, and how we read replies. No printer needed."""
from types import SimpleNamespace as NS

import pytest
from escpos.exceptions import ImageWidthError
from escpos.printer import Dummy
from PIL import Image

import printer


class FakePrinter(Dummy):
    """Records output and answers queries from a table, one byte per read."""

    def __init__(self, replies=None):
        super().__init__(profile=printer.PROFILE)
        self.replies, self.pending = replies or {}, b""

    def _raw(self, msg):
        super()._raw(msg)
        self.pending += self.replies.get(bytes(msg), b"")

    def _read(self):
        out, self.pending = self.pending[:1], self.pending[1:]
        return out


@pytest.fixture
def p():
    return FakePrinter()


def rasters(data):
    """Decode every GS v 0 command back into a 1-bit image."""
    images = []
    while (i := data.find(b"\x1dv0")) >= 0:
        w = int.from_bytes(data[i + 4:i + 6], "little")
        h = int.from_bytes(data[i + 6:i + 8], "little")
        body, data = data[i + 8:i + 8 + w * h], data[i + 8 + w * h:]
        images.append(Image.frombytes("1", (w * 8, h), bytes(b ^ 0xFF for b in body)))
    return images


# --- text, codes, cutting

def test_text_reaches_printer_unchanged(p):
    p.text("Hello printer\n")
    assert b"Hello printer\n" in p.output


@pytest.mark.parametrize("char", "éñü€")
def test_accented_text_is_not_replaced(p, char):
    p.text(char)
    assert not p.output.endswith(b"?")


def test_bold_switches_on_and_off(p):
    p.set(bold=True)
    assert b"\x1bE\x01" in p.output
    p.set(bold=False)
    assert p.output.endswith(b"\x1bE\x00") or b"\x1bE\x00" in p.output


def test_barcode_and_qr_use_printer_commands(p):
    p.barcode("4006381333931", "EAN13")
    p.qr("hello", native=True)
    assert b"4006381333931" in p.output
    assert b"\x1d(k" in p.output and b"hello" in p.output


@pytest.mark.parametrize("mode,command", [("FULL", b"\x1dV\x00"), ("PART", b"\x1dV\x01")])
def test_cut_feeds_first(p, mode, command):
    p.cut(mode)
    assert p.output == b"\x1bd\x06" + command


# --- images

def test_image_arrives_pixel_for_pixel(p):
    im = Image.new("1", (printer.WIDTH_PX, 40), 1)
    im.paste(0, (0, 0, 7, 3))
    im.paste(0, (500, 30, 512, 40))
    p.image(im)
    assert [r.tobytes() for r in rasters(p.output)] == [im.tobytes()]


def test_image_can_be_loaded_from_file(p, tmp_path):
    Image.new("L", (64, 64), 0).save(tmp_path / "a.png")
    p.image(str(tmp_path / "a.png"))
    assert rasters(p.output)[0].size == (64, 64)


def test_grey_is_dithered(p):
    p.image(Image.new("L", (80, 80), 128))
    black = rasters(p.output)[0].histogram()[0] / 80**2
    assert 0.45 < black < 0.55


def test_tall_image_is_split_without_losing_rows(p):
    p.image(Image.new("1", (512, 2000), 0))
    assert sum(r.height for r in rasters(p.output)) == 2000


def test_printing_several_images_does_not_cut(p):
    im = Image.new("1", (512, 128), 1)
    for _ in range(3):
        p.image(im)
    assert len(rasters(p.output)) == 3
    assert b"\x1dV" not in p.output


def test_oversized_image_is_rejected_until_fitted(p):
    big = Image.new("RGB", (1024, 600))
    with pytest.raises(ImageWidthError):
        p.image(big)
    fitted = printer.fit_image(big)
    assert fitted.size == (512, 300)
    p.image(fitted)


def test_fit_leaves_small_images_alone():
    assert printer.fit_image(Image.new("L", (100, 50))).size == (100, 50)


def test_transparent_areas_become_white():
    assert printer.fit_image(Image.new("RGBA", (8, 8), (0, 0, 0, 0))).getpixel((0, 0)) == 255


# --- replies

def replies(printer_=0x12, offline=0x12, paper=0x12):
    return {b"\x10\x04\x01": bytes([printer_]), b"\x10\x04\x02": bytes([offline]),
            b"\x10\x04\x04": bytes([paper])}


@pytest.mark.parametrize("answers,expected", [
    (replies(), dict(online=True)),
    (replies(0x1A, 0x16), dict(online=False, cover_open=True)),
    (replies(0x1A, 0x32, 0x7E), dict(online=False, paper_low=True, paper_out=True)),
    (replies(paper=0x1E), dict(online=True, paper_low=True)),
    (replies(0x1A, 0x52), dict(online=False, error=True)),
])
def test_status_decoding(answers, expected):
    base = dict(online=True, cover_open=False, error=False, paper_low=False, paper_out=False)
    assert printer.status(FakePrinter(answers)) == printer.Status(**{**base, **expected})


def test_silent_printer_is_an_error_not_ok(p):
    with pytest.raises(printer.PrinterError, match="got nothing"):
        printer.status(p, timeout=0.05)


def test_garbage_status_is_an_error():
    with pytest.raises(printer.PrinterError, match="Unexpected"):
        printer.status(FakePrinter(replies(0xFF)))


def test_model_name_is_assembled_from_partial_reads():
    assert printer.model_name(FakePrinter({b"\x1dIC": b"_TM-T88V\0"})) == "TM-T88V"


def test_model_name_skips_unrelated_message():
    # ";1" was seen on the real printer ahead of the actual answer.
    assert printer.model_name(FakePrinter({b"\x1dIC": b";1\0_TM-T88V\0"})) == "TM-T88V"


def test_wait_until_done_rejects_other_replies():
    with pytest.raises(printer.PrinterError, match="Unexpected"):
        printer.wait_until_done(FakePrinter({b"\x1dr\x01": b";1\0"}), timeout=0.05)


def test_wait_until_done():
    printer.wait_until_done(FakePrinter({b"\x1dr\x01": b"\0"}), timeout=0.05)
    with pytest.raises(printer.PrinterError):
        printer.wait_until_done(FakePrinter(), timeout=0.05)


# --- USB detection

def device(product, cls, endpoints):
    class Interface(list):
        bInterfaceClass = cls
    eps = Interface(NS(bEndpointAddress=a, bmAttributes=2) for a in endpoints)
    return type("Dev", (), {"idVendor": printer.EPSON, "idProduct": product,
                            "__getitem__": lambda self, i: [eps]})()


@pytest.mark.parametrize("cls", [0x07, 0xFF])
def test_finds_printer_and_endpoints_past_other_devices(monkeypatch, cls):
    devices = [device(0x1111, 0x08, [0x81, 0x02]), device(0x0202, cls, [0x01, 0x82])]
    monkeypatch.setattr(printer.usb.core, "find", lambda **k: iter(devices))
    assert printer.find_usb() == (0x04B8, 0x0202, 0x82, 0x01)


def test_missing_printer_is_a_clear_error(monkeypatch):
    monkeypatch.setattr(printer.usb.core, "find", lambda **k: iter([]))
    with pytest.raises(printer.PrinterError, match="No Epson USB printer"):
        printer.open_usb()
