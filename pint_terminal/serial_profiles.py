"""Reusable serial line settings, kept separate from the choice of local port."""

from .models import SERIAL_FIELDS, validate_serial_settings


def _console(baud_rate):
    return dict(baud_rate=baud_rate, data_bits=8, parity="N", stop_bits=1, flow_control="none")


BUILTIN_PROFILES = {
    "Ruckus ICX 7150 USB-C": _console(9600),
    "Keyspan · 9600 8N1": _console(9600),
    "Cisco Catalyst 9300 USB": _console(9600),
    "38400 8N1": _console(38400),
    "115200 8N1": _console(115200),
}
_RESERVED = {"manual", *(name.casefold() for name in BUILTIN_PROFILES)}
_KEY = "serial_profiles"


def _validate(name, settings):
    if not isinstance(name, str) or not name.strip() or not name.isprintable():
        raise ValueError("Enter a serial profile name.")
    if name.strip().casefold() in _RESERVED:
        raise ValueError("This name is built in. Choose another profile name.")
    if not isinstance(settings, dict) or settings.keys() != SERIAL_FIELDS:
        raise ValueError("Serial profiles can only contain the five line settings.")
    validate_serial_settings(**settings)


def custom_profiles(workspace):
    if workspace is None:
        return {}
    profiles = workspace.settings.get(_KEY, {})
    if not isinstance(profiles, dict):
        raise ValueError("Invalid serial profiles in the workspace.")
    for name, settings in profiles.items():
        _validate(name, settings)
    return {name: profiles[name].copy() for name in sorted(profiles, key=str.casefold)}


def _persist(workspace, profiles):
    previous = workspace.settings.get(_KEY)
    workspace.settings[_KEY] = profiles
    try:
        workspace.save()
    except Exception as exc:
        if previous is None:
            del workspace.settings[_KEY]
        else:
            workspace.settings[_KEY] = previous
        raise ValueError(f"Could not save serial profiles. {exc}") from exc


def save_profile(workspace, name, settings, *, replace=False):
    _validate(name, settings)
    name = name.strip()
    profiles = custom_profiles(workspace)
    existing = next((key for key in profiles if key.casefold() == name.casefold()), None)
    if existing:
        if not replace:
            raise ValueError("A serial profile with this name already exists.")
        del profiles[existing]
    profiles[name] = settings.copy()
    _persist(workspace, profiles)


def delete_profile(workspace, name):
    profiles = custom_profiles(workspace)
    if name not in profiles:
        raise ValueError("Choose a custom serial profile to remove.")
    del profiles[name]
    _persist(workspace, profiles)
