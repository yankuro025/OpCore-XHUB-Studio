"""
applealc_studio.py - Full AppleALC Audio Studio for OpCore XHUB Studio.

Inspired by 5T33Z0/AppleALC-Guides (AppleALC_Layout-ID + AppleALC Slim Builder):
1. Linux / OpenCore `codec_dump.txt` parser (hex + decimal, Pin Default 32-bit decoder,
   EAPD detection, Connection list graph).
2. Automatic Signal Path / PathMap tracer (Output: Pin -> Mixer -> DAC; Input: Pin -> Mixer/Sel -> ADC).
3. Zero-dependency SVG Codec Routing Graph generator (Hex + Dec node labels, color-coded paths).
4. PinConfig 4-byte HDA verb generator (71C/71D/71E/71F + 70C02 EAPD) & `alc-verb` troubleshooter.
5. AppleALC `Platforms<ID>.xml` & `layout<ID>.xml` generator & exporter.
6. Full `AppleALC Slim Builder` (scans `acidanthera/AppleALC` source, prunes all unneeded codecs,
   layouts, platforms, and PinConfigs in an isolated workspace, fetches MacKernelSDK + Lilu Debug,
   and compiles a slim `AppleALC-<codec>-layout<id>.kext` via `xcodebuild` on macOS).
7. Built-in `alcid` lookup (from OpCore's `codec_layouts.py`) & Alternative Audio Kexts reference.
"""
from __future__ import annotations

import json
import os
import plistlib
import re
import shutil
import subprocess
import sys
import tempfile
import urllib.request
import zipfile
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple
from xml.sax.saxutils import escape as xml_escape

from Scripts.datasets import codec_layouts


# ---------------------------------------------------------------------------
# HDA Pin Default 32-bit Decoding Tables (Intel HD Audio Specification)
# ---------------------------------------------------------------------------

PIN_CONNECTIVITY = {
    0: "Jack",
    1: "No Connection",
    2: "Internal / Fixed",
    3: "Jack + Internal",
}

PIN_LOCATION_GROSS = {
    0: "External",
    1: "Internal",
    2: "Separate",
    3: "Other",
}

PIN_LOCATION_GEO = {
    0x0: "N/A",
    0x1: "Rear",
    0x2: "Front",
    0x3: "Left",
    0x4: "Right",
    0x5: "Top",
    0x6: "Bottom",
    0x7: "Special",
    0x8: "Special",
    0x9: "Special",
}

PIN_DEFAULT_DEVICE = {
    0x0: "Line Out",
    0x1: "Speaker",
    0x2: "HP Out",
    0x3: "CD",
    0x4: "SPDIF Out",
    0x5: "Digital Out",
    0x6: "Modem Line",
    0x7: "Modem Handset",
    0x8: "Line In",
    0x9: "AUX",
    0xA: "Mic",
    0xB: "Telephony",
    0xC: "SPDIF In",
    0xD: "Digital In",
    0xE: "Reserved",
    0xF: "Other",
}

PIN_CONN_TYPE = {
    0x0: "Unknown",
    0x1: "1/8\" Stereo",
    0x2: "1/4\" Stereo",
    0x3: "ATAPI Internal",
    0x4: "RCA",
    0x5: "Optical",
    0x6: "Digital",
    0x7: "Analog",
    0x8: "DIN",
    0x9: "XLR",
    0xA: "RJ-11",
    0xB: "Combo",
    0xF: "Other",
}

PIN_COLOR = {
    0x0: "Unknown",
    0x1: "Black",
    0x2: "Grey",
    0x3: "Blue",
    0x4: "Green",
    0x5: "Red",
    0x6: "Orange",
    0x7: "Yellow",
    0x8: "Purple",
    0x9: "Pink",
    0xE: "White",
    0xF: "Other",
}

ALT_AUDIO_KEXTS: List[Dict[str, str]] = [
    {
        "name": "SimpleHDA",
        "codec": "All AppleHDA-compatible codecs (macOS 26 Tahoe)",
        "repo": "https://github.com/laobamac/SimpleHDA",
        "notes": "Memulihkan stack AppleHDA native di macOS 26 Tahoe tanpa OCLP root patch agar AppleALC tetap berjalan.",
    },
    {
        "name": "AMDMicrophone",
        "codec": "AMD Audio Co-Processor (ACP) — Ryzen Renoir/Mobile",
        "repo": "https://github.com/qhuyduong/AMDMicrophone",
        "notes": "Mengaktifkan mikrofon digital internal AMD ACP pada laptop Ryzen; tetap gunakan AppleALC untuk output audio.",
    },
    {
        "name": "TGLDmic",
        "codec": "Intel Smart Sound DSP (SOF DMIC) — Comet / Cannon / Tiger Lake",
        "repo": "https://github.com/labrouss/TGLDmic",
        "notes": "Mengaktifkan mikrofon digital internal (DMIC) laptop Intel Gen 10–11; tetap gunakan AppleALC untuk output.",
    },
    {
        "name": "CirrusAudioFixup",
        "codec": "Cirrus Logic CS35L41 Smart Amplifier",
        "repo": "https://github.com/hoaug-tran/CirrusAudioFixup",
        "notes": "Dukungan eksperimental untuk laptop dengan smart amplifier CS35L41 (inisialisasi amp, firmware DSP, sleep/wake).",
    },
]

SAMPLE_ALC256_DUMP = """Codec: Realtek ALC256
Address: 0
AFG Function Id: 0x1 (unsol 1)
Vendor Id: 0x10ec0256
Subsystem Id: 0x10280810
Revision Id: 0x100002
No Modem Function Group found
Default PCM:
    rates [0x560]: 44100 48000 96000 192000
    bits [0xe]: 16 20 24
    formats [0x1]: PCM
Node 0x02 [Audio Output] wcaps 0x41d: Stereo Amp-Out
  Amp-Out caps: ofs=0x57, nsteps=0x57, stepsize=0x02, mute=0
  Amp-Out vals:  [0x4b 0x4b]
Node 0x03 [Audio Output] wcaps 0x41d: Stereo Amp-Out
  Amp-Out caps: ofs=0x57, nsteps=0x57, stepsize=0x02, mute=0
  Amp-Out vals:  [0x4b 0x4b]
Node 0x08 [Audio Input] wcaps 0x10051b: Stereo Amp-In
  Amp-In caps: ofs=0x17, nsteps=0x3f, stepsize=0x02, mute=1
  Connection: 1
     0x23
Node 0x09 [Audio Input] wcaps 0x10051b: Stereo Amp-In
  Amp-In caps: ofs=0x17, nsteps=0x3f, stepsize=0x02, mute=1
  Connection: 1
     0x22
Node 0x0c [Audio Mixer] wcaps 0x20010b: Stereo Amp-In
  Connection: 2
     0x02 0x0b
Node 0x0d [Audio Mixer] wcaps 0x20010b: Stereo Amp-In
  Connection: 2
     0x03 0x0b
Node 0x12 [Pin Complex] wcaps 0x40040b: Stereo Amp-In
  Pincap 0x00000020: IN
  Pin Default 0x90a60130: [Fixed] Mic at Int N/A
    Conn = Digital, Color = Unknown
    DefAssociation = 0x3, Sequence = 0x0
    Misc = NO_PRESENCE
  Pin-ctls: 0x20: IN
Node 0x14 [Pin Complex] wcaps 0x40058d: Stereo Amp-Out
  Pincap 0x00010014: OUT EAPD Detect
  EAPD 0x2: EAPD
  Pin Default 0x90170110: [Fixed] Speaker at Int N/A
    Conn = Analog, Color = Unknown
    DefAssociation = 0x1, Sequence = 0x0
    Misc = NO_PRESENCE
  Pin-ctls: 0x40: OUT
  Connection: 2
     0x0c* 0x0d
Node 0x19 [Pin Complex] wcaps 0x40048b: Stereo Amp-In
  Pincap 0x00003724: IN Detect
    Vref caps: HIZ 50 GRD 80 100
  Pin Default 0x03a11040: [Jack] Mic at Ext Left
    Conn = 1/8, Color = Black
    DefAssociation = 0x4, Sequence = 0x0
  Pin-ctls: 0x24: IN VREF_80
Node 0x21 [Pin Complex] wcaps 0x40058d: Stereo Amp-Out
  Pincap 0x0001001c: OUT HP EAPD Detect
  EAPD 0x2: EAPD
  Pin Default 0x03211020: [Jack] HP Out at Ext Left
    Conn = 1/8, Color = Black
    DefAssociation = 0x2, Sequence = 0x0
  Pin-ctls: 0xc0: OUT HP
  Connection: 2
     0x0c 0x0d*
Node 0x22 [Audio Mixer] wcaps 0x20010b: Stereo Amp-In
  Connection: 2
     0x19 0x12
Node 0x23 [Audio Mixer] wcaps 0x20010b: Stereo Amp-In
  Connection: 2
     0x12 0x19
"""


@dataclass
class CodecNode:
    nid_hex: str
    nid_dec: int
    widget_type: str  # "Audio Output" | "Audio Input" | "Audio Mixer" | "Audio Selector" | "Pin Complex" | ...
    wcaps: str = ""
    pin_default_hex: str = ""
    connectivity: str = ""
    location: str = ""
    device: str = ""
    conn_type: str = ""
    color: str = ""
    association: int = 0
    sequence: int = 0
    misc: int = 0
    has_eapd: bool = False
    is_output_pin: bool = False
    is_input_pin: bool = False
    connections_hex: List[str] = field(default_factory=list)
    connections_dec: List[int] = field(default_factory=list)
    active_conn_dec: Optional[int] = None
    verb_hex: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


def decode_pin_default(pin_hex: str) -> Dict[str, Any]:
    val = int(pin_hex, 16)
    port_conn = (val >> 30) & 0x3
    loc_gross = (val >> 28) & 0x3
    loc_geo = (val >> 24) & 0xF
    def_dev = (val >> 20) & 0xF
    conn_t = (val >> 16) & 0xF
    color = (val >> 12) & 0xF
    misc = (val >> 8) & 0xF
    assoc = (val >> 4) & 0xF
    seq = val & 0xF
    gross_s = PIN_LOCATION_GROSS.get(loc_gross, "Other")
    geo_s = PIN_LOCATION_GEO.get(loc_geo, "N/A")
    return {
        "connectivity": PIN_CONNECTIVITY.get(port_conn, "Unknown"),
        "port_conn_code": port_conn,
        "location": f"{gross_s} {geo_s}".strip(),
        "device": PIN_DEFAULT_DEVICE.get(def_dev, "Other"),
        "device_code": def_dev,
        "conn_type": PIN_CONN_TYPE.get(conn_t, "Unknown"),
        "color": PIN_COLOR.get(color, "Unknown"),
        "misc": misc,
        "association": assoc,
        "sequence": seq,
        "is_active": port_conn != 1 and val != 0x411111F0 and val != 0x40000000,
    }


def build_pin_verbs(nid_dec: int, pin_hex: str, has_eapd: bool = False, address: int = 0) -> str:
    """Build AppleALC 4-byte HDA PinConfig verbs (71C/71D/71E/71F + optional 70C02 EAPD)."""
    val = int(pin_hex, 16)
    b0 = val & 0xFF
    b1 = (val >> 8) & 0xFF
    b2 = (val >> 16) & 0xFF
    b3 = (val >> 24) & 0xFF
    prefix = f"{address:X}{nid_dec:02X}"
    verbs = [
        f"{prefix}71C{b0:02X}",
        f"{prefix}71D{b1:02X}",
        f"{prefix}71E{b2:02X}",
        f"{prefix}71F{b3:02X}",
    ]
    if has_eapd:
        verbs.append(f"{prefix}70C02")
    return " ".join(verbs)


def parse_codec_dump(raw_text: str) -> Dict[str, Any]:
    """
    Parse a Linux `/proc/asound/card*/codec#*` or OpenCore `Codec0.txt` dump.
    Returns metadata, decoded nodes, traced output/input PathMaps, PinConfig verbs,
    decimal dump text, SVG routing diagram, and alc-verb troubleshooting commands.
    """
    if not raw_text or not raw_text.strip():
        raise ValueError("Codec dump kosong.")

    codec_name = "Unknown Codec"
    address = 0
    vendor_id_hex = "0x00000000"
    vendor_id_dec = 0
    subsys_id_hex = "0x00000000"
    rev_id_hex = "0x00000000"

    m = re.search(r"^\s*Codec:\s*(.+)$", raw_text, re.M)
    if m:
        codec_name = m.group(1).strip()
    m = re.search(r"^\s*Address:\s*(\d+)", raw_text, re.M)
    if m:
        address = int(m.group(1))
    m = re.search(r"^\s*Vendor Id:\s*(0x[0-9a-fA-F]+)", raw_text, re.M)
    if m:
        vendor_id_hex = m.group(1).lower()
        vendor_id_dec = int(vendor_id_hex, 16)
    m = re.search(r"^\s*Subsystem Id:\s*(0x[0-9a-fA-F]+)", raw_text, re.M)
    if m:
        subsys_id_hex = m.group(1).lower()
    m = re.search(r"^\s*Revision Id:\s*(0x[0-9a-fA-F]+)", raw_text, re.M)
    if m:
        rev_id_hex = m.group(1).lower()

    # Split into Node blocks
    node_splits = list(re.finditer(r"^Node\s+(0x[0-9a-fA-F]+)\s+\[([^\]]+)\](.*)$", raw_text, re.M))
    nodes: List[CodecNode] = []
    node_map: Dict[int, CodecNode] = {}

    for idx, nm in enumerate(node_splits):
        start = nm.start()
        end = node_splits[idx + 1].start() if idx + 1 < len(node_splits) else len(raw_text)
        block = raw_text[start:end]
        nid_hex = nm.group(1).lower()
        nid_dec = int(nid_hex, 16)
        wtype = nm.group(2).strip()
        wcaps = nm.group(3).strip()

        cn = CodecNode(nid_hex=nid_hex, nid_dec=nid_dec, widget_type=wtype, wcaps=wcaps)

        # Connections
        cm = re.search(r"Connection:\s*\d+\s*\n((?:\s+0x[0-9a-fA-F]+\*?(?:\s+0x[0-9a-fA-F]+\*?)*\n?)+)", block)
        if cm:
            for tok in re.findall(r"(0x[0-9a-fA-F]+)(\*?)", cm.group(1)):
                ch = tok[0].lower()
                cd = int(ch, 16)
                cn.connections_hex.append(ch)
                cn.connections_dec.append(cd)
                if tok[1] == "*":
                    cn.active_conn_dec = cd

        if wtype == "Pin Complex":
            cn.has_eapd = bool(re.search(r"\bEAPD\b", block))
            cn.is_output_pin = bool(re.search(r"Pincap[^:]*:[^\n]*\bOUT\b", block))
            cn.is_input_pin = bool(re.search(r"Pincap[^:]*:[^\n]*\bIN\b", block))
            pm = re.search(r"Pin Default\s+(0x[0-9a-fA-F]+)", block)
            if pm:
                phex = pm.group(1).lower()
                cn.pin_default_hex = phex
                dec = decode_pin_default(phex)
                cn.connectivity = dec["connectivity"]
                cn.location = dec["location"]
                cn.device = dec["device"]
                cn.conn_type = dec["conn_type"]
                cn.color = dec["color"]
                cn.association = dec["association"]
                cn.sequence = dec["sequence"]
                cn.misc = dec["misc"]
                if dec["is_active"]:
                    cn.verb_hex = build_pin_verbs(nid_dec, phex, has_eapd=cn.has_eapd, address=address)

        nodes.append(cn)
        node_map[nid_dec] = cn

    # Trace Output PathMaps (Pin Complex [OUT] -> Mixer/Selector -> Audio Output [DAC])
    output_paths: List[Dict[str, Any]] = []
    input_paths: List[Dict[str, Any]] = []

    def _trace_to_dac(pin_node: CodecNode) -> List[List[int]]:
        paths: List[List[int]] = []
        preferred = pin_node.active_conn_dec

        def dfs(cur_id: int, trail: List[int], depth: int) -> None:
            if depth > 6:
                return
            cur = node_map.get(cur_id)
            if not cur:
                return
            if cur.widget_type == "Audio Output":
                paths.append(trail)
                return
            conns = list(cur.connections_dec)
            if cur_id == pin_node.nid_dec and preferred in conns:
                conns = [preferred] + [c for c in conns if c != preferred]
            for nxt in conns:
                if nxt not in trail:
                    dfs(nxt, trail + [nxt], depth + 1)

        dfs(pin_node.nid_dec, [pin_node.nid_dec], 0)
        return paths

    # Build reverse graph for Input PathMaps: Audio Input (ADC) -> Mixer/Selector -> Pin Complex [IN]
    def _trace_from_adc(adc_node: CodecNode, target_pin_id: int) -> List[List[int]]:
        paths: List[List[int]] = []

        def dfs(cur_id: int, trail: List[int], depth: int) -> None:
            if depth > 6:
                return
            if cur_id == target_pin_id:
                paths.append(trail)
                return
            cur = node_map.get(cur_id)
            if not cur:
                return
            for nxt in cur.connections_dec:
                if nxt not in trail:
                    dfs(nxt, trail + [nxt], depth + 1)

        dfs(adc_node.nid_dec, [adc_node.nid_dec], 0)
        return paths

    active_pins = [n for n in nodes if n.widget_type == "Pin Complex" and n.verb_hex]
    adcs = [n for n in nodes if n.widget_type == "Audio Input"]

    for pin in active_pins:
        dev_low = pin.device.lower()
        is_out_role = dev_low in ("speaker", "hp out", "line out", "spdif out", "digital out")
        is_in_role = dev_low in ("mic", "line in", "spdif in", "digital in", "aux")
        if is_out_role or (pin.is_output_pin and not is_in_role):
            traced = _trace_to_dac(pin)
            if traced:
                best = traced[0]
                output_paths.append({
                    "role": pin.device,
                    "location": pin.location,
                    "connectivity": pin.connectivity,
                    "pin_hex": pin.nid_hex,
                    "pin_dec": pin.nid_dec,
                    "has_eapd": pin.has_eapd,
                    "path_dec": best,
                    "path_hex": [f"0x{x:02x}" for x in best],
                    "all_paths_dec": traced[:4],
                })
        elif is_in_role or pin.is_input_pin:
            best_in: Optional[List[int]] = None
            all_in: List[List[int]] = []
            for adc in adcs:
                tr = _trace_from_adc(adc, pin.nid_dec)
                for pth in tr:
                    # AppleALC Input PathMap order is ADC -> Mixer/Selector -> Pin
                    all_in.append(pth)
                    if best_in is None:
                        best_in = pth
            if best_in:
                input_paths.append({
                    "role": pin.device,
                    "location": pin.location,
                    "connectivity": pin.connectivity,
                    "pin_hex": pin.nid_hex,
                    "pin_dec": pin.nid_dec,
                    "path_dec": best_in,
                    "path_hex": [f"0x{x:02x}" for x in best_in],
                    "all_paths_dec": all_in[:4],
                })

    # Full PinConfig verb string (all active pins concatenated)
    pin_config_verbs = " ".join(p.verb_hex for p in active_pins if p.verb_hex)

    # Decimal converted dump (replaces 0xNN node IDs with decimal annotations)
    dec_dump = re.sub(
        r"\b(0x[0-9a-fA-F]{2})\b",
        lambda m_x: f"{m_x.group(1)} ({int(m_x.group(1), 16)})",
        raw_text,
    )

    # Troubleshooting alc-verb commands for EAPD & Jack Sense
    alc_verbs: List[Dict[str, str]] = []
    for p in active_pins:
        if p.has_eapd:
            alc_verbs.append({
                "purpose": f"Aktifkan EAPD pada {p.device} ({p.nid_hex} / dec {p.nid_dec})",
                "command": f"alc-verb {p.nid_hex} SET_EAPD_BTLENABLE 0x02",
            })
        if p.connectivity == "Jack":
            alc_verbs.append({
                "purpose": f"Cek Pin Sense (Jack Detect) pada {p.device} ({p.nid_hex})",
                "command": f"alc-verb {p.nid_hex} GET_PIN_SENSE 0x00",
            })

    # Lookup matching alcid list from OpCore's codec_layouts.py
    short_codec = _extract_short_codec_name(codec_name)
    known_layouts = lookup_codec_layouts(short_codec or codec_name)

    svg = render_codec_graph_svg(codec_name, nodes, output_paths, input_paths)

    return {
        "codec_name": codec_name,
        "short_codec": short_codec,
        "address": address,
        "vendor_id_hex": vendor_id_hex,
        "vendor_id_dec": vendor_id_dec,
        "subsystem_id_hex": subsys_id_hex,
        "revision_id_hex": rev_id_hex,
        "node_count": len(nodes),
        "active_pin_count": len(active_pins),
        "nodes": [n.to_dict() for n in nodes],
        "active_pins": [p.to_dict() for p in active_pins],
        "output_paths": output_paths,
        "input_paths": input_paths,
        "pin_config_verbs": pin_config_verbs,
        "alc_verbs": alc_verbs,
        "known_layouts": known_layouts,
        "dec_dump": dec_dump,
        "svg": svg,
    }


def _extract_short_codec_name(codec_name: str) -> str:
    m = re.search(r"\b(ALC\d+[A-Z0-9-]*|CX\d+|CS\d+|IDT\d+|VT\d+|AD\d+|CMI\d+)\b", codec_name, re.I)
    return m.group(1).upper() if m else codec_name.strip()


def _friendly_codec_name(cid_str: str) -> str:
    """Convert codec ID like '10EC-0897' into a human-friendly name like 'Realtek ALC897'."""
    parts = cid_str.upper().split("-")
    if len(parts) != 2:
        return cid_str
    vid, did = parts
    did_clean = did.lstrip("0") or did
    if vid == "10EC":
        return f"Realtek ALC{did_clean}"
    if vid == "14F1":
        return f"Conexant CX{did}"
    if vid == "111D":
        return f"IDT {did}"
    if vid == "1106":
        return f"VIA VT{did}"
    if vid == "1013":
        return f"Cirrus CS{did}"
    if vid == "11D4":
        return f"Analog Devices AD{did}"
    return cid_str


def lookup_codec_layouts(query: str) -> List[Dict[str, Any]]:
    """Search OpCore's `Scripts/datasets/codec_layouts.py` for matching codecs and valid layout IDs."""
    q = (query or "").strip().lower()
    if not q:
        return []
    q_compact = q.replace("-", "").replace(" ", "")
    matches: List[Dict[str, Any]] = []
    data = getattr(codec_layouts, "data", {})
    if isinstance(data, dict):
        for cid, info in data.items():
            cid_str = str(cid)
            if isinstance(info, dict):
                name = str(info.get("name") or _friendly_codec_name(cid_str))
                raw_layouts = info.get("layouts") or []
            else:
                name = _friendly_codec_name(cid_str)
                raw_layouts = info if isinstance(info, list) else []
            layouts = [getattr(x, "id", x) for x in raw_layouts]
            cid_low = cid_str.lower()
            name_low = name.lower()
            if (
                q in cid_low
                or q in name_low
                or q_compact in cid_low.replace("-", "")
                or q_compact in name_low.replace(" ", "")
            ):
                matches.append({"id": cid_str, "name": name, "layouts": layouts})
    return matches[:15]


# ---------------------------------------------------------------------------
# Zero-Dependency SVG Codec Routing Diagram Generator
# ---------------------------------------------------------------------------

def render_codec_graph_svg(
    codec_name: str,
    nodes: Sequence[CodecNode],
    output_paths: Sequence[Dict[str, Any]],
    input_paths: Sequence[Dict[str, Any]],
) -> str:
    """Render a clean, dark-theme compatible SVG schematic of the codec routing graph."""
    dacs = [n for n in nodes if n.widget_type == "Audio Output"]
    adcs = [n for n in nodes if n.widget_type == "Audio Input"]
    mixers = [n for n in nodes if n.widget_type in ("Audio Mixer", "Audio Selector")]
    pins = [n for n in nodes if n.widget_type == "Pin Complex" and n.verb_hex]
    if not pins:
        pins = [n for n in nodes if n.widget_type == "Pin Complex"][:8]

    col_x = {"dac": 40, "mix": 280, "pin": 540}
    left_nodes = dacs + adcs
    max_rows = max(len(left_nodes), len(mixers), len(pins), 1)
    row_h = 66
    svg_h = max(240, 74 + max_rows * row_h)
    svg_w = 820

    pos: Dict[int, Tuple[int, int]] = {}
    rects: List[str] = []

    def _add_box(n: CodecNode, x: int, y: int, w: int, stroke: str, fill: str, subtitle: str) -> None:
        pos[n.nid_dec] = (x + w // 2, y + 24)
        eapd = " • EAPD" if n.has_eapd else ""
        title = xml_escape(f"{n.nid_hex} (dec {n.nid_dec}) {n.widget_type}")
        sub = xml_escape(f"{subtitle}{eapd}")
        rects.append(
            f'<g>'
            f'<rect x="{x}" y="{y}" width="{w}" height="48" rx="8" fill="{fill}" stroke="{stroke}" stroke-width="1.6"/>'
            f'<text x="{x+10}" y="{y+19}" fill="#f1f5f9" font-size="11.5" font-weight="600" font-family="ui-monospace,monospace">{title}</text>'
            f'<text x="{x+10}" y="{y+36}" fill="#cbd5e1" font-size="10.5" font-family="system-ui,sans-serif">{sub}</text>'
            f'</g>'
        )

    for i, n in enumerate(left_nodes):
        is_dac = n.widget_type == "Audio Output"
        _add_box(
            n, col_x["dac"], 56 + i * row_h, 200,
            "#38bdf8" if is_dac else "#fb7185",
            "#0f2940" if is_dac else "#3b1424",
            "DAC (Output)" if is_dac else "ADC (Input)",
        )
    for i, n in enumerate(mixers):
        _add_box(n, col_x["mix"], 56 + i * row_h, 210, "#a78bfa", "#241942", n.widget_type)
    for i, n in enumerate(pins):
        role = f"{n.device} ({n.connectivity})"
        _add_box(n, col_x["pin"], 56 + i * row_h, 240, "#34d399", "#0f3327", role)

    edges: List[str] = []
    drawn: set = set()

    def _draw_chain(chain: Sequence[int], color: str) -> None:
        for a, b in zip(chain, chain[1:]):
            if a in pos and b in pos and (a, b, color) not in drawn:
                drawn.add((a, b, color))
                x1, y1 = pos[a]
                x2, y2 = pos[b]
                mx = (x1 + x2) // 2
                edges.append(
                    f'<path d="M {x1} {y1} C {mx} {y1}, {mx} {y2}, {x2} {y2}" '
                    f'fill="none" stroke="{color}" stroke-width="2.2" stroke-opacity="0.85"/>'
                )

    for op in output_paths:
        _draw_chain(op["path_dec"], "#38bdf8")
    for ip in input_paths:
        _draw_chain(ip["path_dec"], "#fb7185")

    header = xml_escape(f"{codec_name} — Audio Routing Schematic (Blue = Output, Rose = Input)")
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {svg_w} {svg_h}" width="100%" style="background:#0b1220;border-radius:10px;">'
        f'<text x="20" y="30" fill="#e2e8f0" font-size="13" font-weight="700" font-family="system-ui,sans-serif">{header}</text>'
        + "".join(edges)
        + "".join(rects)
        + "</svg>"
    )


# ---------------------------------------------------------------------------
# AppleALC PlatformsXX.xml, layoutXX.xml & PinConfig Generator
# ---------------------------------------------------------------------------

def generate_applealc_custom_files(
    parsed_dump: Dict[str, Any],
    layout_id: int = 99,
) -> Dict[str, str]:
    """Generate Platforms<ID>.xml, layout<ID>.xml, and PinConfig plist snippet from a parsed dump."""
    codec_name = parsed_dump.get("codec_name", "Custom Codec")
    codec_id_dec = int(parsed_dump.get("vendor_id_dec") or 0)
    layout_id = max(1, min(999, int(layout_id)))

    # 1. Build PathMaps XML for Platforms<ID>.xml
    pathmap_entries: List[str] = []

    # Group Outputs (Speaker + HP Out / Line Out)
    out_items: List[str] = []
    for op in parsed_dump.get("output_paths", []):
        nodes_xml = "\n".join(
            f"                                        <dict><key>NodeID</key><integer>{nid}</integer></dict>"
            for nid in op["path_dec"]
        )
        out_items.append(
            f"                                    <!-- {xml_escape(op['role'])} ({op['pin_hex']} -> dec {op['pin_dec']}) -->\n"
            f"                                    <array>\n{nodes_xml}\n                                    </array>"
        )
    if out_items:
        pathmap_entries.append(
            "                            <array>\n"
            + "\n".join(out_items)
            + "\n                            </array>"
        )

    # Group Inputs (Mic / Line In)
    in_items: List[str] = []
    for ip in parsed_dump.get("input_paths", []):
        nodes_xml = "\n".join(
            f"                                        <dict><key>NodeID</key><integer>{nid}</integer></dict>"
            for nid in ip["path_dec"]
        )
        in_items.append(
            f"                                    <!-- {xml_escape(ip['role'])} ({ip['pin_hex']} -> dec {ip['pin_dec']}) -->\n"
            f"                                    <array>\n{nodes_xml}\n                                    </array>"
        )
    if in_items:
        pathmap_entries.append(
            "                            <array>\n"
            + "\n".join(in_items)
            + "\n                            </array>"
        )

    platforms_xml = f"""<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>CommonPeripheralDSP</key>
    <array/>
    <key>PathMaps</key>
    <array>
        <dict>
            <key>PathMap</key>
            <array>
                <array>
{chr(10).join(pathmap_entries)}
                </array>
            </array>
            <key>PathMapID</key>
            <integer>{layout_id}</integer>
        </dict>
    </array>
</dict>
</plist>
"""

    # 2. Build layout<ID>.xml
    out_roles = [op["role"] for op in parsed_dump.get("output_paths", [])]
    in_roles = [ip["role"] for ip in parsed_dump.get("input_paths", [])]
    has_spkr = any("speaker" in r.lower() for r in out_roles)
    has_hp = any("hp" in r.lower() for r in out_roles)
    has_mic = any("mic" in r.lower() for r in in_roles)

    out_keys = []
    if has_spkr:
        out_keys.append("                    <string>IntSpeaker</string>")
    if has_hp:
        out_keys.append("                    <string>Headphones</string>")
    if not out_keys:
        out_keys.append("                    <string>LineOut</string>")

    in_keys = ["                    <string>Mic</string>"] if has_mic else []

    layout_xml = f"""<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>LayoutID</key>
    <integer>{layout_id}</integer>
    <key>PathMapRef</key>
    <array>
        <dict>
            <key>CodecID</key>
            <array>
                <integer>{codec_id_dec}</integer>
            </array>
            <key>Inputs</key>
            <array>
{chr(10).join(in_keys)}
            </array>
            <key>Outputs</key>
            <array>
{chr(10).join(out_keys)}
            </array>
            <key>PathMapID</key>
            <integer>{layout_id}</integer>
        </dict>
    </array>
</dict>
</plist>
"""

    # 3. PinConfig plist entry (for PinConfigs.kext/Contents/Info.plist)
    verbs_raw = re.sub(r"\s+", "", parsed_dump.get("pin_config_verbs", ""))
    try:
        verbs_bytes = bytes.fromhex(verbs_raw) if verbs_raw and len(verbs_raw) % 2 == 0 else b""
    except ValueError:
        verbs_bytes = b""
    pinconfig_dict = {
        "CodecID": codec_id_dec,
        "Comment": f"{codec_name} Custom Layout {layout_id} (OpCore XHUB Studio)",
        "ConfigData": verbs_bytes,
        "FuncGroup": 1,
        "LayoutID": layout_id,
    }
    pinconfig_plist = plistlib.dumps(pinconfig_dict, fmt=plistlib.FMT_XML).decode("utf-8")

    return {
        "layout_id": str(layout_id),
        "platforms_filename": f"Platforms{layout_id}.xml",
        "layout_filename": f"layout{layout_id}.xml",
        "platforms_xml": platforms_xml,
        "layout_xml": layout_xml,
        "pinconfig_plist": pinconfig_plist,
    }


# ---------------------------------------------------------------------------
# AppleALC Slim Builder Engine (5T33Z0 AppleALC_Slim_Builder parity)
# ---------------------------------------------------------------------------

class AppleALCStudio:
    """Stateful manager for Codec Dump Analyzer, Custom Layout-ID Generator, and AppleALC Slim Builder."""

    def __init__(self, root_dir: Path):
        self.root_dir = Path(root_dir)
        self.saved_dir = self.root_dir / "Saved"
        self.result_dir = self.root_dir / "Results"
        self.default_src_dir = self.saved_dir / "AppleALC-src"

        self.parsed_dump: Optional[Dict[str, Any]] = None
        self.dump_source_label: str = ""
        self.custom_layout_id: int = 99
        self.generated_files: Optional[Dict[str, str]] = None
        self.last_export_dir: str = ""

        # Slim Builder state
        self.source_dir: str = str(self.default_src_dir) if (self.default_src_dir / "Resources").is_dir() else ""
        self.available_codecs: List[Dict[str, Any]] = []
        self.last_slim_build: Optional[Dict[str, Any]] = None

    def get_state(self) -> Dict[str, Any]:
        return {
            "platform": sys.platform,
            "xcodebuild_available": bool(sys.platform == "darwin" and shutil.which("xcodebuild")),
            "git_available": bool(shutil.which("git")),
            "dump_source_label": self.dump_source_label,
            "parsed_dump": self.parsed_dump,
            "custom_layout_id": self.custom_layout_id,
            "generated_files": self.generated_files,
            "last_export_dir": self.last_export_dir,
            "source_dir": self.source_dir,
            "available_codecs": self.available_codecs,
            "last_slim_build": self.last_slim_build,
            "alt_audio_kexts": ALT_AUDIO_KEXTS,
        }

    def parse_dump(self, raw_text: Optional[str] = None, file_path: Optional[str] = None, use_sample: bool = False) -> Dict[str, Any]:
        if use_sample:
            text = SAMPLE_ALC256_DUMP
            self.dump_source_label = "Sample: Realtek ALC256 (Built-in)"
        elif file_path:
            p = Path(file_path.strip().strip('"').strip("'")).expanduser().resolve()
            if not p.is_file():
                raise ValueError(f"Codec dump file not found: {file_path}")
            text = p.read_text(encoding="utf-8", errors="replace")
            self.dump_source_label = p.name
        elif raw_text:
            text = raw_text
            self.dump_source_label = "Pasted Codec Dump"
        else:
            raise ValueError("Provide a codec_dump.txt file path, pasted text, or use_sample=True.")

        self.parsed_dump = parse_codec_dump(text)
        self.generated_files = generate_applealc_custom_files(self.parsed_dump, layout_id=self.custom_layout_id)
        return self.get_state()

    def export_custom_files(self, layout_id: int = 99, output_dir: Optional[str] = None) -> Dict[str, Any]:
        if not self.parsed_dump:
            raise ValueError("Parse a codec_dump.txt first before exporting custom Layout-ID files.")
        self.custom_layout_id = max(1, min(999, int(layout_id)))
        self.generated_files = generate_applealc_custom_files(self.parsed_dump, layout_id=self.custom_layout_id)

        short = re.sub(r"[^A-Za-z0-9_-]", "", self.parsed_dump.get("short_codec") or "CustomCodec")
        out_dir = Path(output_dir) if output_dir else (self.result_dir / "AppleALC_Custom" / f"{short}_layout{self.custom_layout_id}")
        out_dir.mkdir(parents=True, exist_ok=True)

        (out_dir / self.generated_files["platforms_filename"]).write_text(self.generated_files["platforms_xml"], encoding="utf-8")
        (out_dir / self.generated_files["layout_filename"]).write_text(self.generated_files["layout_xml"], encoding="utf-8")
        (out_dir / "PinConfig_entry.plist").write_text(self.generated_files["pinconfig_plist"], encoding="utf-8")
        (out_dir / "codec_dump_dec.txt").write_text(self.parsed_dump["dec_dump"], encoding="utf-8")
        (out_dir / "codec_graph.svg").write_text(self.parsed_dump["svg"], encoding="utf-8")

        self.last_export_dir = str(out_dir)
        return {
            "output_dir": str(out_dir),
            "files": [
                self.generated_files["platforms_filename"],
                self.generated_files["layout_filename"],
                "PinConfig_entry.plist",
                "codec_dump_dec.txt",
                "codec_graph.svg",
            ],
            "state": self.get_state(),
        }

    # --- AppleALC Slim Builder ---

    def clone_applealc_source(self, target_dir: Optional[str] = None) -> Dict[str, Any]:
        if not shutil.which("git"):
            raise RuntimeError("git is required to clone acidanthera/AppleALC.")
        dest = Path(target_dir) if target_dir else self.default_src_dir
        dest.parent.mkdir(parents=True, exist_ok=True)
        if (dest / ".git").is_dir():
            proc = subprocess.run(["git", "-C", str(dest), "pull", "--ff-only"], capture_output=True, text=True, timeout=180)
        else:
            if dest.exists():
                shutil.rmtree(dest)
            proc = subprocess.run(
                ["git", "clone", "--depth", "1", "https://github.com/acidanthera/AppleALC.git", str(dest)],
                capture_output=True,
                text=True,
                timeout=300,
            )
        if proc.returncode != 0:
            raise RuntimeError(f"git clone/pull failed: {proc.stderr.strip() or proc.stdout.strip()}")
        return self.scan_applealc_source(str(dest))

    def scan_applealc_source(self, source_dir: str) -> Dict[str, Any]:
        src = Path(source_dir.strip().strip('"').strip("'")).expanduser().resolve()
        res_dir = src / "Resources"
        if not res_dir.is_dir():
            raise ValueError(f"Invalid AppleALC source folder (missing Resources/): {src}")

        codecs: List[Dict[str, Any]] = []
        for entry in sorted(res_dir.iterdir(), key=lambda p: p.name.lower()):
            if not entry.is_dir() or entry.name in ("PinConfigs.kext",):
                continue
            info_p = entry / "Info.plist"
            if not info_p.is_file():
                continue
            try:
                with info_p.open("rb") as f:
                    info = plistlib.load(f)
            except Exception:
                continue
            vendor = str(info.get("Vendor") or "")
            codec_id = info.get("CodecID")
            files_sec = info.get("Files") or {}
            layouts_raw = files_sec.get("Layouts") or []
            platforms_raw = files_sec.get("Platforms") or []
            plat_comments = {int(p["Id"]): str(p.get("Comment") or "") for p in platforms_raw if "Id" in p}
            layouts: List[Dict[str, Any]] = []
            seen_ids: set = set()
            for lay in layouts_raw:
                if "Id" not in lay:
                    continue
                lid = int(lay["Id"])
                if lid in seen_ids:
                    continue
                seen_ids.add(lid)
                comment = str(lay.get("Comment") or plat_comments.get(lid) or "No description")
                layouts.append({"id": lid, "comment": comment, "path": str(lay.get("Path") or "")})
            layouts.sort(key=lambda x: x["id"])
            if layouts:
                codecs.append({
                    "name": entry.name,
                    "vendor": vendor,
                    "codec_id": codec_id,
                    "layout_count": len(layouts),
                    "layouts": layouts,
                })

        self.source_dir = str(src)
        self.available_codecs = codecs
        return self.get_state()

    def build_slim_applealc(
        self,
        codec_name: str,
        layout_id: int,
        source_dir: Optional[str] = None,
        dry_run: bool = False,
    ) -> Dict[str, Any]:
        """
        Prune an isolated copy of AppleALC source down to ONE codec + ONE layout_id
        (matching 5T33Z0/AppleALC_Slim_Builder) and compile with xcodebuild on macOS.
        """
        src = Path(source_dir or self.source_dir).expanduser().resolve()
        if not (src / "Resources" / codec_name / "Info.plist").is_file():
            raise ValueError(f"Codec '{codec_name}' not found in {src / 'Resources'}")
        layout_id = int(layout_id)

        if not dry_run and (sys.platform != "darwin" or not shutil.which("xcodebuild")):
            raise RuntimeError("Building slim AppleALC.kext requires macOS with Xcode (`xcodebuild`).")

        with tempfile.TemporaryDirectory(prefix="applealc_slim_") as tmp:
            work = Path(tmp) / "AppleALC"
            shutil.copytree(src, work, ignore=shutil.ignore_patterns(".git", "build", "Builds"))

            res_dir = work / "Resources"
            # 1. Remove all other codec directories (keep selected codec + PinConfigs.kext + non-dir files)
            removed_codecs = 0
            for entry in list(res_dir.iterdir()):
                if entry.is_dir() and entry.name not in (codec_name, "PinConfigs.kext"):
                    shutil.rmtree(entry)
                    removed_codecs += 1

            # 2. Prune selected codec's Info.plist and unused layout*/Platforms* files
            codec_dir = res_dir / codec_name
            info_p = codec_dir / "Info.plist"
            with info_p.open("rb") as f:
                cinfo = plistlib.load(f)
            codec_id = cinfo.get("CodecID")
            files_sec = cinfo.get("Files") or {}
            kept_files: set = {"Info.plist"}
            for key in ("Layouts", "Platforms"):
                arr = files_sec.get(key) or []
                kept = [x for x in arr if int(x.get("Id", -1)) == layout_id]
                files_sec[key] = kept
                for x in kept:
                    if x.get("Path"):
                        kept_files.add(str(x["Path"]))
            cinfo["Files"] = files_sec
            with info_p.open("wb") as f:
                plistlib.dump(cinfo, f)

            for fitem in list(codec_dir.iterdir()):
                if fitem.is_file() and fitem.name not in kept_files:
                    fitem.unlink()

            # 3. Prune PinConfigs.kext/Contents/Info.plist to only matching CodecID + LayoutID
            pin_info = res_dir / "PinConfigs.kext" / "Contents" / "Info.plist"
            pruned_pins = 0
            kept_pins = 0
            if pin_info.is_file():
                with pin_info.open("rb") as f:
                    pinfo = plistlib.load(f)
                hdac = (
                    pinfo.get("IOKitPersonalities", {})
                    .get("as.vit9696.AppleALC", {})
                    .get("HDAConfigDefault")
                )
                if isinstance(hdac, list):
                    before = len(hdac)
                    filtered = [
                        e for e in hdac
                        if e.get("CodecID") == codec_id and int(e.get("LayoutID", -1)) == layout_id
                    ]
                    pinfo["IOKitPersonalities"]["as.vit9696.AppleALC"]["HDAConfigDefault"] = filtered
                    kept_pins = len(filtered)
                    pruned_pins = before - kept_pins
                    with pin_info.open("wb") as f:
                        plistlib.dump(pinfo, f)

            if dry_run:
                res = {
                    "ok": True,
                    "dry_run": True,
                    "codec": codec_name,
                    "codec_id": codec_id,
                    "layout_id": layout_id,
                    "removed_codecs": removed_codecs,
                    "kept_pins": kept_pins,
                    "pruned_pins": pruned_pins,
                }
                self.last_slim_build = res
                return res

            # 4. Ensure MacKernelSDK & Lilu.kext (Debug) exist in workdir
            self._ensure_build_deps(work)

            # 5. Compile Release kext with xcodebuild
            build_dir = work / "build"
            proc = subprocess.run(
                [
                    "xcodebuild",
                    "-configuration", "Release",
                    f"SYMROOT={build_dir}",
                    "CODE_SIGN_IDENTITY=",
                    "CODE_SIGNING_REQUIRED=NO",
                ],
                cwd=str(work),
                capture_output=True,
                text=True,
                timeout=300,
            )
            built_kext = build_dir / "Release" / "AppleALC.kext"
            if proc.returncode != 0 or not built_kext.is_dir():
                tail = (proc.stderr or proc.stdout or "")[-1200:]
                raise RuntimeError(f"xcodebuild failed (exit {proc.returncode}):\n{tail}")

            out_root = self.result_dir / "AppleALC_Slim"
            out_root.mkdir(parents=True, exist_ok=True)
            out_kext = out_root / f"AppleALC-{codec_name}-layout{layout_id}.kext"
            if out_kext.exists():
                shutil.rmtree(out_kext)
            shutil.copytree(built_kext, out_kext)

            res = {
                "ok": True,
                "dry_run": False,
                "codec": codec_name,
                "codec_id": codec_id,
                "layout_id": layout_id,
                "removed_codecs": removed_codecs,
                "kept_pins": kept_pins,
                "pruned_pins": pruned_pins,
                "output_kext": str(out_kext),
            }
            self.last_slim_build = res
            return res

    def _ensure_build_deps(self, work: Path) -> None:
        sdk_dir = work / "MacKernelSDK"
        if not sdk_dir.is_dir():
            subprocess.run(
                ["git", "clone", "--depth", "1", "https://github.com/acidanthera/MacKernelSDK.git", str(sdk_dir)],
                check=True,
                capture_output=True,
                timeout=180,
            )
        lilu_dir = work / "Lilu.kext"
        if not lilu_dir.is_dir():
            req = urllib.request.Request(
                "https://api.github.com/repos/acidanthera/Lilu/releases/latest",
                headers={"User-Agent": "OpCore-XHUB"},
            )
            with urllib.request.urlopen(req, timeout=20) as r:
                rel = json.loads(r.read().decode("utf-8"))
            dl_url = next(
                (a["browser_download_url"] for a in rel.get("assets", []) if "DEBUG" in a["name"].upper() and a["name"].endswith(".zip")),
                None,
            )
            if not dl_url:
                raise RuntimeError("Could not find Lilu DEBUG release zip on GitHub.")
            zpath = work / "Lilu-DEBUG.zip"
            urllib.request.urlretrieve(dl_url, str(zpath))
            with zipfile.ZipFile(zpath, "r") as zf:
                zf.extractall(work / "_lilu_tmp")
            found = next((work / "_lilu_tmp").rglob("Lilu.kext"), None)
            if not found:
                raise RuntimeError("Lilu.kext not found inside downloaded release archive.")
            shutil.copytree(found, lilu_dir)
            shutil.rmtree(work / "_lilu_tmp", ignore_errors=True)
            zpath.unlink(missing_ok=True)
