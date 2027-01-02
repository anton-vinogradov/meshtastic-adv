#!/usr/bin/env python3
"""Stage an already-published release for WebBurner and verify both catalogs."""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import http.client
import io
import json
import math
import os
import re
import struct
import sys
import tempfile
import time
import zlib
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urljoin, urlparse
from urllib.request import HTTPRedirectHandler, Request, build_opener


WEBBURNER_FID = "1897200000000001593"
LEGACY_M5BURNER_FID = "78f98d6ec06fe700fa9edced6434a3f0"
EXPECTED_AUTHOR = "randoom"
EXPECTED_LAUNCHERHUB_CATEGORY = "cardputer-adv"
EXPECTED_GITHUB_URL = "https://github.com/anton-vinogradov/meshtastic-adv"
EXPECTED_REPOSITORY = "anton-vinogradov/meshtastic-adv"
MERGED_ASSET_NAME = "meshtastic-adv-cardputer-adv-merged.bin"
LAUNCHERHUB_LIST_URL = "https://api.launcherhub.net/giveMeTheList"
REDIRECT_STATUS_CODES = (301, 302, 303, 307, 308)
FONT_OFFSET = 0x340000
FONT_MAGICS = (b"AUF1", b"AUF2")
ESP_IMAGE_MAGIC = 0xE9
COVER_DIMENSIONS = (1000, 1000)
MAX_COVER_BYTES = 2_000_000
MAX_BINARY_BYTES = 16 * 1024 * 1024
MAX_JSON_BYTES = 32 * 1024 * 1024
EVIDENCE_SCHEMA_VERSION = 1
DEFAULT_MAX_WEBBURNER_AGE_SECONDS = 24 * 3600.0
WEBBURNER_VERIFICATION_SOURCE = "manual_browser_download_receipt"

STABLE_VERSION_RE = re.compile(r"^(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)$")
REPOSITORY_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
UTC_TIMESTAMP_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")
PUBLISHED_DATE_RE = re.compile(r"^(\d{4})-(\d{1,2})-(\d{1,2})$")
PUBLISHED_DATETIME_RE = re.compile(
    r"^\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?(?:Z|z|[+-]\d{2}:\d{2})$"
)
OUR_NAME_PREFIX_RE = re.compile(
    r"^meshtastic(?:[\s_\u2013\u2014-]+)adv(?:\b|$)",
    re.IGNORECASE,
)

ALLOWED_GITHUB_API_HOSTS = ("api.github.com",)
ALLOWED_GITHUB_DOWNLOAD_HOSTS = (
    "github.com",
    "objects.githubusercontent.com",
    "release-assets.githubusercontent.com",
)
ALLOWED_LAUNCHERHUB_API_HOSTS = ("api.launcherhub.net",)
ALLOWED_LAUNCHERHUB_BINARY_HOSTS = (
    "m5burner.oss-cn-shenzhen.aliyuncs.com",
    "m5burner-cdn.m5stack.com",
)
ALLOWED_LAUNCHERHUB_COVER_HOSTS = (
    "m5burner-cdn.m5stack.com",
    "m5burner.oss-cn-shenzhen.aliyuncs.com",
)


class CatalogVerificationError(RuntimeError):
    """Raised when any release or catalog postcondition fails."""


class _NoRedirectHandler(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


_NO_REDIRECT_OPENER = build_opener(_NoRedirectHandler)


def parse_stable_version(value: str) -> tuple[int, int, int]:
    match = STABLE_VERSION_RE.fullmatch(str(value))
    if not match:
        raise CatalogVerificationError(f"invalid stable version: {value!r}")
    return tuple(map(int, match.groups()))


def parse_stable_tag(tag: str) -> str:
    if not isinstance(tag, str) or not tag.startswith("v"):
        raise CatalogVerificationError(f"release tag must start with 'v': {tag!r}")
    version = tag[1:]
    parse_stable_version(version)
    return version


def normalize_sha256(value: str, label: str = "SHA-256") -> str:
    normalized = str(value).strip().lower()
    if not SHA256_RE.fullmatch(normalized):
        raise CatalogVerificationError(f"invalid {label} digest: {value!r}")
    return normalized


def normalize_listing_body(value: str) -> str:
    return value.replace("\r\n", "\n").replace("\r", "\n").rstrip("\n")


def _ensure_distinct_files(
    first: Path,
    second: Path,
    first_label: str,
    second_label: str,
) -> None:
    try:
        same = os.path.samefile(first, second)
    except OSError as error:
        raise CatalogVerificationError(
            f"cannot compare {first_label} and {second_label}: {error}"
        ) from error
    if same:
        raise CatalogVerificationError(
            f"{first_label} must be a separate file, not the same file as {second_label}"
        )


def _parse_receipt_timestamp(raw_value: object) -> datetime:
    if not isinstance(raw_value, str) or not UTC_TIMESTAMP_RE.fullmatch(raw_value):
        raise CatalogVerificationError(
            f"WebBurner evidence verified_at_utc is missing or invalid: {raw_value!r}"
        )
    try:
        return datetime.strptime(raw_value, "%Y-%m-%dT%H:%M:%SZ").replace(
            tzinfo=timezone.utc
        )
    except ValueError as error:
        raise CatalogVerificationError(
            f"WebBurner evidence verified_at_utc is invalid: {raw_value!r}"
        ) from error


def _parse_published_timestamp(raw_value: object) -> float | None:
    if not isinstance(raw_value, str):
        return None
    text = raw_value.strip()
    if not text:
        return None
    try:
        date_match = PUBLISHED_DATE_RE.fullmatch(text)
        if date_match:
            year, month, day = map(int, date_match.groups())
            return datetime(year, month, day, tzinfo=timezone.utc).timestamp()
        if not PUBLISHED_DATETIME_RE.fullmatch(text):
            return None
        normalized = text[:-1] + "+00:00" if text.endswith(("Z", "z")) else text
        return datetime.fromisoformat(normalized).timestamp()
    except ValueError:
        return None


def parse_listing_copy(path: Path) -> tuple[str, str]:
    text = path.read_text(encoding="utf-8")
    if "\r" in text or text.count("\n---\n") != 1:
        raise CatalogVerificationError(
            "listing copy must contain exactly one LF-only --- separator"
        )
    preface, body = text.split("\n---\n")
    first = preface.splitlines()[0] if preface else ""
    if not first.startswith("Title: ") or not first[7:].strip():
        raise CatalogVerificationError("listing copy must start with a non-empty Title: line")
    body = body.rstrip("\n")
    if not body:
        raise CatalogVerificationError("listing copy body is empty")
    return first[7:], body


def validate_cover_png_header(payload: bytes, label: str) -> None:
    if len(payload) > MAX_COVER_BYTES:
        raise CatalogVerificationError(f"{label} exceeds {MAX_COVER_BYTES} bytes")
    header = payload[:24]
    if len(header) != 24 or header[:8] != b"\x89PNG\r\n\x1a\n" or header[12:16] != b"IHDR":
        raise CatalogVerificationError(f"{label} is not a PNG image")
    if struct.unpack(">II", header[16:24]) != COVER_DIMENSIONS:
        raise CatalogVerificationError(f"{label} must be exactly 1000x1000")


def _decode_png_rgba_stdlib(payload: bytes, label: str) -> bytes:
    validate_cover_png_header(payload, label)
    offset = 8
    total = len(payload)
    bpp = 0
    idat_parts: list[bytes] = []
    saw_ihdr = False
    saw_iend = False

    while offset < total:
        if offset + 8 > total:
            raise CatalogVerificationError(f"{label} has a truncated PNG chunk header")
        length, chunk_type = struct.unpack(">I4s", payload[offset : offset + 8])
        offset += 8
        if offset + length + 4 > total:
            raise CatalogVerificationError(f"{label} has a truncated PNG chunk body")
        chunk_data = payload[offset : offset + length]
        expected_crc = struct.unpack(">I", payload[offset + length : offset + length + 4])[0]
        offset += length + 4
        actual_crc = zlib.crc32(chunk_type + chunk_data) & 0xFFFFFFFF
        if actual_crc != expected_crc:
            raise CatalogVerificationError(f"{label} has an invalid PNG chunk CRC")

        if not saw_ihdr and chunk_type != b"IHDR":
            raise CatalogVerificationError(f"{label} PNG must start with IHDR")
        if chunk_type == b"IHDR":
            if saw_ihdr or length != 13:
                raise CatalogVerificationError(f"{label} has an invalid IHDR chunk")
            saw_ihdr = True
            width, height, bit_depth, color_type, comp, filt, interlace = struct.unpack(
                ">IIBBBBB", chunk_data
            )
            if (width, height) != COVER_DIMENSIONS:
                raise CatalogVerificationError(f"{label} must be exactly 1000x1000")
            if comp != 0 or filt != 0 or interlace != 0 or bit_depth != 8 or color_type not in (2, 6):
                raise CatalogVerificationError(
                    f"Pillow is required to decode PNG mode bit_depth={bit_depth} "
                    f"color_type={color_type} interlace={interlace}"
                )
            bpp = 3 if color_type == 2 else 4
        elif chunk_type == b"acTL":
            raise CatalogVerificationError(f"{label} is not a single-frame PNG")
        elif chunk_type == b"tRNS":
            raise CatalogVerificationError(
                f"Pillow is required to decode PNG color-key transparency in {label}"
            )
        elif chunk_type == b"IDAT":
            idat_parts.append(chunk_data)
        elif chunk_type == b"IEND":
            if length != 0 or offset != total:
                raise CatalogVerificationError(f"{label} has invalid trailing data at IEND")
            saw_iend = True
            break

    if not saw_ihdr or not saw_iend or not idat_parts:
        raise CatalogVerificationError(f"{label} is an incomplete PNG image")

    width, height = COVER_DIMENSIONS
    stride = width * bpp
    expected_raw_len = height * (1 + stride)
    decomp = zlib.decompressobj()
    try:
        raw = decomp.decompress(b"".join(idat_parts), expected_raw_len + 1)
        if not decomp.unconsumed_tail:
            raw += decomp.flush()
    except zlib.error as error:
        raise CatalogVerificationError(f"{label} PNG stream cannot be decompressed") from error
    if (
        len(raw) != expected_raw_len
        or decomp.unconsumed_tail
        or decomp.unused_data
        or not decomp.eof
    ):
        raise CatalogVerificationError(f"{label} PNG uncompressed stream length is invalid")

    rgba = bytearray(width * height * 4)
    prev_row = bytearray(stride)
    cur_row = bytearray(stride)
    pos = 0
    out_pos = 0

    for _row in range(height):
        filt_type = raw[pos]
        pos += 1
        row_slice = raw[pos : pos + stride]
        pos += stride

        if filt_type == 0:
            cur_row[:] = row_slice
        elif filt_type == 1:
            for idx in range(stride):
                left = cur_row[idx - bpp] if idx >= bpp else 0
                cur_row[idx] = (row_slice[idx] + left) & 0xFF
        elif filt_type == 2:
            for idx in range(stride):
                cur_row[idx] = (row_slice[idx] + prev_row[idx]) & 0xFF
        elif filt_type == 3:
            for idx in range(stride):
                left = cur_row[idx - bpp] if idx >= bpp else 0
                cur_row[idx] = (row_slice[idx] + ((left + prev_row[idx]) >> 1)) & 0xFF
        elif filt_type == 4:
            for idx in range(stride):
                a = cur_row[idx - bpp] if idx >= bpp else 0
                b = prev_row[idx]
                c = prev_row[idx - bpp] if idx >= bpp else 0
                p = a + b - c
                pa = abs(p - a)
                pb = abs(p - b)
                pc = abs(p - c)
                if pa <= pb and pa <= pc:
                    pr = a
                elif pb <= pc:
                    pr = b
                else:
                    pr = c
                cur_row[idx] = (row_slice[idx] + pr) & 0xFF
        else:
            raise CatalogVerificationError(f"{label} uses unsupported PNG filter {filt_type}")

        if bpp == 4:
            rgba[out_pos : out_pos + stride] = cur_row
            out_pos += stride
        else:
            for px in range(0, stride, 3):
                rgba[out_pos] = cur_row[px]
                rgba[out_pos + 1] = cur_row[px + 1]
                rgba[out_pos + 2] = cur_row[px + 2]
                rgba[out_pos + 3] = 255
                out_pos += 4
        prev_row, cur_row = cur_row, prev_row

    return bytes(rgba)


def normalized_cover_pixels(payload: bytes, label: str) -> str:
    validate_cover_png_header(payload, label)
    pixels: bytes | None = None
    try:
        from PIL import Image, UnidentifiedImageError
    except ImportError:
        pixels = _decode_png_rgba_stdlib(payload, label)
    else:
        try:
            with Image.open(io.BytesIO(payload)) as image:
                if image.format != "PNG" or getattr(image, "n_frames", 1) != 1:
                    raise CatalogVerificationError(f"{label} is not a single-frame PNG")
                if image.size != COVER_DIMENSIONS:
                    raise CatalogVerificationError(f"{label} is not 1000x1000")
                pixels = image.convert("RGBA").tobytes()
        except (OSError, UnidentifiedImageError) as error:
            raise CatalogVerificationError(f"{label} cannot be decoded") from error
    digest = hashlib.sha256(struct.pack(">II", *COVER_DIMENSIONS))
    digest.update(pixels)
    return digest.hexdigest()


def load_reviewed_cover(path: Path) -> bytes:
    if not path.is_file() or path.is_symlink():
        raise CatalogVerificationError(f"cover must be a regular non-symlink file: {path}")
    payload = path.read_bytes()
    validate_cover_png_header(payload, "reviewed cover")
    return payload


def verify_cover_bytes_match(expected: bytes, actual: bytes, label: str) -> None:
    validate_cover_png_header(expected, "reviewed cover")
    validate_cover_png_header(actual, label)
    if actual == expected:
        return
    expected_pixels = normalized_cover_pixels(expected, "reviewed cover")
    actual_pixels = normalized_cover_pixels(actual, label)
    if actual_pixels != expected_pixels:
        raise CatalogVerificationError(
            f"{label} pixels differ from reviewed cover "
            f"(actual={actual_pixels}, expected={expected_pixels})"
        )


def validate_merged_image_bytes(
    header_byte: int,
    font_magic: bytes,
    total_size: int,
    label: str,
) -> None:
    if total_size < FONT_OFFSET + 4:
        raise CatalogVerificationError(
            f"{label} is too small for a merged firmware+font image ({total_size} bytes)"
        )
    if header_byte != ESP_IMAGE_MAGIC:
        raise CatalogVerificationError(
            f"{label} lacks ESP boot magic 0xE9 at offset 0x0"
        )
    if font_magic not in FONT_MAGICS:
        raise CatalogVerificationError(
            f"{label} lacks AUF1/AUF2 Unicode font header at 0x{FONT_OFFSET:x}"
        )


def inspect_merged_file(path: Path, label: str = "merged binary") -> tuple[int, str]:
    if not path.is_file() or path.is_symlink():
        raise CatalogVerificationError(f"{label} must be a regular non-symlink file: {path}")
    digest = hashlib.sha256()
    total_size = 0
    first_byte: int | None = None
    font_window = bytearray()
    with path.open("rb") as source:
        while True:
            chunk = source.read(1024 * 1024)
            if not chunk:
                break
            chunk_start = total_size
            chunk_end = total_size + len(chunk)
            if first_byte is None:
                first_byte = chunk[0]
            if chunk_end > FONT_OFFSET and chunk_start < FONT_OFFSET + 4:
                win_start = max(FONT_OFFSET, chunk_start) - chunk_start
                win_end = min(FONT_OFFSET + 4, chunk_end) - chunk_start
                font_window.extend(chunk[win_start:win_end])
            total_size = chunk_end
            if total_size > MAX_BINARY_BYTES:
                raise CatalogVerificationError(
                    f"{label} exceeds {MAX_BINARY_BYTES} bytes"
                )
            digest.update(chunk)
    if first_byte is None:
        raise CatalogVerificationError(f"{label} is empty: {path}")
    validate_merged_image_bytes(first_byte, bytes(font_window), total_size, label)
    return total_size, digest.hexdigest()


def _validate_https_url(url: str, allowed_hosts: tuple[str, ...], label: str) -> None:
    parsed = urlparse(url)
    if (
        parsed.scheme != "https"
        or not parsed.hostname
        or parsed.username
        or parsed.password
        or parsed.hostname.lower() not in allowed_hosts
    ):
        raise CatalogVerificationError(
            f"{label} URL uses an untrusted or non-HTTPS origin: {url!r}"
        )


def _open_https(
    url: str,
    *,
    allowed_hosts: tuple[str, ...],
    redirect_hosts: tuple[str, ...] = (),
    timeout: float = 30.0,
    max_redirects: int = 3,
    label: str,
):
    current = url
    permitted = allowed_hosts
    for hop in range(max_redirects + 1):
        _validate_https_url(current, permitted, label)
        request = Request(
            current,
            headers={
                "Accept": "application/json, application/octet-stream;q=0.9, */*;q=0.8",
                "Cache-Control": "no-cache",
                "Pragma": "no-cache",
                "User-Agent": "meshtastic-adv-catalog-verifier/1.0",
            },
        )
        # Create a fresh request on every hop. Only the original GitHub API
        # request can use the runner's read token, never a download or redirect.
        if hop == 0 and urlparse(current).netloc.lower() == "api.github.com":
            token = os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN")
            if token:
                request.add_unredirected_header("Authorization", f"Bearer {token}")
        try:
            return _NO_REDIRECT_OPENER.open(request, timeout=timeout)
        except HTTPError as error:
            if (
                error.code in REDIRECT_STATUS_CODES
                and redirect_hosts
                and hop < max_redirects
            ):
                location = error.headers.get("Location")
                error.close()
                if not location:
                    raise CatalogVerificationError(
                        f"{label} returned HTTP {error.code} without Location"
                    ) from error
                current = urljoin(current, location)
                permitted = redirect_hosts
                continue
            error.close()
            raise CatalogVerificationError(
                f"{label} failed with HTTP {error.code}"
            ) from error
        except (URLError, TimeoutError, http.client.HTTPException, OSError) as error:
            raise CatalogVerificationError(f"{label} request failed: {error}") from error
    raise CatalogVerificationError(f"{label} exceeded redirect limit")


def fetch_json_https(
    url: str,
    *,
    allowed_hosts: tuple[str, ...],
    timeout: float = 30.0,
    label: str,
) -> object:
    with _open_https(url, allowed_hosts=allowed_hosts, timeout=timeout, label=label) as response:
        payload = bytearray()
        while True:
            chunk = response.read(256 * 1024)
            if not chunk:
                break
            payload.extend(chunk)
            if len(payload) > MAX_JSON_BYTES:
                raise CatalogVerificationError(f"{label} JSON exceeds {MAX_JSON_BYTES} bytes")
    try:
        return json.loads(payload.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise CatalogVerificationError(f"{label} returned invalid JSON") from error


def fetch_bounded_bytes_https(
    url: str,
    *,
    allowed_hosts: tuple[str, ...],
    max_bytes: int,
    timeout: float = 30.0,
    label: str,
) -> bytes:
    with _open_https(url, allowed_hosts=allowed_hosts, timeout=timeout, label=label) as response:
        payload = bytearray()
        while True:
            chunk = response.read(256 * 1024)
            if not chunk:
                break
            payload.extend(chunk)
            if len(payload) > max_bytes:
                raise CatalogVerificationError(f"{label} exceeds {max_bytes} bytes")
    if not payload:
        raise CatalogVerificationError(f"{label} returned empty body")
    return bytes(payload)


def download_and_verify_binary(
    url: str,
    *,
    allowed_hosts: tuple[str, ...],
    redirect_hosts: tuple[str, ...] = (),
    expected_sha256: str | None = None,
    expected_size: int | None = None,
    destination: Path | None = None,
    timeout: float = 60.0,
    label: str,
) -> tuple[int, str]:
    normalized_expected = (
        normalize_sha256(expected_sha256, f"{label} expected SHA-256")
        if expected_sha256 is not None
        else None
    )
    digest = hashlib.sha256()
    total_size = 0
    first_byte: int | None = None
    font_window = bytearray()
    temp_path: Path | None = None

    try:
        with _open_https(
            url,
            allowed_hosts=allowed_hosts,
            redirect_hosts=redirect_hosts,
            timeout=timeout,
            label=label,
        ) as response:
            out_file = None
            if destination is not None:
                destination.parent.mkdir(parents=True, exist_ok=True)
                fd, raw_temp = tempfile.mkstemp(
                    prefix=".catalog-bin-",
                    dir=str(destination.parent),
                )
                temp_path = Path(raw_temp)
                try:
                    out_file = os.fdopen(fd, "wb")
                except Exception:
                    os.close(fd)
                    raise
            try:
                while True:
                    chunk = response.read(256 * 1024)
                    if not chunk:
                        break
                    chunk_start = total_size
                    chunk_end = total_size + len(chunk)
                    if first_byte is None:
                        first_byte = chunk[0]
                    if chunk_end > FONT_OFFSET and chunk_start < FONT_OFFSET + 4:
                        win_start = max(FONT_OFFSET, chunk_start) - chunk_start
                        win_end = min(FONT_OFFSET + 4, chunk_end) - chunk_start
                        font_window.extend(chunk[win_start:win_end])
                    total_size = chunk_end
                    if total_size > MAX_BINARY_BYTES:
                        raise CatalogVerificationError(
                            f"{label} exceeds {MAX_BINARY_BYTES} bytes"
                        )
                    digest.update(chunk)
                    if out_file is not None:
                        out_file.write(chunk)
                if out_file is not None:
                    out_file.flush()
                    os.fsync(out_file.fileno())
            finally:
                if out_file is not None:
                    out_file.close()

        if first_byte is None:
            raise CatalogVerificationError(f"{label} returned an empty binary")
        validate_merged_image_bytes(first_byte, bytes(font_window), total_size, label)
        actual_sha256 = digest.hexdigest()
        if expected_size is not None and total_size != expected_size:
            raise CatalogVerificationError(
                f"{label} size mismatch: expected {expected_size}, got {total_size}"
            )
        if normalized_expected is not None and actual_sha256 != normalized_expected:
            raise CatalogVerificationError(
                f"{label} SHA-256 mismatch: expected {normalized_expected}, got {actual_sha256}"
            )
        if destination is not None and temp_path is not None:
            if destination.is_symlink():
                raise CatalogVerificationError(
                    f"refusing to overwrite symlink destination: {destination}"
                )
            os.replace(temp_path, destination)
            temp_path = None
        return total_size, actual_sha256
    finally:
        if temp_path is not None:
            temp_path.unlink(missing_ok=True)


def _write_json_atomic(path: Path, payload: dict[str, object]) -> None:
    if path.is_symlink():
        raise CatalogVerificationError(f"refusing to overwrite symlink: {path}")
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, raw_temp = tempfile.mkstemp(prefix=".catalog-json-", dir=str(path.parent))
    temp_path = Path(raw_temp)
    try:
        try:
            handle = os.fdopen(fd, "w", encoding="utf-8")
        except Exception:
            os.close(fd)
            raise
        with handle:
            json.dump(payload, handle, ensure_ascii=False, indent=2)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp_path, path)
    except Exception:
        temp_path.unlink(missing_ok=True)
        raise


def prepare_published_release(
    *,
    tag: str,
    repository: str,
    listing_path: Path,
    output_dir: Path,
    expected_sha256: str | None = None,
    fetcher_json=fetch_json_https,
    downloader=download_and_verify_binary,
) -> dict[str, object]:
    version = parse_stable_tag(tag)
    if not REPOSITORY_RE.fullmatch(repository):
        raise CatalogVerificationError(f"invalid GitHub repository slug: {repository!r}")
    listing_title, _listing_body = parse_listing_copy(listing_path)
    pinned_sha = (
        normalize_sha256(expected_sha256, "expected SHA-256")
        if expected_sha256 is not None
        else None
    )

    api_url = f"https://api.github.com/repos/{repository}/releases/tags/{tag}"
    release = fetcher_json(
        api_url,
        allowed_hosts=ALLOWED_GITHUB_API_HOSTS,
        label=f"GitHub release {tag}",
    )
    if not isinstance(release, dict):
        raise CatalogVerificationError(f"GitHub release {tag} response is not an object")
    if release.get("tag_name") != tag:
        raise CatalogVerificationError(
            f"GitHub release tag mismatch: expected {tag!r}, got {release.get('tag_name')!r}"
        )
    if release.get("draft") is not False:
        raise CatalogVerificationError(f"GitHub release {tag} is a draft")
    if release.get("prerelease") is not False:
        raise CatalogVerificationError(f"GitHub release {tag} is a prerelease")

    assets = [
        item
        for item in (release.get("assets") or [])
        if isinstance(item, dict) and item.get("name") == MERGED_ASSET_NAME
    ]
    if len(assets) != 1:
        raise CatalogVerificationError(
            f"GitHub release {tag} must contain exactly one {MERGED_ASSET_NAME} asset"
        )
    asset = assets[0]
    download_url = asset.get("browser_download_url")
    if not isinstance(download_url, str) or not download_url:
        raise CatalogVerificationError(f"GitHub release {tag} asset has no download URL")
    asset_size = asset.get("size")
    if not isinstance(asset_size, int) or asset_size <= 0:
        raise CatalogVerificationError(f"GitHub release {tag} asset has an invalid size")

    api_digest = asset.get("digest")
    if api_digest is not None:
        if not isinstance(api_digest, str) or not api_digest.startswith("sha256:"):
            raise CatalogVerificationError(
                f"unsupported GitHub release asset digest format: {api_digest!r}"
            )
        release_sha = normalize_sha256(api_digest.split(":", 1)[1], "GitHub asset digest")
        if pinned_sha is not None and release_sha != pinned_sha:
            raise CatalogVerificationError(
                f"GitHub release {tag} metadata digest {release_sha} differs from expected {pinned_sha}"
            )
        target_sha = release_sha
    else:
        target_sha = pinned_sha

    if target_sha is None:
        raise CatalogVerificationError(
            f"refusing to download GitHub release {tag} asset without --expected-sha256 "
            "or a sha256 asset digest in GitHub release metadata"
        )

    binary_out = output_dir / MERGED_ASSET_NAME
    actual_size, actual_sha256 = downloader(
        download_url,
        allowed_hosts=ALLOWED_GITHUB_DOWNLOAD_HOSTS,
        redirect_hosts=ALLOWED_GITHUB_DOWNLOAD_HOSTS,
        expected_sha256=target_sha,
        expected_size=asset_size,
        destination=binary_out,
        label=f"GitHub release {tag} {MERGED_ASSET_NAME}",
    )

    manifest = {
        "tag": tag,
        "version": version,
        "repository": repository,
        "webburner_fid": WEBBURNER_FID,
        "listing_title": listing_title,
        "asset_name": MERGED_ASSET_NAME,
        "binary_path": str(binary_out),
        "size": actual_size,
        "sha256": actual_sha256,
        "github_release_url": release.get("html_url")
        or f"https://github.com/{repository}/releases/tag/{tag}",
    }
    _write_json_atomic(output_dir / "release-manifest.json", manifest)
    return manifest


def record_webburner_evidence(
    *,
    version: str,
    fid: str,
    downloaded_bin: Path,
    single_card_confirmed: bool,
    latest_version_confirmed: bool,
    listing_confirmed: bool,
    cover_confirmed: bool,
    output_path: Path,
    listing_path: Path,
    cover_path: Path,
    downloaded_cover: Path | None = None,
    expected_bin: Path | None = None,
    expected_sha256: str | None = None,
    expected_fid: str = WEBBURNER_FID,
    clock=None,
) -> dict[str, object]:
    parse_stable_version(version)
    if fid != expected_fid:
        raise CatalogVerificationError(
            f"WebBurner fid {fid!r} differs from expected {expected_fid!r}"
        )
    if not single_card_confirmed:
        raise CatalogVerificationError(
            "WebBurner evidence requires explicit confirmation that no duplicate card exists"
        )
    if not latest_version_confirmed:
        raise CatalogVerificationError(
            "WebBurner evidence requires explicit confirmation that the target version is shown as latest"
        )
    if not listing_confirmed:
        raise CatalogVerificationError(
            "WebBurner evidence requires explicit confirmation that card title and body match"
        )
    if not cover_confirmed and downloaded_cover is None:
        raise CatalogVerificationError(
            "WebBurner evidence requires --cover-confirmed or --downloaded-cover"
        )
    if expected_bin is None and expected_sha256 is None:
        raise CatalogVerificationError(
            "record-webburner requires --expected-bin or --expected-sha256"
        )

    listing_title, listing_body = parse_listing_copy(listing_path)
    listing_sha = hashlib.sha256(
        f"{listing_title}\n---\n{listing_body}".encode("utf-8")
    ).hexdigest()
    expected_cover_bytes = load_reviewed_cover(cover_path)
    cover_sha = hashlib.sha256(expected_cover_bytes).hexdigest()
    cover_rgba_sha = normalized_cover_pixels(expected_cover_bytes, "reviewed cover")
    if downloaded_cover is not None:
        if not downloaded_cover.is_file() or downloaded_cover.is_symlink():
            raise CatalogVerificationError(
                f"WebBurner downloaded cover must be a regular file: {downloaded_cover}"
            )
        _ensure_distinct_files(
            downloaded_cover,
            cover_path,
            "WebBurner downloaded cover",
            "reviewed cover",
        )
        verify_cover_bytes_match(
            expected_cover_bytes,
            downloaded_cover.read_bytes(),
            "WebBurner downloaded cover",
        )

    expected_size: int | None = None
    target_sha: str | None = (
        normalize_sha256(expected_sha256, "expected SHA-256")
        if expected_sha256 is not None
        else None
    )
    if expected_bin is not None:
        bin_size, bin_sha = inspect_merged_file(expected_bin, "expected merged binary")
        if target_sha is not None and bin_sha != target_sha:
            raise CatalogVerificationError(
                f"--expected-bin SHA-256 {bin_sha} differs from --expected-sha256 {target_sha}"
            )
        expected_size = bin_size
        target_sha = bin_sha

    actual_size, actual_sha = inspect_merged_file(
        downloaded_bin, "WebBurner downloaded binary"
    )
    if expected_bin is not None:
        _ensure_distinct_files(
            downloaded_bin,
            expected_bin,
            "WebBurner downloaded binary",
            "expected merged binary",
        )
    if expected_size is not None and actual_size != expected_size:
        raise CatalogVerificationError(
            f"WebBurner downloaded binary size {actual_size} differs from expected {expected_size}"
        )
    if target_sha is not None and actual_sha != target_sha:
        raise CatalogVerificationError(
            f"WebBurner downloaded binary SHA-256 {actual_sha} differs from expected {target_sha}"
        )

    now_utc = (clock() if clock is not None else datetime.now(timezone.utc)).astimezone(
        timezone.utc
    )
    receipt: dict[str, object] = {
        "schema_version": EVIDENCE_SCHEMA_VERSION,
        "catalog": "webburner",
        "verification_source": WEBBURNER_VERIFICATION_SOURCE,
        "fid": fid,
        "version": version,
        "size": actual_size,
        "sha256": actual_sha,
        "listing_sha256": listing_sha,
        "reviewed_cover_sha256": cover_sha,
        "reviewed_cover_rgba_sha256": cover_rgba_sha,
        "single_card_confirmed": True,
        "latest_version_confirmed": True,
        "listing_confirmed": True,
        "cover_confirmed": True,
        "verified_at_utc": now_utc.strftime("%Y-%m-%dT%H:%M:%SZ"),
    }
    _write_json_atomic(output_path, receipt)
    return receipt


def verify_webburner_evidence(
    *,
    evidence_path: Path | None,
    version: str,
    expected_sha256: str,
    listing_title: str,
    listing_body: str,
    expected_cover_bytes: bytes,
    expected_size: int | None = None,
    expected_fid: str = WEBBURNER_FID,
    downloaded_bin: Path | None = None,
    downloaded_cover: Path | None = None,
    reference_bin_path: Path | None = None,
    cover_path: Path | None = None,
    max_age_seconds: float = DEFAULT_MAX_WEBBURNER_AGE_SECONDS,
    now_utc: datetime | None = None,
) -> dict[str, object]:
    if not math.isfinite(max_age_seconds) or max_age_seconds <= 0:
        raise CatalogVerificationError("max WebBurner evidence age must be a finite positive number")
    parse_stable_version(version)
    target_sha = normalize_sha256(expected_sha256, "expected SHA-256")
    expected_listing_sha = hashlib.sha256(
        f"{listing_title}\n---\n{listing_body}".encode("utf-8")
    ).hexdigest()
    expected_cover_sha = hashlib.sha256(expected_cover_bytes).hexdigest()

    if evidence_path is None:
        raise CatalogVerificationError(
            "WebBurner verification evidence is required (--webburner-evidence)"
        )
    if not evidence_path.is_file() or evidence_path.is_symlink():
        raise CatalogVerificationError(
            f"WebBurner evidence file is missing or unsafe: {evidence_path}"
        )
    try:
        receipt = json.loads(evidence_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as error:
        raise CatalogVerificationError("WebBurner evidence is not valid JSON") from error
    if not isinstance(receipt, dict):
        raise CatalogVerificationError("WebBurner evidence must be a JSON object")
    if receipt.get("schema_version") != EVIDENCE_SCHEMA_VERSION:
        raise CatalogVerificationError(
            f"unsupported WebBurner evidence schema_version: {receipt.get('schema_version')!r}"
        )
    if receipt.get("catalog") != "webburner":
        raise CatalogVerificationError(
            f"unexpected WebBurner evidence catalog: {receipt.get('catalog')!r}"
        )
    if receipt.get("verification_source") != WEBBURNER_VERIFICATION_SOURCE:
        raise CatalogVerificationError(
            "WebBurner evidence verification_source must be "
            f"{WEBBURNER_VERIFICATION_SOURCE!r}"
        )
    if receipt.get("fid") != expected_fid:
        raise CatalogVerificationError(
            f"WebBurner evidence fid {receipt.get('fid')!r} differs from {expected_fid!r}"
        )
    if receipt.get("version") != version:
        raise CatalogVerificationError(
            f"WebBurner evidence version is {receipt.get('version')!r}, expected {version!r}"
        )
    for flag in (
        "single_card_confirmed",
        "latest_version_confirmed",
        "listing_confirmed",
        "cover_confirmed",
    ):
        if receipt.get(flag) is not True:
            raise CatalogVerificationError(
                f"WebBurner evidence missing required confirmation: {flag}"
            )
    observed_at = _parse_receipt_timestamp(receipt.get("verified_at_utc"))
    current_now = (
        now_utc if now_utc is not None else datetime.now(timezone.utc)
    ).astimezone(timezone.utc)
    age_seconds = (current_now - observed_at).total_seconds()
    if age_seconds < 0:
        raise CatalogVerificationError(
            f"WebBurner evidence verified_at_utc {receipt.get('verified_at_utc')!r} is in the future"
        )
    if age_seconds > max_age_seconds:
        raise CatalogVerificationError(
            f"WebBurner manual observation {receipt.get('verified_at_utc')!r} expired "
            f"({age_seconds:.0f}s > {max_age_seconds:.0f}s); re-check WebBurner in the browser"
        )
    if receipt.get("listing_sha256") != expected_listing_sha:
        raise CatalogVerificationError(
            "WebBurner evidence listing_sha256 differs from reviewed listing copy"
        )
    receipt_cover_sha = receipt.get("reviewed_cover_sha256")
    receipt_cover_rgba_sha = receipt.get("reviewed_cover_rgba_sha256")
    if receipt_cover_sha == expected_cover_sha:
        if receipt_cover_rgba_sha is not None:
            normalized_rgba = normalize_sha256(
                str(receipt_cover_rgba_sha),
                "WebBurner evidence reviewed_cover_rgba_sha256",
            )
            expected_rgba_sha = normalized_cover_pixels(expected_cover_bytes, "reviewed cover")
            if normalized_rgba != expected_rgba_sha:
                raise CatalogVerificationError(
                    "WebBurner evidence reviewed_cover_rgba_sha256 differs from reviewed cover pixels"
                )
    else:
        if receipt_cover_rgba_sha is None:
            raise CatalogVerificationError(
                "WebBurner evidence reviewed_cover_sha256 differs from reviewed cover image"
            )
        normalized_rgba = normalize_sha256(
            str(receipt_cover_rgba_sha),
            "WebBurner evidence reviewed_cover_rgba_sha256",
        )
        expected_rgba_sha = normalized_cover_pixels(expected_cover_bytes, "reviewed cover")
        if normalized_rgba != expected_rgba_sha:
            raise CatalogVerificationError(
                "WebBurner evidence cover pixels differ from reviewed cover image"
            )
    receipt_sha = normalize_sha256(
        str(receipt.get("sha256", "")), "WebBurner evidence SHA-256"
    )
    if receipt_sha != target_sha:
        raise CatalogVerificationError(
            f"WebBurner evidence SHA-256 {receipt_sha} differs from expected {target_sha}"
        )
    receipt_size = receipt.get("size")
    if not isinstance(receipt_size, int) or receipt_size <= 0:
        raise CatalogVerificationError("WebBurner evidence size is missing or invalid")
    if expected_size is not None and receipt_size != expected_size:
        raise CatalogVerificationError(
            f"WebBurner evidence size {receipt_size} differs from expected {expected_size}"
        )

    if downloaded_bin is not None:
        dl_size, dl_sha = inspect_merged_file(downloaded_bin, "WebBurner downloaded binary")
        if reference_bin_path is not None:
            _ensure_distinct_files(
                downloaded_bin,
                reference_bin_path,
                "WebBurner downloaded binary",
                "reference merged binary",
            )
        if dl_sha != target_sha or dl_size != receipt_size:
            raise CatalogVerificationError(
                "WebBurner downloaded binary does not match recorded evidence and expected release"
            )
    if downloaded_cover is not None:
        if not downloaded_cover.is_file() or downloaded_cover.is_symlink():
            raise CatalogVerificationError(
                f"WebBurner downloaded cover must be a regular file: {downloaded_cover}"
            )
        if cover_path is not None:
            _ensure_distinct_files(
                downloaded_cover,
                cover_path,
                "WebBurner downloaded cover",
                "reviewed cover",
            )
        verify_cover_bytes_match(
            expected_cover_bytes,
            downloaded_cover.read_bytes(),
            "WebBurner downloaded cover",
        )
    return {
        **receipt,
        "age_seconds": round(age_seconds, 3),
        "online_queried_during_verify": False,
    }


def _is_our_catalog_entry(item: dict[str, object], expected_fid: str, listing_title: str) -> bool:
    if str(item.get("fid", "")) == expected_fid:
        return True
    github = str(item.get("github") or "").strip().rstrip("/").lower()
    if github and github == EXPECTED_GITHUB_URL.lower():
        return True
    name = str(item.get("name") or "").strip()
    if name.lower() == listing_title.strip().lower():
        return True
    author = str(item.get("author") or "").strip().lower()
    if OUR_NAME_PREFIX_RE.search(name) and author == EXPECTED_AUTHOR.lower():
        return True
    return False


def verify_launcherhub_catalog(
    *,
    version: str,
    expected_sha256: str,
    listing_title: str,
    listing_body: str,
    expected_cover_bytes: bytes,
    expected_size: int | None = None,
    expected_fid: str = WEBBURNER_FID,
    list_url: str = LAUNCHERHUB_LIST_URL,
    fetcher_json=fetch_json_https,
    fetcher_bytes=fetch_bounded_bytes_https,
    downloader=download_and_verify_binary,
) -> dict[str, object]:
    target_tuple = parse_stable_version(version)
    target_sha = normalize_sha256(expected_sha256, "expected SHA-256")

    raw = fetcher_json(
        list_url,
        allowed_hosts=ALLOWED_LAUNCHERHUB_API_HOSTS,
        label="LauncherHub catalog",
    )
    items = raw.get("items") if isinstance(raw, dict) else raw
    if not isinstance(items, list):
        raise CatalogVerificationError("LauncherHub catalog response is not a list")

    matching = [
        item
        for item in items
        if isinstance(item, dict) and _is_our_catalog_entry(item, expected_fid, listing_title)
    ]
    fids = sorted({str(item.get("fid", "")) for item in matching})
    if not matching or fids != [expected_fid]:
        if len(fids) > 1 or (fids and fids != [expected_fid]):
            raise CatalogVerificationError(
                f"duplicate or unexpected LauncherHub card fid detected: {fids!r}"
            )
        raise CatalogVerificationError(
            f"LauncherHub catalog does not contain card fid {expected_fid}"
        )
    if len(matching) != 1:
        raise CatalogVerificationError(
            f"LauncherHub catalog contains {len(matching)} entries for fid {expected_fid}"
        )

    entry = matching[0]
    if entry.get("name") != listing_title:
        raise CatalogVerificationError(
            f"LauncherHub title {entry.get('name')!r} differs from {listing_title!r}"
        )
    actual_body = normalize_listing_body(str(entry.get("description") or ""))
    if actual_body != normalize_listing_body(listing_body):
        raise CatalogVerificationError(
            "LauncherHub description differs from reviewed listing copy"
        )
    if entry.get("category") != EXPECTED_LAUNCHERHUB_CATEGORY:
        raise CatalogVerificationError(
            f"LauncherHub category {entry.get('category')!r} differs from "
            f"{EXPECTED_LAUNCHERHUB_CATEGORY!r}"
        )
    if entry.get("author") != EXPECTED_AUTHOR:
        raise CatalogVerificationError(
            f"LauncherHub author {entry.get('author')!r} differs from {EXPECTED_AUTHOR!r}"
        )
    actual_github = str(entry.get("github") or "").strip().rstrip("/")
    if actual_github != EXPECTED_GITHUB_URL:
        raise CatalogVerificationError(
            f"LauncherHub github {entry.get('github')!r} differs from {EXPECTED_GITHUB_URL!r}"
        )

    raw_versions = entry.get("versions")
    if not isinstance(raw_versions, list) or not raw_versions:
        raise CatalogVerificationError("LauncherHub card has no published versions")
    versions: list[dict[str, object]] = []
    for item in raw_versions:
        if not isinstance(item, dict):
            raise CatalogVerificationError(
                "LauncherHub card versions list contains a corrupt non-object entry"
            )
        versions.append(item)

    exact_matches = [item for item in versions if item.get("version") == version]
    if len(exact_matches) > 1:
        raise CatalogVerificationError(
            f"LauncherHub card contains duplicate entries for version {version}"
        )

    parsed_versions: list[tuple[tuple[int, int, int], str]] = []
    for item in versions:
        ver_str = str(item.get("version") or "")
        match = STABLE_VERSION_RE.fullmatch(ver_str)
        if not match:
            raise CatalogVerificationError(
                f"LauncherHub card contains non-canonical stable version {ver_str!r}"
            )
        parsed_versions.append((tuple(map(int, match.groups())), ver_str))

    newest_tuple, newest_str = max(parsed_versions, key=lambda pair: pair[0])
    if not exact_matches:
        raise CatalogVerificationError(
            f"LauncherHub latest version is {newest_str}, expected {version}"
        )
    if newest_tuple != target_tuple:
        raise CatalogVerificationError(
            f"LauncherHub version {version} is not the latest stable (latest is {newest_str})"
        )

    version_entry = exact_matches[0]
    target_published_ts = _parse_published_timestamp(version_entry.get("published_at"))
    if target_published_ts is None:
        raise CatalogVerificationError(
            f"LauncherHub version {version} has missing or invalid published_at: "
            f"{version_entry.get('published_at')!r}"
        )

    def _launcherhub_sort_key(item: dict[str, object]) -> tuple[int, float]:
        ts = _parse_published_timestamp(item.get("published_at"))
        return (1, 0.0) if ts is None else (0, -ts)

    displayed_versions = sorted(versions, key=_launcherhub_sort_key)
    displayed_first = str(displayed_versions[0].get("version") or "")
    if displayed_first != version:
        raise CatalogVerificationError(
            f"LauncherHub storefront displays version {displayed_first!r} first by "
            f"published_at ordering, expected {version!r}"
        )

    cover_url = entry.get("cover")
    if not isinstance(cover_url, str) or not cover_url:
        raise CatalogVerificationError("LauncherHub card has no cover URL")
    public_cover = fetcher_bytes(
        cover_url,
        allowed_hosts=ALLOWED_LAUNCHERHUB_COVER_HOSTS,
        max_bytes=MAX_COVER_BYTES,
        label="LauncherHub cover",
    )
    verify_cover_bytes_match(expected_cover_bytes, public_cover, "LauncherHub cover")

    install_meta = version_entry.get("install")
    if not isinstance(install_meta, dict) or install_meta.get("format") != "merged":
        raise CatalogVerificationError(
            f"LauncherHub version {version} install format must be 'merged'"
        )
    file_url = version_entry.get("file")
    if not isinstance(file_url, str) or not file_url:
        raise CatalogVerificationError(f"LauncherHub version {version} has no binary URL")

    actual_size, actual_sha = downloader(
        file_url,
        allowed_hosts=ALLOWED_LAUNCHERHUB_BINARY_HOSTS,
        expected_sha256=target_sha,
        expected_size=expected_size,
        label=f"LauncherHub {version} binary",
    )
    return {
        "catalog": "launcherhub",
        "scope": "web_catalog_feed_only",
        "fid": expected_fid,
        "version": version,
        "published_at": version_entry.get("published_at"),
        "displayed_first_version": displayed_first,
        "file_url": file_url,
        "cover_url": cover_url,
        "size": actual_size,
        "sha256": actual_sha,
    }


def verify_both_catalogs(
    *,
    version: str,
    listing_path: Path,
    cover_path: Path,
    webburner_evidence_path: Path | None,
    binary_path: Path | None = None,
    expected_sha256: str | None = None,
    expected_size: int | None = None,
    webburner_downloaded_bin: Path | None = None,
    webburner_downloaded_cover: Path | None = None,
    expected_fid: str = WEBBURNER_FID,
    max_webburner_age_seconds: float = DEFAULT_MAX_WEBBURNER_AGE_SECONDS,
    attempts: int = 1,
    delay: float = 5.0,
    clock=None,
    fetcher_json=fetch_json_https,
    fetcher_bytes=fetch_bounded_bytes_https,
    downloader=download_and_verify_binary,
) -> dict[str, object]:
    if attempts < 1 or not math.isfinite(delay) or delay < 0:
        raise CatalogVerificationError("attempts must be >= 1 and delay must be finite and >= 0")
    if not math.isfinite(max_webburner_age_seconds) or max_webburner_age_seconds <= 0:
        raise CatalogVerificationError("max WebBurner evidence age must be a finite positive number")
    parse_stable_version(version)
    listing_title, listing_body = parse_listing_copy(listing_path)
    expected_cover_bytes = load_reviewed_cover(cover_path)

    if binary_path is None and expected_sha256 is None:
        raise CatalogVerificationError("verify requires --bin or --expected-sha256")

    resolved_size = expected_size
    resolved_sha = (
        normalize_sha256(expected_sha256, "expected SHA-256")
        if expected_sha256 is not None
        else None
    )
    if binary_path is not None:
        bin_size, bin_sha = inspect_merged_file(binary_path, "expected merged binary")
        if resolved_sha is not None and bin_sha != resolved_sha:
            raise CatalogVerificationError(
                f"--bin SHA-256 {bin_sha} differs from --expected-sha256 {resolved_sha}"
            )
        if resolved_size is not None and bin_size != resolved_size:
            raise CatalogVerificationError(
                f"--bin size {bin_size} differs from --expected-size {resolved_size}"
            )
        resolved_size = bin_size
        resolved_sha = bin_sha
    assert resolved_sha is not None

    def _current_utc() -> datetime:
        return (clock() if clock is not None else datetime.now(timezone.utc)).astimezone(
            timezone.utc
        )

    def _check_webburner_now() -> dict[str, object]:
        return verify_webburner_evidence(
            evidence_path=webburner_evidence_path,
            version=version,
            expected_sha256=resolved_sha,
            listing_title=listing_title,
            listing_body=listing_body,
            expected_cover_bytes=expected_cover_bytes,
            expected_size=resolved_size,
            expected_fid=expected_fid,
            downloaded_bin=webburner_downloaded_bin,
            downloaded_cover=webburner_downloaded_cover,
            reference_bin_path=binary_path,
            cover_path=cover_path,
            max_age_seconds=max_webburner_age_seconds,
            now_utc=_current_utc(),
        )

    _check_webburner_now()

    last_error: CatalogVerificationError | None = None
    for attempt in range(1, attempts + 1):
        try:
            launcherhub = verify_launcherhub_catalog(
                version=version,
                expected_sha256=resolved_sha,
                listing_title=listing_title,
                listing_body=listing_body,
                expected_cover_bytes=expected_cover_bytes,
                expected_size=resolved_size,
                expected_fid=expected_fid,
                fetcher_json=fetcher_json,
                fetcher_bytes=fetcher_bytes,
                downloader=downloader,
            )
            webburner = _check_webburner_now()
            return {
                "version": version,
                "fid": expected_fid,
                "sha256": resolved_sha,
                "size": launcherhub["size"],
                "webburner": webburner,
                "launcherhub": launcherhub,
            }
        except CatalogVerificationError as error:
            last_error = error
            if attempt < attempts:
                time.sleep(delay)
    assert last_error is not None
    raise last_error


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    prep = sub.add_parser(
        "prepare-published",
        help="download and verify an already-published GitHub Release merged binary",
    )
    prep.add_argument("--tag", required=True, help="existing public stable tag, e.g. v1.1.2")
    prep.add_argument("--repo", default=EXPECTED_REPOSITORY, help="GitHub owner/repo")
    prep.add_argument("--expected-sha256", help="optional pinned SHA-256 of merged.bin")
    prep.add_argument(
        "--listing",
        default=Path("docs/m5burner-card.txt"),
        type=Path,
        help="reviewed listing copy",
    )
    prep.add_argument("--output-dir", required=True, type=Path)

    rec = sub.add_parser(
        "record-webburner",
        help="hash a browser-downloaded WebBurner binary and record manual observation receipt",
    )
    rec.add_argument("--version", required=True, help="stable version without leading v")
    rec.add_argument(
        "--fid",
        required=True,
        help="WebBurner firmware card ID observed in the browser URL",
    )
    rec.add_argument("--downloaded-bin", required=True, type=Path)
    rec.add_argument("--downloaded-cover", type=Path)
    rec.add_argument("--expected-bin", type=Path)
    rec.add_argument("--expected-sha256")
    rec.add_argument(
        "--listing",
        default=Path("docs/m5burner-card.txt"),
        type=Path,
    )
    rec.add_argument(
        "--cover",
        default=Path("docs/img/m5burner-cover.png"),
        type=Path,
    )
    rec.add_argument(
        "--single-card-confirmed",
        action="store_true",
        help="confirm public WebBurner search shows no duplicate Meshtastic ADV card",
    )
    rec.add_argument(
        "--latest-version-confirmed",
        action="store_true",
        help="confirm public WebBurner card displays this version as the latest public version",
    )
    rec.add_argument(
        "--listing-confirmed",
        action="store_true",
        help="confirm public WebBurner card title and description match docs/m5burner-card.txt",
    )
    rec.add_argument(
        "--cover-confirmed",
        action="store_true",
        help="confirm public WebBurner card cover matches the reviewed cover image",
    )
    rec.add_argument("--output", required=True, type=Path)

    ver = sub.add_parser(
        "verify",
        help="independently verify WebBurner manual observation receipt and live LauncherHub feed",
    )
    ver.add_argument("--version", required=True, help="stable version without leading v")
    ver.add_argument("--bin", dest="binary_path", type=Path)
    ver.add_argument("--expected-sha256")
    ver.add_argument("--expected-size", type=int)
    ver.add_argument(
        "--listing",
        default=Path("docs/m5burner-card.txt"),
        type=Path,
    )
    ver.add_argument(
        "--cover",
        default=Path("docs/img/m5burner-cover.png"),
        type=Path,
    )
    ver.add_argument("--webburner-evidence", type=Path)
    ver.add_argument("--webburner-downloaded-bin", type=Path)
    ver.add_argument("--webburner-downloaded-cover", type=Path)
    ver.add_argument(
        "--max-webburner-age-hours",
        type=float,
        default=24.0,
        help="maximum age in hours for the manual WebBurner browser observation receipt",
    )
    ver.add_argument("--attempts", type=int, default=1)
    ver.add_argument("--delay", type=float, default=5.0)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        if args.command == "prepare-published":
            result = prepare_published_release(
                tag=args.tag,
                repository=args.repo,
                listing_path=args.listing,
                output_dir=args.output_dir,
                expected_sha256=args.expected_sha256,
            )
            print(json.dumps(result, ensure_ascii=False, indent=2))
            return 0
        if args.command == "record-webburner":
            receipt = record_webburner_evidence(
                version=args.version,
                fid=args.fid,
                downloaded_bin=args.downloaded_bin,
                single_card_confirmed=args.single_card_confirmed,
                latest_version_confirmed=args.latest_version_confirmed,
                listing_confirmed=args.listing_confirmed,
                cover_confirmed=args.cover_confirmed,
                output_path=args.output,
                listing_path=args.listing,
                cover_path=args.cover,
                downloaded_cover=args.downloaded_cover,
                expected_bin=args.expected_bin,
                expected_sha256=args.expected_sha256,
                expected_fid=WEBBURNER_FID,
            )
            print(json.dumps(receipt, ensure_ascii=False, indent=2))
            return 0
        if args.command == "verify":
            result = verify_both_catalogs(
                version=args.version,
                listing_path=args.listing,
                cover_path=args.cover,
                webburner_evidence_path=args.webburner_evidence,
                binary_path=args.binary_path,
                expected_sha256=args.expected_sha256,
                expected_size=args.expected_size,
                webburner_downloaded_bin=args.webburner_downloaded_bin,
                webburner_downloaded_cover=args.webburner_downloaded_cover,
                expected_fid=WEBBURNER_FID,
                max_webburner_age_seconds=args.max_webburner_age_hours * 3600.0,
                attempts=args.attempts,
                delay=args.delay,
            )
            print(json.dumps(result, ensure_ascii=False, indent=2))
            return 0
    except (CatalogVerificationError, OSError) as error:
        sys.exit(str(error))
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
