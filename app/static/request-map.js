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
        const selected = addressId === addressSelect.value;
        marker.getElement().classList.toggle("selected-map-marker", selected);
        marker.setZIndexOffset(selected ? 100 : 0);
    }
}

addressSelect.addEventListener("change", updateAddress);
updateAddress();

if (window.L) {
    mapPanel.hidden = false;
    mapPanel.addEventListener("toggle", () => {
        if (!mapPanel.open) return;
        if (map) {
            map.invalidateSize({ pan: false });
            return;
        }

        map = L.map("address-map", { minZoom: 15, maxZoom: 19, scrollWheelZoom: false });
        const bounds = L.latLngBounds(
            addressOptions.map(option => [Number(option.dataset.latitude), Number(option.dataset.longitude)])
        );
        map.fitBounds(bounds, { padding: [24, 34], maxZoom: 18 });

        L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", {
            attribution: '© <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors',
            maxZoom: 19,
            keepBuffer: 0,
            updateWhenIdle: true,
            referrerPolicy: "strict-origin-when-cross-origin",
        }).on("tileerror", () => {
            mapMessage.textContent = "Подложка карты загружается не полностью. Выберите дом из списка или введите адрес вручную.";
        }).addTo(map);

        for (const option of addressOptions) {
            const address = option.textContent.trim();
            const popup = document.createElement("div");
            const label = document.createElement("p");
            label.textContent = address;
            const confirm = document.createElement("button");
            confirm.type = "button";
            confirm.className = "draft-button";
            confirm.textContent = "Выбрать этот адрес";
            confirm.addEventListener("click", () => {
                addressSelect.value = option.value;
                map.closePopup();
                mapPanel.open = false;
                updateAddress();
                addressSelect.focus();
            });
            popup.append(label, confirm);

            const marker = L.marker(
                [Number(option.dataset.latitude), Number(option.dataset.longitude)],
                { title: address, alt: address }
            ).bindPopup(popup, { maxWidth: 180 }).addTo(map);
            markers.set(option.value, marker);
        }
        updateAddress();
    });
}
