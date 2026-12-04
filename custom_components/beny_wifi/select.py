"""Select entities for Beny Wifi."""

import logging
from homeassistant.components.select import SelectEntity
from homeassistant.helpers.entity import DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import (
    CONF_RFID_ENABLED,
    DLB,
    DOMAIN,
    DLB_MODE,
    DLB_MODE_OPTIONS,
    MODEL,
    SERIAL,
    SECTION_DEVICE,
    SECTION_DLB,
    get_device_id,
    get_config_parameter,
)
from .coordinator import HYBRID_CURRENT_MIN, HYBRID_CURRENT_MAX

_LOGGER = logging.getLogger(__name__)

# Reverse map: label → DLB_MODE
_LABEL_TO_MODE = DLB_MODE_OPTIONS
# Forward map: DLB_MODE → label
_MODE_TO_LABEL = {v: k for k, v in DLB_MODE_OPTIONS.items()}


async def async_setup_entry(hass, config_entry, async_add_entities):
    """Set up select platform."""
    coordinator = hass.data[DOMAIN][config_entry.entry_id]["coordinator"]
    serial = get_config_parameter(config_entry, SECTION_DEVICE, SERIAL)
    device_model = get_config_parameter(config_entry, SECTION_DEVICE, MODEL)
    dlb = get_config_parameter(config_entry, SECTION_DLB, DLB)
    rfid_enabled = get_config_parameter(config_entry, SECTION_DEVICE, CONF_RFID_ENABLED, False)

    entities = [
        BenyWifiChargingModeSelect(
            coordinator,
            "charging_mode",
            serial=serial,
            device_model=device_model,
            rfid_enabled=rfid_enabled,
        )
    ]

    if dlb:
        entities.append(
            BenyWifiDlbModeSelect(
                coordinator,
                "dlb_mode",
                serial=serial,
                device_model=device_model,
            )
        )

    if entities:
        async_add_entities(entities)


class BenyWifiChargingModeSelect(CoordinatorEntity, SelectEntity):
    """Mutually exclusive charging-access mode selector."""

    def __init__(self, coordinator, key, serial=None, device_model=None, rfid_enabled: bool = False):
        """Initialize the charging-mode selector."""
        super().__init__(coordinator)
        self.coordinator = coordinator
        self.key = key
        self._attr_translation_key = key
        self._serial = serial
        self._device_model = device_model
        self._attr_has_entity_name = True
        self._attr_unique_id = f"{serial}_{key}"
        self._attr_suggested_object_id = key
        self._optimistic_option: str | None = None
        self._attr_options = ["plug_and_play", "app_control"]
        if rfid_enabled:
            self._attr_options.insert(1, "rfid_control")

    @property
    def current_option(self) -> str:
        """Return the currently selected charging mode."""
        if self._optimistic_option is not None:
            return self._optimistic_option

        if self.coordinator._charge_control.get("rfid_control", False):
            return "rfid_control"
        if self.coordinator._charge_control.get("app_control", False):
            return "app_control"
        return "plug_and_play"

    def _handle_coordinator_update(self) -> None:
        """Clear optimistic state when fresh coordinator data arrives."""
        self._optimistic_option = None
        super()._handle_coordinator_update()

    async def async_select_option(self, option: str) -> None:
        """Handle user selecting a new charging mode."""
        device_name = get_device_id(self.hass, self._serial, self._device_model)
        if option == "rfid_control":
            await self.coordinator.async_set_charging_mode(device_name, rfid_control=True)
        elif option == "app_control":
            await self.coordinator.async_set_charging_mode(device_name, app_control=True)
        elif option == "plug_and_play":
            await self.coordinator.async_set_charging_mode(device_name, plug_and_play=True)
        else:
            _LOGGER.error(f"Unknown charging mode option: {option}")
            return

        self._optimistic_option = option
        self.async_write_ha_state()

    @property
    def device_info(self) -> DeviceInfo:
        """Return device information."""
        return DeviceInfo(
            identifiers={(DOMAIN, self._serial)},
            name=get_device_id(self.hass, self._serial, self._device_model),
            manufacturer="ZJ Beny",
            model=self._device_model,
            serial_number=str(self._serial) if self._serial is not None else None,
        )


class BenyWifiDlbModeSelect(CoordinatorEntity, SelectEntity):
    """Select entity to choose the primary DLB operating mode."""

    def __init__(self, coordinator, key, serial=None, device_model=None):
        """Initialize the select entity."""
        super().__init__(coordinator)
        self.coordinator = coordinator
        self.key = key
        self._attr_translation_key = key
        self._serial = serial
        self._device_model = device_model
        self._attr_has_entity_name = True
        self._attr_icon = "mdi:solar-power"
        self._attr_options = list(DLB_MODE_OPTIONS.keys())
        self._attr_unique_id = f"{serial}_{key}"
        self._attr_suggested_object_id = key

        # Optimistic label — set on user action, cleared on coordinator refresh
        self._optimistic_label: str | None = None

    @property
    def current_option(self) -> str:
        """Return the currently selected option.

        Priority:
          1. Optimistic label (set immediately when user makes a selection,
             so the UI snaps to the new value without waiting for a poll).
          2. Coordinator's _dlb_config cache (authoritative after any command).
          3. Safe default.

        Hybrid mode detection: byte12 stores the current limit directly (1–98A).
        Sentinel values are: 0x00=PURE_PV, 0x63/99=FULL_SPEED, 0xFF=DLB_BOX.
        Any byte12 value in the range HYBRID_CURRENT_MIN–HYBRID_CURRENT_MAX is Hybrid.
        """
        if self._optimistic_label is not None:
            return self._optimistic_label

        raw = self.coordinator._dlb_config.get("dlb_mode")
        if raw is not None:
            if raw == DLB_MODE.PURE_PV.value:
                return _MODE_TO_LABEL[DLB_MODE.PURE_PV]
            if raw == DLB_MODE.FULL_SPEED.value:
                return _MODE_TO_LABEL[DLB_MODE.FULL_SPEED]
            if raw == DLB_MODE.DLB_BOX.value:
                return _MODE_TO_LABEL[DLB_MODE.DLB_BOX]
            if HYBRID_CURRENT_MIN <= raw <= HYBRID_CURRENT_MAX:
                return _MODE_TO_LABEL[DLB_MODE.HYBRID]

        return _MODE_TO_LABEL[DLB_MODE.DLB_BOX]

    def _handle_coordinator_update(self) -> None:
        """Clear optimistic state when the coordinator delivers fresh data."""
        self._optimistic_label = None
        super()._handle_coordinator_update()

    async def async_select_option(self, option: str) -> None:
        """Handle user selecting a new DLB mode."""
        mode = _LABEL_TO_MODE.get(option)
        if mode is None:
            _LOGGER.error(f"Unknown DLB mode option: {option}")
            return

        device_name = get_device_id(self.hass, self._serial, self._device_model)
        await self.coordinator.async_set_dlb_config(device_name, dlb_mode=mode)

        # Snap the UI immediately — don't wait for next coordinator poll
        self._optimistic_label = option
        self.async_write_ha_state()

    @property
    def device_info(self) -> DeviceInfo:
        """Return device information."""
        return DeviceInfo(
            identifiers={(DOMAIN, self._serial)},
            name=get_device_id(self.hass, self._serial, self._device_model),
            manufacturer="ZJ Beny",
            model=self._device_model,
            serial_number=str(self._serial) if self._serial is not None else None,
        )