"""Image / media metadata extraction (Pillow, with optional ExifTool for video and HEIC)."""
from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

from backend.core import tools

try:
    from PIL import ExifTags, Image
except ImportError:  # pragma: no cover
    Image = None

_GPS_IFD = 0x8825
_EXIF_IFD = 0x8769


def _ratio(v) -> float:
    try:
        return float(v)
    except (TypeError, ValueError, ZeroDivisionError):
        return 0.0


def _gps_to_decimal(gps: dict) -> tuple[float | None, float | None]:
    try:
        lat_v, lat_ref = gps[2], gps.get(1, "N")
        lon_v, lon_ref = gps[4], gps.get(3, "E")
    except (KeyError, TypeError):
        return None, None
    lat = _ratio(lat_v[0]) + _ratio(lat_v[1]) / 60 + _ratio(lat_v[2]) / 3600
    lon = _ratio(lon_v[0]) + _ratio(lon_v[1]) / 60 + _ratio(lon_v[2]) / 3600
    if str(lat_ref).upper().startswith("S"):
        lat = -lat
    if str(lon_ref).upper().startswith("W"):
        lon = -lon
    return round(lat, 7), round(lon, 7)


def _parse_exif_date(value) -> datetime | None:
    if not value:
        return None
    try:
        # EXIF DateTimeOriginal is camera local time without zone; stored as-is and flagged in metadata.
        return datetime.strptime(str(value).strip("\x00")[:19], "%Y:%m:%d %H:%M:%S")
    except ValueError:
        return None


def image_metadata(path: Path) -> dict:
    """Return dict with width, height, captured_at, camera_make, camera_model, latitude, longitude, tags."""
    out: dict = {"width": None, "height": None, "captured_at": None, "camera_make": "", "camera_model": "",
                 "latitude": None, "longitude": None, "tags": {}}
    if Image is None:
        return out
    try:
        with Image.open(path) as img:
            out["width"], out["height"] = img.size
            exif = img.getexif()
            tags = {ExifTags.TAGS.get(k, str(k)): v for k, v in exif.items()}
            try:
                tags.update({ExifTags.TAGS.get(k, str(k)): v for k, v in exif.get_ifd(_EXIF_IFD).items()})
                gps = dict(exif.get_ifd(_GPS_IFD))
            except Exception:
                gps = {}
            out["camera_make"] = str(tags.get("Make", "")).strip("\x00 ")
            out["camera_model"] = str(tags.get("Model", "")).strip("\x00 ")
            out["captured_at"] = _parse_exif_date(tags.get("DateTimeOriginal") or tags.get("DateTime"))
            if gps:
                out["latitude"], out["longitude"] = _gps_to_decimal(gps)
            out["tags"] = {k: v if isinstance(v, (int, float)) else str(v).strip("\x00")[:500]
                           for k, v in tags.items() if not isinstance(v, bytes)}
    except Exception as exc:
        out["tags"] = {"error": f"Could not read image: {exc}"}
    return out


def exiftool_metadata(exiftool: str | None, path: Path) -> dict:
    if not exiftool:
        return {}
    res = tools.run([exiftool, "-json", "-n", str(path)], timeout=60)
    if not res.ok:
        return {}
    try:
        data = json.loads(res.text)
        return data[0] if data else {}
    except ValueError:
        return {}
