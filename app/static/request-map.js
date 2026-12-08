const addressSelect = document.querySelector("#map-address");
const locationInput = document.querySelector("#location");
const mapPanel = document.querySelector("#address-map-panel");
const mapMessage = document.querySelector("#address-map-message");
const addressOptions = Array.from(addressSelect.options).filter(option => option.value);
const markers = new Map();
let map;

function updateAddress() {
    locationInput.required = addressSelect.value === "";
    for (const [addressId, marker] of markers) {
        marker.setAttribute("aria-current", String(addressId === addressSelect.value));
    }
}

function createAddressMap() {
    const target = document.querySelector("#address-map");
    const popup = document.querySelector("#address-map-popup");
    const popupAddress = document.querySelector("#address-map-popup-label");
    const confirm = document.querySelector("#address-map-confirm");
    const close = document.querySelector("#address-map-close");
    let activeOption;

    const source = new ol.source.OSM({ referrerPolicy: "strict-origin-when-cross-origin" });
    source.on("tileloaderror", () => {
        mapMessage.textContent = "Подложка карты загружается не полностью. Выберите дом из списка или введите адрес вручную.";
    });
    const view = new ol.View({
        minZoom: 15,
        maxZoom: 19,
        constrainResolution: true,
        enableRotation: false,
    });
    const addressMap = new ol.Map({
        target,
        layers: [new ol.layer.Tile({ source })],
        view,
        interactions: ol.interaction.defaults.defaults({ mouseWheelZoom: false }),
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

    const bounds = ol.extent.createEmpty();
    for (const option of addressOptions) {
        const coordinate = ol.proj.fromLonLat([
            Number(option.dataset.longitude),
            Number(option.dataset.latitude),
        ]);
        ol.extent.extendCoordinate(bounds, coordinate);

        const marker = document.createElement("button");
        marker.type = "button";
        marker.className = "address-map-marker";
        marker.title = option.textContent.trim();
        marker.setAttribute("aria-label", marker.title);
        marker.addEventListener("click", () => {
            activeOption = option;
            popupAddress.textContent = marker.title;
            popup.hidden = false;
            popupOverlay.setPosition(coordinate);
            confirm.focus({ preventScroll: true });
        });

        const markerOverlay = new ol.Overlay({
            element: marker,
            position: coordinate,
            positioning: "center-center",
        });
        addressMap.addOverlay(markerOverlay);
        markers.set(option.value, marker);
    }

    function dismissPopup() {
        popupOverlay.setPosition(undefined);
        popup.hidden = true;
        activeOption = undefined;
    }

    function dismissPopupAndFocusMarker() {
        if (!activeOption) return;
        const marker = markers.get(activeOption.value);
        dismissPopup();
        marker.focus({ preventScroll: true });
    }

    close.addEventListener("click", dismissPopupAndFocusMarker);
    target.addEventListener("keydown", event => {
        if (event.key === "Escape") dismissPopupAndFocusMarker();
    });
    addressMap.on("click", dismissPopup);
    confirm.addEventListener("click", () => {
        addressSelect.value = activeOption.value;
        dismissPopup();
        mapPanel.open = false;
        updateAddress();
        addressSelect.focus();
    });
    mapPanel.addEventListener("toggle", () => {
        if (!mapPanel.open) dismissPopup();
    });

    view.fit(bounds, { padding: [32, 32, 32, 32], maxZoom: 18 });
    updateAddress();
    return addressMap;
}

addressSelect.addEventListener("change", updateAddress);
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
