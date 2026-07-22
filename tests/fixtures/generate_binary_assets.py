# -*- coding: utf-8 -*-
"""Generate binary asset fixtures for tests: PNG image, MP4 video, and PDF document."""

from pathlib import Path
from PIL import Image
import pypdf

ASSETS_DIR = Path(__file__).parent / "site" / "assets"


def generate_logo_png(dest_path: Path = ASSETS_DIR / "logo.png") -> Path:
    """Generate a real, minimal valid 10x10 PNG image."""
    dest_path.parent.mkdir(parents=True, exist_ok=True)
    img = Image.new("RGB", (10, 10), color=(0, 128, 255))
    img.save(dest_path, format="PNG")
    return dest_path


def generate_doc_pdf(dest_path: Path = ASSETS_DIR / "doc.pdf") -> Path:
    """Generate a real, minimal valid 1-page PDF document with metadata."""
    dest_path.parent.mkdir(parents=True, exist_ok=True)
    writer = pypdf.PdfWriter()
    writer.add_blank_page(width=612, height=792)
    writer.add_metadata({
        "/Title": "Synthetic Test Document",
        "/Author": "Test Harness",
    })
    with open(dest_path, "wb") as f:
        writer.write(f)
    return dest_path


def generate_intro_mp4(dest_path: Path = ASSETS_DIR / "intro.mp4") -> Path:
    """Generate a real, minimal valid MP4 binary video container file.

    Contains ftyp atom and moov atom with mvhd (timescale=1000, duration=5000 => 5s).
    """
    dest_path.parent.mkdir(parents=True, exist_ok=True)

    # ftyp box (32 bytes)
    ftyp = (
        b"\x00\x00\x00\x20"  # length = 32
        b"ftyp"              # box type
        b"isom"              # major brand
        b"\x00\x00\x02\x00"  # minor version
        b"isomiso2avc1mp41"  # compatible brands
    )

    # mvhd box payload (100 bytes)
    mvhd_payload = (
        b"\x00\x00\x00\x00"  # version (1) + flags (3)
        b"\x00\x00\x00\x00"  # creation_time
        b"\x00\x00\x00\x00"  # modification_time
        b"\x00\x00\x03\xe8"  # timescale = 1000
        b"\x00\x00\x13\x88"  # duration = 5000 (5.0 seconds)
        b"\x00\x01\x00\x00"  # preferred rate = 1.0
        b"\x01\x00"          # preferred volume = 1.0
        b"\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00"  # reserved (10 bytes)
        # matrix structure (36 bytes)
        b"\x00\x01\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00"
        b"\x00\x01\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00"
        b"\x40\x00\x00\x00"
        b"\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00"
        b"\x00\x00\x00\x00\x00\x00\x00\x00"  # pre_defined (24 bytes)
        b"\x00\x00\x00\x01"  # next_track_id = 1
    )

    # mvhd box header (8 bytes): length = 108 (0x6c), type = mvhd
    mvhd_box = b"\x00\x00\x00\x6c" + b"mvhd" + mvhd_payload

    # moov box header (8 bytes): length = 116 (0x74), type = moov
    moov_box = b"\x00\x00\x00\x74" + b"moov" + mvhd_box

    mp4_bytes = ftyp + moov_box
    dest_path.write_bytes(mp4_bytes)
    return dest_path


def generate_all_assets() -> None:
    generate_logo_png()
    generate_doc_pdf()
    generate_intro_mp4()


if __name__ == "__main__":
    generate_all_assets()
    print("All binary assets successfully generated.")
