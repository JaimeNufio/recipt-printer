import pytest

import printer


def pytest_addoption(parser):
    g = parser.getgroup("printer")
    g.addoption("--hardware", action="store_true", help="print on a real printer")
    g.addoption("--interactive", action="store_true",
                help="also run tests that ask you to touch the printer (use with -s)")
    g.addoption("--host", help="printer IP address, instead of USB")
    g.addoption("--serial", help="serial device, instead of USB")
    g.addoption("--baud", type=int, default=38400)


def pytest_collection_modifyitems(config, items):
    interactive = config.getoption("--interactive")
    hardware = config.getoption("--hardware") or interactive
    for item in items:
        if "interactive" in item.keywords and not interactive:
            item.add_marker(pytest.mark.skip(reason="needs --interactive"))
        elif "hardware" in item.keywords and not hardware:
            item.add_marker(pytest.mark.skip(reason="needs --hardware"))


@pytest.fixture
def connect(request):
    """A function that opens the real printer."""
    opt = request.config.getoption
    if opt("--host"):
        return lambda: printer.open_network(opt("--host"))
    if opt("--serial"):
        return lambda: printer.open_serial(opt("--serial"), opt("--baud"))
    return printer.open_usb


@pytest.fixture
def real(connect):
    p = connect()
    p.hw("INIT")
    yield p
    p.close()
