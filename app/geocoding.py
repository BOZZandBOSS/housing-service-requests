"""Поиск ближайшего адреса дома по данным OpenStreetMap."""

import base64
import hmac
import secrets
from math import asin, cos, radians, sin, sqrt

import httpx2
from pydantic import BaseModel, Field, ValidationError

FOUND_ADDRESS_ID = "map-lookup"
OVERPASS_URL = "https://ovp.dresel.systems/api/interpreter"
SEARCH_RADIUS_METERS = 75
_signing_key = secrets.token_bytes(32)


class FoundAddress(BaseModel):
    address: str = Field(min_length=1, max_length=255)
    latitude: float = Field(ge=-90, le=90)
    longitude: float = Field(ge=-180, le=180)


class OverpassPoint(BaseModel):
    lat: float = Field(ge=-90, le=90)
    lon: float = Field(ge=-180, le=180)


class OverpassBuilding(BaseModel):
    tags: dict[str, str]
    center: OverpassPoint | None = None
    lat: float | None = None
    lon: float | None = None


class GeocodingError(Exception):
    """Сервис вернул ошибку или непригодный ответ."""


def nearest_house(latitude: float, longitude: float) -> FoundAddress | None:
    query = (
        f"[out:json][timeout:4];nwr(around:{SEARCH_RADIUS_METERS},"
        f'{latitude:.6f},{longitude:.6f})[building]["addr:street"]["addr:housenumber"]'
        '[building!~"^(service|garage|garages|shed|roof|construction)$"];out center 40;'
    )
    try:
        response = httpx2.get(
            OVERPASS_URL,
            params={"data": query},
            headers={"User-Agent": "housing-service-requests/0.1 (demo)"},
            timeout=6,
        )
        response.raise_for_status()
        result = response.json()
        if not isinstance(result, dict) or result.get("remark"):
            raise ValueError("Поиск не завершился")
        buildings = result.get("elements")
        if not isinstance(buildings, list):
            raise ValueError("Ожидался список адресов")
    except (httpx2.HTTPError, ValueError) as exc:
        raise GeocodingError from exc

    closest = None
    closest_distance = SEARCH_RADIUS_METERS
    for element in buildings:
        try:
            building = OverpassBuilding.model_validate(element)
            number = building.tags.get("addr:housenumber", "").strip()
            street = building.tags.get("addr:street", "").strip()
            if not street or not any(char.isdecimal() for char in number):
                continue
            city = building.tags.get("addr:city", "").strip()
            address = ", ".join(part for part in (city, f"{street}, {number}") if part)
            if "\x00" in address:
                continue
            point = building.center or OverpassPoint(lat=building.lat, lon=building.lon)
            candidate = FoundAddress(
                address=address, latitude=point.lat, longitude=point.lon
            )
        except ValidationError:
            continue
        # Расстояние по поверхности Земли, в метрах.
        delta_lat = radians(point.lat - latitude)
        delta_lon = radians(point.lon - longitude)
        arc = sin(delta_lat / 2) ** 2 + (
            cos(radians(latitude)) * cos(radians(point.lat)) * sin(delta_lon / 2) ** 2
        )
        distance = 6_371_000 * 2 * asin(sqrt(min(1, arc)))
        if distance <= closest_distance:
            closest, closest_distance = candidate, distance
    return closest


def _signature(payload: bytes, session_token: str) -> bytes:
    return hmac.digest(_signing_key, session_token.encode() + b"." + payload, "sha256")


def sign_address(address: FoundAddress, session_token: str) -> str:
    payload = base64.urlsafe_b64encode(address.model_dump_json().encode())
    return f"{payload.decode()}.{_signature(payload, session_token).hex()}"


def read_address(token: str, session_token: str) -> FoundAddress | None:
    if len(token) > 2048:
        return None
    payload, _, signature = token.encode().partition(b".")
    if not hmac.compare_digest(
        _signature(payload, session_token).hex().encode(), signature
    ):
        return None
    return FoundAddress.model_validate_json(base64.urlsafe_b64decode(payload))
