"""Versioned part evidence and reusable, directional conversion capabilities."""

# LCEDA public library observations. Keep numbering separate from functional roles.
OBSERVED = {
    "schema": "copperpact.library.v1", "bridge": "4.1.128.eafc08c8", "retrieved": "2026-12-18T17:37:38.566839+00:00",
    "rows": [
        dict(code="C99652", name="CH340E", device="41c7fb6d1ae347aab2d8e81f280312f1",
             symbol="da818c84d1ee406d92fcaada8e14436a", footprint="0410a7744ab64f6b9a8107a9b83504ef",
             package="", pins=[["1","UD+"],["2","UD-"],["3","GND"],["4","RTS#"],["5","CTS#"],["6","TNOW"],["7","VCC"],["8","TXD"],["9","RXD"],["10","V3"]], pads=["1","2","3","4","5","10","9","8","7","6"]),
        dict(code="C2671345", name="THVD1410DR", device="971d948fd036426ca185ce6e83d6df9a",
             symbol="0b90624c14294a0180e3282d03badfd0", footprint="2e6932429ae745aea190762fe65ff34b",
             package="", pins=[["1","R"],["2","RE#"],["3","DE"],["4","D"],["5","GND"],["6","A"],["7","B"],["8","VCC"]], pads=["5","6","7","8","4","3","2","1"]),
        dict(code="C2671361", name="THVD1450DR", device="f1f340b72ba245e08ad583538e703a1d",
             symbol="b88d1f7dd99e48ecb1a52399e426615b", footprint="2e6932429ae745aea190762fe65ff34b",
             package="", pins=[["1","R"],["2","RE#"],["3","DE"],["4","D"],["5","GND"],["6","A"],["7","B"],["8","VCC"]], pads=["5","6","7","8","4","3","2","1"]),
        dict(code="C1591", name="CL10B104KB8NNNC", device="ac7072e4a0764739a31216c96ed3c9cc",
             symbol="7e4a3fa416de498785d4b983a65978c9", footprint="76d6c29a47804db487f8a92b2621751b",
             package="", pins=[["1","1"],["2","2"]], pads=["2","1"]),
    ],
}
OBSERVED_SHA256 = "14dc01a5c73c3b6157d3151f47b5bf66ac47f3347e770d887fe658860316b995"

TI = "https://www.ti.com/lit/ds/symlink/thvd1450.pdf"
WCH = "https://www.mouser.com/datasheet/2/813/DS-16278-CH340E-1826268.pdf"
BYPASS = "C1591"
LINE = dict(package="SOIC-8 D", manufacturer="TI", source=TI, mv=[3000, 5500])
PARTS = {
    "C2671345": dict(LINE, mpn="THVD1410DR", max_bps=500000),
    "C2671361": dict(LINE, mpn="THVD1450DR", max_bps=50000000),
    # Only the nominal 5 V application with separate V3 bypass is described here.
    "C99652": dict(mpn="CH340E", package="MSOP-10", manufacturer="WCH", source=WCH,
                   mv=[5000, 5000], min_bps=50, max_bps=2000000),
    BYPASS: dict(mpn="CL10B104KB8NNNC", package="0603", manufacturer="Samsung",
                 source="https://www.lcsc.com/product-detail/C1591.html", nf=100, mv=[0, 50000]),
}

# Pin order follows the manufacturer's top view. Each entry requires a matching
# observed number and role. Direction is relative to the component.
MODULES = {
    "bridge": dict(left="usb", right="uart", candidates=["C99652"],
                   supply="usb", direction="auto", auxiliary="v3", pins=[
                       ("UD+", "usb.dp", "io"), ("UD-", "usb.dm", "io"),
                       ("GND", "ground", "sink"), ("RTS#", None, "nc"), ("CTS#", None, "nc"),
                       ("TNOW", "uart.enable", "out"), ("VCC", "power", "sink"),
                       ("TXD", "uart.tx", "out"), ("RXD", "uart.rx", "in"),
                       ("V3", "bridge.v3", "out")]),
    "line": dict(left="uart", right="rs485", candidates=["C2671345", "C2671361"],
                 duplex="half", termination="external", pins=[
                     ("R", "uart.rx", "out"), ("RE#", "uart.enable", "in"),
                     ("DE", "uart.enable", "in"), ("D", "uart.tx", "in"),
                     ("GND", "ground", "sink"), ("A", "rs485.a", "io"),
                     ("B", "rs485.b", "io"), ("VCC", "power", "sink")]),
}

# External port signatures as seen looking downstream from the host.
PORTS = {
    "usb": {"dp": "io", "dm": "io"},
    "uart": {"tx": "out", "rx": "in", "enable": "out"},
    "rs485": {"a": "io", "b": "io"},
}
