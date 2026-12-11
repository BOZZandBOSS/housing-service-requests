const addressSelect = document.querySelector("#map-address");
const locationInput = document.querySelector("#location");
const mapPanel = document.querySelector("#address-map-panel");
const mapMessage = document.querySelector("#address-map-message");
const foundOption = document.querySelector("#found-address");
const addressToken = document.querySelector("#address-token");
const csrfToken = addressSelect.form.elements.csrf_token.value;
const addressOptions = Array.from(addressSelect.options).filter(
    option => option.value && option !== foundOption,
);
const markers = new Map();
let map;

function updateAddress() {
    const manualAddress = addressSelect.value === "";
    locationInput.required = manualAddress;
    locationInput.placeholder = manualAddress
        ? locationInput.dataset.addressPlaceholder
        : locationInput.dataset.detailsPlaceholder;
    for (const [addressId, marker] of markers) {
        marker.setAttribute("aria-current", String(addressId === addressSelect.value));
    }
}

function optionCoordinate(option) {
    return ol.proj.fromLonLat([
        Number(option.dataset.longitude),
        Number(option.dataset.latitude),
    ]);
}

function createAddressMap() {
    const target = document.querySelector("#address-map");
    const popup = document.querySelector("#address-map-popup");
    const popupAddress = document.querySelector("#address-map-popup-label");
    const confirm = document.querySelector("#address-map-confirm");
    const close = document.querySelector("#address-map-close");
    let activeAddress;
    let popupTrigger;
    let lookup;

    const source = new ol.source.OSM({ referrerPolicy: "strict-origin-when-cross-origin" });
    const tilesMessage = document.querySelector("#address-map-tiles");
    source.once("tileloaderror", () => { tilesMessage.hidden = false; });
    const view = new ol.View({
        minZoom: 7,
        maxZoom: 19,
        constrainResolution: true,
        enableRotation: false,
    });
    const addressMap = new ol.Map({
        target,
        layers: [new ol.layer.Tile({ source })],
        view,
        interactions: ol.interaction.defaults.defaults({ onFocusOnly: false }),
        controls: [
            new ol.control.Zoom({ zoomInTip: "Приблизить", zoomOutTip: "Отдалить" }),
            new ol.control.Attribution({ collapsible: false }),
        ],
    });

    const popupOverlay = new ol.Overlay({
        element: popup,
        positioning: "bottom-center",
        offset: [0, -18],
        insertFirst: false,
        autoPan: { margin: 12 },
    });
    addressMap.addOverlay(popupOverlay);

    function showPopup(option, address, coordinate, trigger) {
        activeAddress = { option, address };
        popupTrigger = trigger;
        popupAddress.textContent = address?.address ?? option.textContent.trim();
        popup.hidden = false;
        popupOverlay.setPosition(coordinate);
        confirm.focus({ preventScroll: true });
    }

    const bounds = ol.extent.createEmpty();
    const overlays = new Map();
    const markerOptions = new Map();
    for (const option of [...addressOptions, foundOption]) {
        const marker = document.createElement("button");
        marker.type = "button";
        marker.className = "address-map-marker";
        marker.addEventListener("click", event => {
            // OpenLayers handles pointer clicks so a drag can start on a marker.
            if (event.detail !== 0) return;
            dismissPopup();
            showPopup(option, null, optionCoordinate(option), marker);
        });

        const markerOverlay = new ol.Overlay({
            element: marker,
            positioning: "center-center",
            stopEvent: false,
        });
        if (option !== foundOption) {
            const coordinate = optionCoordinate(option);
            ol.extent.extendCoordinate(bounds, coordinate);
            markerOverlay.setPosition(coordinate);
            marker.title = option.textContent.trim();
            marker.setAttribute("aria-label", marker.title);
        }
        addressMap.addOverlay(markerOverlay);
        markers.set(option.value, marker);
        overlays.set(option.value, markerOverlay);
        markerOptions.set(marker, option);
    }

    function updateFoundMarker() {
        const marker = markers.get(foundOption.value);
        const overlay = overlays.get(foundOption.value);
        if (foundOption.disabled) {
            overlay.setPosition(undefined);
            return;
        }
        marker.title = foundOption.textContent;
        marker.setAttribute("aria-label", marker.title);
        overlay.setPosition(optionCoordinate(foundOption));
    }

    function dismissPopup() {
        lookup?.abort();
        lookup = undefined;
        popupOverlay.setPosition(undefined);
        popup.hidden = true;
        activeAddress = undefined;
        popupTrigger = undefined;
        mapMessage.textContent = "";
    }

    function dismissPopupAndRestoreFocus() {
        const trigger = popupTrigger;
        dismissPopup();
        trigger?.focus({ preventScroll: true });
    }

    close.addEventListener("click", dismissPopupAndRestoreFocus);
    target.addEventListener("keydown", event => {
        if (event.key === "Escape") dismissPopupAndRestoreFocus();
    });
    addressMap.on("singleclick", async event => {
        dismissPopup();
        const marker = event.originalEvent.target;
        const option = markerOptions.get(marker);
        if (option) {
            showPopup(option, null, optionCoordinate(option), marker);
            return;
        }
        const [longitude, latitude] = ol.proj.toLonLat(event.coordinate);
        const currentLookup = new AbortController();
        lookup = currentLookup;
        mapMessage.textContent = "Ищем ближайший адрес…";
        try {
            const response = await fetch("/resident/requests/address-lookup", {
                method: "POST",
                body: new URLSearchParams({
                    latitude: latitude.toFixed(6),
                    longitude: longitude.toFixed(6),
                    csrf_token: csrfToken,
                }),
                signal: currentLookup.signal,
            });
            if (!response.ok) throw new Error("Address lookup failed");
            const address = await response.json();
            if (lookup !== currentLookup || !mapPanel.open) return;
            if (address === null) {
                mapMessage.textContent = "Рядом не найден дом с номером. Нажмите в другом месте или введите адрес вручную.";
                return;
            }
            mapMessage.textContent = "";
            const coordinate = ol.proj.fromLonLat([address.longitude, address.latitude]);
            showPopup(foundOption, address, coordinate, target);
        } catch {
            if (lookup !== currentLookup || !mapPanel.open) return;
            mapMessage.textContent = "Не удалось найти адрес. Попробуйте ещё раз или введите адрес вручную.";
        } finally {
            if (lookup === currentLookup) lookup = undefined;
        }
    });
    confirm.addEventListener("click", () => {
        if (!activeAddress) return;
        const { option, address } = activeAddress;
        if (address) {
            option.textContent = address.address;
            option.dataset.latitude = address.latitude;
            option.dataset.longitude = address.longitude;
            option.disabled = false;
            option.hidden = false;
            addressToken.value = address.token;
        }
        addressSelect.value = option.value;
        addressSelect.dispatchEvent(new Event("change"));
        mapPanel.open = false;
        addressSelect.focus();
    });
    mapPanel.addEventListener("toggle", () => {
        if (!mapPanel.open) dismissPopup();
    });

    addressSelect.addEventListener("change", () => {
        dismissPopup();
        updateFoundMarker();
    });
    updateFoundMarker();
    if (addressSelect.value === foundOption.value) {
        view.setCenter(optionCoordinate(foundOption));
        view.setZoom(18);
    } else {
        view.fit(bounds, { padding: [32, 32, 32, 32], maxZoom: 18 });
    }
    updateAddress();
    return addressMap;
}

addressSelect.addEventListener("change", () => {
    if (addressSelect.value !== foundOption.value) {
        foundOption.disabled = true;
        foundOption.hidden = true;
        addressToken.value = "";
    }
    updateAddress();
});
updateAddress();

if (window.ol) {
    mapPanel.hidden = false;
    mapPanel.addEventListener("toggle", () => {
        if (!mapPanel.open) return;
        if (map) {
            map.updateSize();
            return;
        }
        map = createAddressMap();
    });
}
