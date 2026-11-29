"""Демонстрационные адреса жилых домов на Пулковской улице."""

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class MapAddress:
    street_address: str
    latitude: float
    longitude: float

    @property
    def address(self) -> str:
        return f"Санкт-Петербург, {self.street_address}"


# Ключи сохраняются в заявках. Координаты взяты по контурам зданий OpenStreetMap.
MAP_ADDRESSES = {
    "pulkovskaya-6k1": MapAddress("Пулковская ул., 6 к. 1", 59.839419, 30.349989),
    "pulkovskaya-6k2": MapAddress("Пулковская ул., 6 к. 2", 59.839880, 30.350783),
    "pulkovskaya-6k3": MapAddress("Пулковская ул., 6 к. 3", 59.839109, 30.350722),
    "pulkovskaya-6k4": MapAddress("Пулковская ул., 6 к. 4", 59.839156, 30.352494),
    "pulkovskaya-6k5": MapAddress("Пулковская ул., 6 к. 5", 59.840007, 30.352014),
}
