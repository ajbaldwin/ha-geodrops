"""Config, probe subentry and options flows for GeoDrops."""

from __future__ import annotations

from collections.abc import Mapping
import json
import logging
from typing import Any

from aiogeodrops import (
    GeoDropsAuthError,
    GeoDropsClient,
    GeoDropsCredentialsError,
    GeoDropsError,
)
import voluptuous as vol

from homeassistant.components.file_upload import process_uploaded_file
from homeassistant.config_entries import (
    ConfigFlow,
    ConfigFlowResult,
    ConfigSubentryData,
    ConfigSubentryFlow,
    OptionsFlow,
    SubentryFlowResult,
)
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.selector import (
    AreaSelector,
    FileSelector,
    FileSelectorConfig,
    TextSelector,
    TextSelectorConfig,
)

from . import const
from .coordinator import GeoDropsConfigEntry

_LOGGER = logging.getLogger(__name__)

# Advanced Options: (key, default, min, max). The minimum poll interval keeps
# a typo from querying BigQuery back-to-back.
_SETTINGS: list[tuple[str, int, int, int]] = [
    (const.CONF_SCAN_INTERVAL, const.DEFAULT_SCAN_INTERVAL, 5, 1440),
    (
        const.CONF_LOOKBACK_HOURS,
        const.DEFAULT_LOOKBACK_HOURS,
        1,
        const.MAX_LOOKBACK_HOURS,
    ),
    (const.CONF_WARN_HOURS, const.DEFAULT_WARN_HOURS, 1, 168),
    (const.CONF_SKIP_HOURS, const.DEFAULT_SKIP_HOURS, 1, 168),
    (const.CONF_EXPIRE_MINUTES, const.DEFAULT_EXPIRE_MINUTES, 5, 10080),
    (const.CONF_ALERT_HOURS, const.DEFAULT_ALERT_HOURS, 1, 168),
]


class _FlowError(Exception):
    """A check failed; `key` is the form's error key, shown on `field`."""

    def __init__(self, key: str, field: str = "base") -> None:
        super().__init__(key)
        self.key = key
        self.field = field


def _key_fields() -> dict[vol.Marker, Any]:
    """Return the two ways to give a JSON key: upload the file, or paste it."""
    return {
        vol.Optional(const.CONF_CREDENTIALS_FILE): FileSelector(
            FileSelectorConfig(accept=".json,application/json")
        ),
        vol.Optional(const.CONF_CREDENTIALS_JSON): TextSelector(
            TextSelectorConfig(multiline=True)
        ),
    }


def _key_object(credentials_json: str) -> dict[str, Any] | None:
    """Return a key's JSON object, or None if the text is not one."""
    try:
        key = json.loads(credentials_json)
    except ValueError:
        return None
    return key if isinstance(key, dict) else None


def _key_project(credentials_json: str) -> str | None:
    """Return the project a key was made in, or None if it names none."""
    project = (_key_object(credentials_json) or {}).get("project_id")
    return (project.strip() or None) if isinstance(project, str) else None


def _project(user_input: dict[str, Any], credentials_json: str) -> str:
    """Return the project to query in: the one typed in, else the key's own.

    Raises _FlowError on the project field when there is neither.
    """
    typed: str = (user_input.get(const.CONF_PROJECT_ID) or "").strip()
    if project := typed or _key_project(credentials_json):
        return project
    raise _FlowError("project_required", const.CONF_PROJECT_ID)


def _read_key_file(hass: HomeAssistant, file_id: str) -> str | None:
    """Return the text of an uploaded key file, or None if it can't be a key.

    Raises _FlowError when Home Assistant no longer has the upload or can't
    read it. Blocking: call it in the executor. Home Assistant deletes the
    upload when the `with` block ends, whatever happens inside it. The file is
    a credential, so nothing here logs its path, its upload id or its
    contents, or chains an exception that carries them.
    """
    data: bytes | None = None
    readable = True
    try:
        with process_uploaded_file(hass, file_id) as path:
            try:
                # Check the size first: the upload itself may be up to 100 MB.
                if path.stat().st_size <= const.MAX_KEY_FILE_BYTES:
                    data = path.read_bytes()
            except OSError:
                readable = False
    except ValueError:
        # Home Assistant no longer has the upload.
        raise _FlowError("upload_missing") from None
    except OSError:
        # Only the delete at the end of the `with` block can raise here. The
        # exception's text names the file, so it is left out.
        _LOGGER.warning(
            "Home Assistant could not delete an uploaded service-account key "
            "file from its temporary directory. Restart Home Assistant, or "
            "clear its temporary directory, to remove it"
        )
    if not readable:
        raise _FlowError("upload_missing")
    if data is None:
        return None
    try:
        # A key saved with a byte-order mark is still a key.
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return None


def _device_schema() -> vol.Schema:
    """Return the add-probe form."""
    return vol.Schema(
        {
            vol.Required(const.DEV_SERIAL): str,
            vol.Required(const.DEV_NAME): str,
            vol.Optional(const.DEV_AREA): AreaSelector(),
        }
    )


def _probe_name(user_input: dict[str, Any]) -> str:
    """Return the probe name typed in, trimmed. Raises _FlowError if it is blank.

    The name is the subentry's title and the device's name: without one the
    probe's row has no title and its device is named after the integration.
    """
    name: str = user_input[const.DEV_NAME].strip()
    if not name:
        raise _FlowError("name_required", const.DEV_NAME)
    return name


def _check_new_serial(entry: GeoDropsConfigEntry, serial: str) -> None:
    """Raise _FlowError if the entry already has a probe with this serial."""
    if any(subentry.unique_id == serial for subentry in entry.subentries.values()):
        raise _FlowError("duplicate_device")


def _probe_data(user_input: dict[str, Any], device_id: int) -> dict[str, Any]:
    """Build a probe subentry's data from the add-probe form.

    The name and serial are not in it: they are the subentry's title and
    unique id.
    """
    data: dict[str, Any] = {const.DEV_ID: device_id}
    if user_input.get(const.DEV_AREA):
        data[const.DEV_AREA] = user_input[const.DEV_AREA]
    return data


def _client(
    hass: HomeAssistant, project_id: str, credentials_json: str
) -> GeoDropsClient:
    """Create a client on Home Assistant's shared HTTP session."""
    return GeoDropsClient(async_get_clientsession(hass), project_id, credentials_json)


async def _validate_credentials(
    hass: HomeAssistant, project_id: str, credentials_json: str
) -> None:
    """Build a client and prove it can query. Raises _FlowError."""
    try:
        await _client(hass, project_id, credentials_json).validate_access()
    except GeoDropsCredentialsError as err:
        raise _FlowError("invalid_credentials") from err
    except GeoDropsAuthError as err:
        raise _FlowError("invalid_auth") from err
    except GeoDropsError as err:
        raise _FlowError("cannot_connect") from err
    except Exception as err:
        _LOGGER.exception("Unexpected error checking the service-account key")
        raise _FlowError("unknown") from err


async def _lookup_device_id(
    hass: HomeAssistant,
    project_id: str,
    credentials_json: str,
    serial: str,
    lookback_hours: int = const.DEFAULT_LOOKBACK_HOURS,
) -> int:
    """Find a probe's GeoDrops device id by serial. Raises _FlowError."""
    try:
        reading = await _client(hass, project_id, credentials_json).lookup_serial(
            serial, lookback_hours
        )
    except GeoDropsCredentialsError as err:
        raise _FlowError("invalid_credentials") from err
    except GeoDropsAuthError as err:
        raise _FlowError("invalid_auth") from err
    except GeoDropsError as err:
        raise _FlowError("cannot_connect") from err
    except Exception as err:
        # No serial: logs get pasted into public issues.
        _LOGGER.exception("Unexpected error looking up the probe")
        raise _FlowError("unknown") from err
    if reading is None:
        raise _FlowError("device_not_found")
    return reading.device_id


async def _find_device_id(
    hass: HomeAssistant,
    project_id: str,
    credentials_json: str,
    serial: str,
    lookback_hours: int = const.DEFAULT_LOOKBACK_HOURS,
) -> int:
    """Find a probe's device id for adding it. Raises _FlowError.

    Search the lookback window, then the longest one the options allow. Most
    probes report within the first, so the wider (costlier) query rarely runs.
    """
    try:
        return await _lookup_device_id(
            hass, project_id, credentials_json, serial, lookback_hours
        )
    except _FlowError as err:
        if err.key != "device_not_found" or lookback_hours >= const.MAX_LOOKBACK_HOURS:
            raise
    return await _lookup_device_id(
        hass, project_id, credentials_json, serial, const.MAX_LOOKBACK_HOURS
    )


class GeoDropsConfigFlow(ConfigFlow, domain=const.DOMAIN):
    """Set up GeoDrops: a GCP project and key, then the first probe."""

    VERSION = const.ENTRY_VERSION
    MINOR_VERSION = 3

    def __init__(self) -> None:
        """Start with no project or key; the user step sets them."""
        self._project_id = ""
        self._credentials_json = ""
        # The last upload read, as (upload id, text), with None as the text of
        # a file that can't be a key. Reading an upload deletes it, and the
        # form sends the same id again when it is resubmitted after an error.
        self._upload: tuple[str, str | None] | None = None

    async def _async_submitted_key(self, user_input: dict[str, Any]) -> str | None:
        """Return the key uploaded or pasted, or None for neither. Raises _FlowError.

        An upload is always read, and so deleted, even when the submit is then
        refused.
        """
        pasted: str = (user_input.get(const.CONF_CREDENTIALS_JSON) or "").strip()
        file_id: str | None = user_input.get(const.CONF_CREDENTIALS_FILE)
        if file_id:
            if self._upload is None or self._upload[0] != file_id:
                text = await self.hass.async_add_executor_job(
                    _read_key_file, self.hass, file_id
                )
                self._upload = (file_id, text and text.strip())
            if pasted:
                # Picking one for the user could save a key they didn't mean.
                raise _FlowError("key_both")
            key = self._upload[1]
        elif pasted:
            key = pasted
        else:
            return None
        if key is None or _key_object(key) is None:
            raise _FlowError("invalid_credentials")
        return key

    async def _async_new_key(self, user_input: dict[str, Any]) -> str:
        """Return the key uploaded or pasted. Raises _FlowError if there is none."""
        if (key := await self._async_submitted_key(user_input)) is None:
            raise _FlowError("key_required")
        return key

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask for the key, and check it can query in its project."""
        errors: dict[str, str] = {}
        if user_input is not None:
            try:
                credentials_json = await self._async_new_key(user_input)
                project_id = _project(user_input, credentials_json)
                await self.async_set_unique_id(project_id)
                self._abort_if_unique_id_configured()
                await _validate_credentials(self.hass, project_id, credentials_json)
            except _FlowError as err:
                errors[err.field] = err.key
            else:
                self._project_id = project_id
                self._credentials_json = credentials_json
                return await self.async_step_add_device()
        schema = vol.Schema({**_key_fields(), vol.Optional(const.CONF_PROJECT_ID): str})
        return self.async_show_form(step_id="user", data_schema=schema, errors=errors)

    async def async_step_add_device(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask for the first probe and create the entry."""
        errors: dict[str, str] = {}
        if user_input is not None:
            serial = user_input[const.DEV_SERIAL].strip().upper()
            try:
                name = _probe_name(user_input)
                # There is no lookback setting yet: the default window first.
                device_id = await _find_device_id(
                    self.hass, self._project_id, self._credentials_json, serial
                )
            except _FlowError as err:
                errors[err.field] = err.key
            else:
                # Another flow may have added this project meanwhile.
                self._abort_if_unique_id_configured()
                probe: ConfigSubentryData = {
                    "subentry_type": const.SUBENTRY_PROBE,
                    "title": name,
                    "unique_id": serial,
                    "data": _probe_data(user_input, device_id),
                }
                return self.async_create_entry(
                    title="GeoDrops",
                    data={
                        const.CONF_PROJECT_ID: self._project_id,
                        const.CONF_CREDENTIALS_JSON: self._credentials_json,
                    },
                    subentries=[probe],
                )
        return self.async_show_form(
            step_id="add_device", data_schema=_device_schema(), errors=errors
        )

    async def async_step_reauth(
        self, entry_data: Mapping[str, Any]
    ) -> ConfigFlowResult:
        """Start re-authentication after Google rejected the stored key."""
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Replace a service-account key that Google has stopped accepting."""
        errors: dict[str, str] = {}
        entry = self._get_reauth_entry()
        project_id: str = entry.data[const.CONF_PROJECT_ID]
        if user_input is not None:
            try:
                credentials_json = await self._async_new_key(user_input)
                # The entry's project is kept, whichever project the key names.
                await _validate_credentials(self.hass, project_id, credentials_json)
            except _FlowError as err:
                errors[err.field] = err.key
            else:
                return self._async_save_and_reload(
                    entry,
                    entry.unique_id,
                    {const.CONF_CREDENTIALS_JSON: credentials_json},
                )
        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=vol.Schema(_key_fields()),
            errors=errors,
            description_placeholders={"project_id": project_id},
        )

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Change the GCP project and/or rotate the key without re-adding probes."""
        errors: dict[str, str] = {}
        entry = self._get_reconfigure_entry()
        current_project: str = entry.data[const.CONF_PROJECT_ID]
        stored_key: str = entry.data[const.CONF_CREDENTIALS_JSON]
        if user_input is not None:
            try:
                # No file and no pasted key keeps the stored key.
                credentials_json = (
                    await self._async_submitted_key(user_input) or stored_key
                )
                # A blank project means the project of the key now in use.
                project_id = _project(user_input, credentials_json)
                if project_id != current_project:
                    await self.async_set_unique_id(project_id)
                    self._abort_if_unique_id_configured()
                await _validate_credentials(self.hass, project_id, credentials_json)
            except _FlowError as err:
                errors[err.field] = err.key
            else:
                return self._async_save_and_reload(
                    entry,
                    project_id,
                    {
                        const.CONF_PROJECT_ID: project_id,
                        const.CONF_CREDENTIALS_JSON: credentials_json,
                    },
                )
        # Pre-fill the project only when the user typed it in: one that came
        # from the stored key should follow a new key to its project. It is a
        # suggested value because a default can't be cleared.
        suggested: dict[str, Any] = {}
        if user_input is not None:
            suggested = {const.CONF_PROJECT_ID: user_input.get(const.CONF_PROJECT_ID)}
        elif current_project != _key_project(stored_key):
            suggested = {const.CONF_PROJECT_ID: current_project}
        schema = vol.Schema({**_key_fields(), vol.Optional(const.CONF_PROJECT_ID): str})
        return self.async_show_form(
            step_id="reconfigure",
            data_schema=self.add_suggested_values_to_schema(schema, suggested),
            errors=errors,
        )

    @callback
    def _async_save_and_reload(
        self,
        entry: GeoDropsConfigEntry,
        unique_id: str | None,
        data_updates: dict[str, str],
    ) -> ConfigFlowResult:
        """Store a checked key and project, and reload the entry exactly once.

        A loaded entry has an update listener, which reloads it when it
        changes; Home Assistant's update-and-reload helper would then reload a
        second time, and may not be used next to a listener. The listener
        isn't told when nothing changed, and the entry must still reload then:
        polling stops when Google rejects the key, and the same key can work
        again, once its service account is re-enabled. An entry that failed to
        set up has no listener, so the helper reloads that one.
        """
        if not entry.update_listeners:
            return self.async_update_reload_and_abort(
                entry, unique_id=unique_id, data_updates=data_updates
            )
        # From the data alone: the listener doesn't reload for a unique id.
        if entry.data == entry.data | data_updates:
            self.hass.config_entries.async_schedule_reload(entry.entry_id)
        return self.async_update_and_abort(
            entry, unique_id=unique_id, data_updates=data_updates
        )

    @classmethod
    @callback
    def async_get_supported_subentry_types(
        cls, config_entry: GeoDropsConfigEntry
    ) -> dict[str, type[ConfigSubentryFlow]]:
        """Return the subentry flows: each probe is a subentry."""
        return {const.SUBENTRY_PROBE: ProbeSubentryFlow}

    @staticmethod
    @callback
    def async_get_options_flow(
        config_entry: GeoDropsConfigEntry,
    ) -> GeoDropsOptionsFlow:
        """Return the options flow."""
        return GeoDropsOptionsFlow()


class ProbeSubentryFlow(ConfigSubentryFlow):
    """Add a probe, or rename one.

    Neither step reloads the entry: its update listener does. Both wait for
    an entry that is still to be migrated: its probes are in the options,
    which the next start migrates from, so a change made here would be lost
    or would take the place of a probe's stored name and Active flag.
    """

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        """Add a probe by serial."""
        entry = self._get_entry()
        if entry.version < const.ENTRY_VERSION:
            return self.async_abort(reason="not_migrated")
        errors: dict[str, str] = {}
        if user_input is not None:
            serial = user_input[const.DEV_SERIAL].strip().upper()
            try:
                name = _probe_name(user_input)
                # Before the lookup: a duplicate needs no query.
                _check_new_serial(entry, serial)
                device_id = await _find_device_id(
                    self.hass,
                    entry.data[const.CONF_PROJECT_ID],
                    entry.data[const.CONF_CREDENTIALS_JSON],
                    serial,
                    entry.options.get(
                        const.CONF_LOOKBACK_HOURS, const.DEFAULT_LOOKBACK_HOURS
                    ),
                )
            except _FlowError as err:
                errors[err.field] = err.key
            else:
                return self.async_create_entry(
                    title=name,
                    data=_probe_data(user_input, device_id),
                    unique_id=serial,
                )
        return self.async_show_form(
            step_id="user", data_schema=_device_schema(), errors=errors
        )

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        """Rename a probe: its name is the subentry's title."""
        entry = self._get_entry()
        if entry.version < const.ENTRY_VERSION:
            return self.async_abort(reason="not_migrated")
        errors: dict[str, str] = {}
        subentry = self._get_reconfigure_subentry()
        if user_input is not None:
            try:
                name = _probe_name(user_input)
            except _FlowError as err:
                errors[err.field] = err.key
            else:
                return self.async_update_and_abort(entry, subentry, title=name)
        schema = vol.Schema({vol.Required(const.DEV_NAME, default=subentry.title): str})
        return self.async_show_form(
            step_id="reconfigure", data_schema=schema, errors=errors
        )


class GeoDropsOptionsFlow(OptionsFlow):
    """Change the Advanced Options.

    Not an OptionsFlowWithReload, which may not be used next to an update
    listener: the entry's listener reloads it when the options change.
    """

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Open Advanced Options, the only thing there is to configure here."""
        return await self.async_step_settings()

    async def async_step_settings(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Change the Advanced Options."""
        errors: dict[str, str] = {}
        if user_input is not None:
            if user_input[const.CONF_WARN_HOURS] > user_input[const.CONF_SKIP_HOURS]:
                errors[const.CONF_WARN_HOURS] = "warn_above_skip"
            if (
                user_input[const.CONF_EXPIRE_MINUTES]
                <= user_input[const.CONF_SCAN_INTERVAL]
            ):
                # Sensors would go unavailable between every pair of polls.
                errors[const.CONF_EXPIRE_MINUTES] = "expire_below_interval"
            if not errors:
                return self.async_create_entry(
                    title="", data={**self.config_entry.options, **user_input}
                )
        values: Mapping[str, Any] = user_input or self.config_entry.options
        schema = vol.Schema(
            {
                vol.Required(key, default=values.get(key, default)): vol.All(
                    int, vol.Range(min=low, max=high)
                )
                for key, default, low, high in _SETTINGS
            }
        )
        return self.async_show_form(
            step_id="settings", data_schema=schema, errors=errors
        )
