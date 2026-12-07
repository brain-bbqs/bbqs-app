#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.10"
# dependencies = [
#     "qrcode[pil]",
#     "pillow",
#     "pyzbar",
# ]
# ///
#
# pyzbar needs the zbar system library (Debian/Ubuntu: apt install libzbar0; macOS: brew install
# zbar), which uv cannot install. Without it the QR code is still written, but not read back.


import argparse
import logging
import re
import sys

import qrcode
from PIL import Image
from qrcode.image.styledpil import StyledPilImage
from qrcode.image.styles.moduledrawers.pil import GappedSquareModuleDrawer

# Create a dedicated logger
lgr = logging.getLogger(__name__)


def sanitize_filename(filename):
    sanitized = re.sub(r"[^\w]", "_", filename)
    return sanitized


def validate_compression_qualities(qualities):
    valid_qualities = {"L", "M", "Q", "H"}
    if not all(q in valid_qualities for q in qualities):
        raise ValueError(
            "Invalid compression qualities specified. "
            f"Use any combination of: {', '.join(valid_qualities)}."
        )
    return qualities


def load_decoder():
    """pyzbar's decode, or None when the zbar system library is missing."""
    try:
        from pyzbar.pyzbar import decode
    except ImportError as e:
        lgr.warning(
            f"Cannot read QR codes back ({e}). Install zbar "
            "(apt install libzbar0, or brew install zbar) to check them."
        )
        return None
    return decode


def make_qr(text, quality, output_image, kws):
    qr = qrcode.QRCode(
        error_correction=getattr(qrcode.constants, f"ERROR_CORRECT_{quality}")
    )
    qr.add_data(text)
    img = qr.make_image(
        image_factory=StyledPilImage,
        module_drawer=GappedSquareModuleDrawer(),
        **kws,
    )
    img.save(output_image)
    lgr.debug(f"Saved QR code image to: {output_image}")


def main(text, input_image, output_image, compression_qualities):
    lgr.debug(f"Processing text: {text}")
    kws = {}

    if input_image:
        lgr.debug(f"Embedding image: {input_image}")
        kws["embeded_image_path"] = input_image
        # qrcode raises ValueError for any other level when an image is embedded.
        if compression_qualities != "H":
            lgr.info("An embedded image needs error correction H; using H only.")
            compression_qualities = "H"

    decode = load_decoder()
    if decode is None:
        quality = max(compression_qualities, key="LMQH".index)
        make_qr(text, quality, output_image, kws)
        lgr.warning(
            f"Wrote {output_image} with error correction {quality} without "
            "checking that it reads back."
        )
        return

    for q in compression_qualities:
        make_qr(text, q, output_image, kws)

        decoded = decode(Image.open(output_image))

        if len(decoded) != 1:
            lgr.debug(f"With error correction {q} got {len(decoded)} results.")
            continue

        decoded_data = decoded[0]
        lgr.debug(f"Error correction {q} - quality: {decoded_data.quality}")

        if decoded_data.quality < 0.5:
            lgr.warning(
                f"With error correction {q} "
                f"got too low quality {decoded_data.quality}."
            )
            continue

        text_decoded = decoded_data.data.decode()
        if text_decoded != text:
            lgr.warning(
                f"With error correction {q} decoded text does not match: "
                f"{text_decoded!r} instead of {text!r}"
            )
            continue

        lgr.info(
            f"Successfully decoded text: {text_decoded!r} "
            f"encoded with compress quality {q}. File {output_image}"
        )
        break
    else:
        lgr.error(
            "Neither of error correction levels was good enough. "
            f"File {output_image} might be unreadable."
        )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description="Generate and decode QR codes."
    )
    parser.add_argument("text", help="Text to encode in the QR code.")
    parser.add_argument(
        "-i", "--input-image", help="Path to the input image (optional)."
    )
    parser.add_argument(
        "-o", "--output-image", help="Path to the output image (optional)."
    )
    parser.add_argument(
        "-c",
        "--compression-qualities",
        default="LMQH",
        help=(
            "Compression qualities (default: LMQH). "
            "Choose any combination of L, M, Q, H."
        ),
    )
    parser.add_argument(
        "-l",
        "--log-level",
        default="INFO",
        help="Set the logging level (DEBUG, INFO, WARNING, ERROR, CRITICAL).",
    )

    args = parser.parse_args()

    # Setup logging
    logging.basicConfig(
        level=args.log_level.upper(),
        format="%(asctime)s - %(levelname)s - %(message)s",
    )

    # Validate compression qualities
    try:
        compression_qualities = validate_compression_qualities(
            args.compression_qualities
        )
    except ValueError as e:
        lgr.error(e)
        sys.exit(1)

    # Sanitize output filename
    output_filename = (
        args.output_image or f"{sanitize_filename(args.text)}.png"
    )

    main(args.text, args.input_image, output_filename, compression_qualities)
