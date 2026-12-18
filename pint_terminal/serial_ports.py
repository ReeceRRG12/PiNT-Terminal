"""Discover local serial ports without opening them or sending probes."""

from serial.tools import list_ports


def list_serial_ports() -> list[tuple[str, str]]:
    """Use OS device names as identifiers, even for identical USB adapters."""
    try:
        ports = sorted(list_ports.comports())
    except (OSError, ValueError, TypeError) as exc:
        raise ValueError(f"Could not list serial ports. Check the adapter and refresh. {exc}") from exc
    result = {}
    for port in ports:
        description = port.description or ""
        if description in ("n/a", port.device, port.name):
            description = ""
        result[port.device] = description
    return list(result.items())


def require_serial_port(address: str) -> str:
    """Only open an enumerated port. A saved workspace may come from another PC."""
    for device, _ in list_serial_ports():
        if device == address or (device.startswith("COM") and device == address.upper()):
            return device
    raise ValueError(
        f"Serial port {address} is unavailable. Plug in the adapter and reconnect, "
        "or edit the device and refresh the port list."
    )
