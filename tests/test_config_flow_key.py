"""The credential steps: the key by upload or paste, and the optional project id.

Spec: docs/specs/simpler-gcp-setup.md. Each test names the criterion it covers.
Every key here is made up; none of it is a real credential.
"""

from contextlib import contextmanager
import json
import logging
from pathlib import Path
import shutil
import tempfile
from unittest.mock import patch
import uuid

from aiogeodrops import GeoDropsAuthError, GeoDropsCredentialsError, GeoDropsQueryError
from aiohttp import FormData
import pytest

from custom_components.geodrops import const
from homeassistant import data_entry_flow
from homeassistant.helpers.selector import FileSelector
from homeassistant.setup import async_setup_component
from tests.common import (
    FakeGeoDropsClient,
    patch_client,
    patch_client_init,
    probes_and_settings,
)
from tests.test_config_flow import _existing_entry, _known_probe, _start, _submit_probe

pytestmark = pytest.mark.usefixtures("mock_setup_entry")

# The form's field names, as literals: a missing field then fails a test on
# what the flow does, not on a constant that doesn't exist yet.
KEY_FILE = "credentials_file"
KEY_JSON = const.CONF_CREDENTIALS_JSON
PROJECT = const.CONF_PROJECT_ID

MAX_KEY_BYTES = 64 * 1024
STEP_STRINGS = json.loads(
    (
        Path(__file__).parent.parent / "custom_components" / "geodrops" / "strings.json"
    ).read_text(encoding="utf-8")
)["config"]["step"]


def _key(project="my-ha-bigquery", **fields):
    """Return made-up service-account key JSON for `project` (None: no project_id)."""
    key = {
        "type": "service_account",
        "client_email": "geodrops@example.iam.gserviceaccount.com",
        "private_key": "made-up",
        **fields,
    }
    if project is not None:
        key["project_id"] = project
    return json.dumps(key)


@pytest.fixture
def upload_dir(tmp_path, monkeypatch):
    """Keep Home Assistant's uploads in this test's own directory."""
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    return tmp_path / "home-assistant-file_upload"


@pytest.fixture
async def upload(hass, hass_client, upload_dir):
    """Upload a file the way the frontend does: returns its upload id.

    This is Home Assistant's real file_upload, not a patch.
    """
    assert await async_setup_component(hass, "file_upload", {})
    client = await hass_client()

    async def _upload(content, filename="geodrops-key.json"):
        form = FormData()
        form.add_field(
            "file",
            content.encode() if isinstance(content, str) else content,
            filename=filename,
            content_type="application/json",
        )
        response = await client.post("/api/file_upload", data=form)
        assert response.status == 200
        return (await response.json())["file_id"]

    return _upload


def _held(upload_dir):
    """Return the names of the uploaded files Home Assistant still holds."""
    return sorted(p.name for p in upload_dir.rglob("*") if p.is_file())


async def _submit(hass, result, **fields):
    return await hass.config_entries.flow.async_configure(result["flow_id"], fields)


async def _finish(hass, result):
    """From the probe step, add a probe and return the created entry's result."""
    assert result["step_id"] == "add_device"
    assert result["errors"] == {}
    with _known_probe():
        result = await _submit_probe(hass, result["flow_id"])
    assert result["type"] == data_entry_flow.FlowResultType.CREATE_ENTRY
    return result


def _assert_error(result, step, errors):
    """The form came back with `errors`, on the same step."""
    assert result["type"] == data_entry_flow.FlowResultType.FORM
    assert result["step_id"] == step
    assert result["errors"] == errors


def _snapshot(entry):
    """Return what a failed or aborted flow must leave alone."""
    return (dict(entry.data), entry.unique_id, probes_and_settings(entry))


def _suggested(result, field):
    """Return the value the shown form pre-fills `field` with, or None."""
    for marker in result["data_schema"].schema:
        if marker == field:
            return (marker.description or {}).get("suggested_value")
    raise AssertionError(f"the form has no {field} field")


# --- Setup -------------------------------------------------------------------


async def test_setup_with_uploaded_key_file(hass, upload, upload_dir):
    # Spec criteria 1, 11, 12
    key = _key("my-ha-bigquery")
    file_id = await upload(key)
    assert _held(upload_dir) == ["geodrops-key.json"]

    with patch_client("validate_access") as check:
        result = await _submit(hass, await _start(hass), **{KEY_FILE: file_id})
    check.assert_awaited_once()  # checked before anything is saved
    assert _held(upload_dir) == []  # gone once the flow has read it
    assert FakeGeoDropsClient.created == [("my-ha-bigquery", key)]

    result = await _finish(hass, result)
    assert result["data"] == {PROJECT: "my-ha-bigquery", KEY_JSON: key}
    assert result["result"].unique_id == "my-ha-bigquery"


async def test_setup_with_pasted_key(hass):
    # Spec criterion 2
    key = _key("my-ha-bigquery")
    result = await _submit(hass, await _start(hass), **{KEY_JSON: key})
    assert FakeGeoDropsClient.created == [("my-ha-bigquery", key)]

    result = await _finish(hass, result)
    assert result["data"] == {PROJECT: "my-ha-bigquery", KEY_JSON: key}
    assert result["result"].unique_id == "my-ha-bigquery"


async def test_project_id_overrides_the_keys_project(hass):
    # Spec criterion 3
    key = _key("my-ha-bigquery")
    result = await _submit(
        hass, await _start(hass), **{KEY_JSON: key, PROJECT: " billing-project \n"}
    )
    assert FakeGeoDropsClient.created == [("billing-project", key)]

    result = await _finish(hass, result)
    assert result["data"][PROJECT] == "billing-project"
    assert result["result"].unique_id == "billing-project"


async def test_project_id_of_only_spaces_means_the_keys_project(hass):
    # Spec criterion 3: spaces around the project id are ignored
    result = await _submit(
        hass, await _start(hass), **{KEY_JSON: _key("my-ha-bigquery"), PROJECT: "  "}
    )
    result = await _finish(hass, result)
    assert result["data"][PROJECT] == "my-ha-bigquery"


@pytest.mark.parametrize("fields", [{}, {KEY_JSON: " \n"}, {PROJECT: "p"}])
async def test_setup_without_a_key_asks_for_one(hass, fields):
    # Spec criterion 4
    result = await _submit(hass, await _start(hass), **fields)
    _assert_error(result, "user", {"base": "key_required"})
    assert FakeGeoDropsClient.created == []

    await _finish(hass, await _submit(hass, result, **{KEY_JSON: _key()}))


async def test_setup_with_file_and_paste_asks_for_only_one(hass, upload, upload_dir):
    # Spec criteria 4, 5, 12
    uploaded, pasted = _key("uploaded-project"), _key("pasted-project")
    file_id = await upload(uploaded)

    result = await _submit(
        hass, await _start(hass), **{KEY_FILE: file_id, KEY_JSON: pasted}
    )
    _assert_error(result, "user", {"base": "key_both"})
    assert FakeGeoDropsClient.created == []  # neither key was picked
    assert _held(upload_dir) == []  # a rejected submit still removes the file

    # Clearing the pasted text is enough: the file need not be chosen again.
    result = await _finish(hass, await _submit(hass, result, **{KEY_FILE: file_id}))
    assert result["data"] == {PROJECT: "uploaded-project", KEY_JSON: uploaded}


async def test_failed_check_is_retried_without_uploading_again(hass, upload):
    # Spec criteria 5, 11: for example the role was not granted yet
    key = _key("my-ha-bigquery")
    file_id = await upload(key)

    result = await _start(hass)
    with patch_client("validate_access", side_effect=GeoDropsQueryError("403")):
        result = await _submit(hass, result, **{KEY_FILE: file_id})
    _assert_error(result, "user", {"base": "cannot_connect"})
    assert hass.config_entries.async_entries(const.DOMAIN) == []  # nothing saved

    result = await _finish(hass, await _submit(hass, result, **{KEY_FILE: file_id}))
    assert result["data"] == {PROJECT: "my-ha-bigquery", KEY_JSON: key}


async def test_key_project_already_configured_aborts(hass, upload, upload_dir):
    # Spec criteria 6, 12
    _existing_entry(hass, project="my-ha-bigquery")
    file_id = await upload(_key("my-ha-bigquery"))

    result = await _submit(hass, await _start(hass), **{KEY_FILE: file_id})
    assert result["type"] == data_entry_flow.FlowResultType.ABORT
    assert result["reason"] == "already_configured"
    assert FakeGeoDropsClient.created == []  # no query, and no probe step
    assert _held(upload_dir) == []


@pytest.mark.parametrize(
    "key",
    [_key(None), _key(""), _key("  "), _key(None, project_id=123)],
    ids=["absent", "empty", "spaces", "not-a-string"],
)
async def test_key_that_names_no_project_needs_a_project_id(hass, key):
    # Spec edge case: key has no project_id and Project id is blank
    result = await _submit(hass, await _start(hass), **{KEY_JSON: key})
    _assert_error(result, "user", {PROJECT: "project_required"})
    assert FakeGeoDropsClient.created == []

    # With the project id filled in, setup works as it always has.
    result = await _submit(hass, result, **{KEY_JSON: key, PROJECT: "p"})
    assert (await _finish(hass, result))["data"] == {PROJECT: "p", KEY_JSON: key}


@pytest.mark.parametrize("text", ["not json", "[1, 2]", '"a string"'])
async def test_pasted_text_that_is_not_a_key(hass, text):
    # Spec edge case: not JSON, or JSON that is not a key object
    result = await _submit(hass, await _start(hass), **{KEY_JSON: text})
    _assert_error(result, "user", {"base": "invalid_credentials"})
    assert FakeGeoDropsClient.created == []

    await _finish(hass, await _submit(hass, result, **{KEY_JSON: _key()}))


@pytest.mark.parametrize(
    "content",
    [
        "not json",
        "[1, 2]",
        b"\xff\xfe\x00not utf-8",
        _key() + " " * MAX_KEY_BYTES,  # a valid key, but over the size limit
    ],
    ids=["not-json", "not-an-object", "not-utf-8", "too-large"],
)
async def test_upload_that_is_not_a_key(hass, upload, upload_dir, content):
    # Spec edge case: one error for every kind of wrong file; spec criterion 12
    result = await _submit(
        hass, await _start(hass), **{KEY_FILE: await upload(content)}
    )
    _assert_error(result, "user", {"base": "invalid_credentials"})
    assert FakeGeoDropsClient.created == []
    assert _held(upload_dir) == []

    # Spec criterion 5: choosing the right file is all it takes.
    key = _key("my-ha-bigquery")
    result = await _submit(hass, result, **{KEY_FILE: await upload(key)})
    result = await _finish(hass, result)
    assert result["data"] == {PROJECT: "my-ha-bigquery", KEY_JSON: key}


async def test_upload_of_exactly_the_size_limit_is_accepted(hass, upload):
    # Spec edge case: "over 64 KiB" is rejected, so 64 KiB itself is not
    key = _key("my-ha-bigquery")
    content = key + " " * (MAX_KEY_BYTES - len(key))
    assert len(content.encode()) == MAX_KEY_BYTES

    result = await _submit(
        hass, await _start(hass), **{KEY_FILE: await upload(content)}
    )
    result = await _finish(hass, result)
    assert result["data"][PROJECT] == "my-ha-bigquery"
    assert json.loads(result["data"][KEY_JSON]) == json.loads(key)


async def test_upload_that_is_json_but_not_a_service_account_key(
    hass, upload, upload_dir
):
    # Spec edge case: the library refuses a key without client_email or private_key
    file_id = await upload(json.dumps({"project_id": "my-ha-bigquery"}))
    result = await _start(hass)
    with patch_client_init(GeoDropsCredentialsError("Key file is missing")):
        result = await _submit(hass, result, **{KEY_FILE: file_id})
    _assert_error(result, "user", {"base": "invalid_credentials"})
    assert _held(upload_dir) == []

    await _finish(hass, await _submit(hass, result, **{KEY_FILE: await upload(_key())}))


async def test_upload_that_home_assistant_no_longer_has(hass, upload):
    # Spec edge case: process_uploaded_file raises ValueError for an unknown id
    result = await _submit(hass, await _start(hass), **{KEY_FILE: uuid.uuid4().hex})
    _assert_error(result, "user", {"base": "upload_missing"})
    assert FakeGeoDropsClient.created == []

    await _finish(hass, await _submit(hass, result, **{KEY_FILE: await upload(_key())}))


async def test_wrong_override_project_fails_the_live_check(hass):
    # Spec edge case: Project id may differ from the key's; spec criterion 11
    key = _key("my-ha-bigquery")
    result = await _start(hass)
    with patch_client("validate_access", side_effect=GeoDropsQueryError("404")):
        result = await _submit(hass, result, **{KEY_JSON: key, PROJECT: "typo"})
    _assert_error(result, "user", {"base": "cannot_connect"})
    assert FakeGeoDropsClient.created == [("typo", key)]  # allowed, then checked

    result = await _finish(hass, await _submit(hass, result, **{KEY_JSON: key}))
    assert result["data"][PROJECT] == "my-ha-bigquery"


async def test_key_and_upload_location_are_never_logged(
    hass, upload, upload_dir, caplog
):
    # Spec criterion 12
    caplog.set_level(logging.DEBUG)
    result = await _start(hass)

    bad = await upload(b"\xff made-up-secret-in-a-bad-file")
    result = await _submit(hass, result, **{KEY_FILE: bad})
    _assert_error(result, "user", {"base": "invalid_credentials"})

    key = _key(private_key="made-up-secret-in-a-good-file")
    with patch_client("validate_access", side_effect=RuntimeError("bug")):
        result = await _submit(hass, result, **{KEY_FILE: await upload(key)})
    _assert_error(result, "user", {"base": "unknown"})
    assert "Unexpected error" in caplog.text  # the failure itself is logged

    assert "made-up-secret" not in caplog.text
    assert str(upload_dir) not in caplog.text
    assert "geodrops-key.json" not in caplog.text


async def test_starting_setup_loads_file_upload(hass):
    # Spec scope: manifest.json declares file_upload, so the upload field
    # works even where nothing else has loaded it.
    assert "file_upload" not in hass.config.components
    await _start(hass)
    assert "file_upload" in hass.config.components


# --- The forms ---------------------------------------------------------------


async def _show_form(hass, step):
    if step == "user":
        return await _start(hass)
    entry = _existing_entry(hass)
    if step == "reauth_confirm":
        return await entry.start_reauth_flow(hass)
    return await entry.start_reconfigure_flow(hass)


@pytest.mark.parametrize(
    ("step", "fields"),
    [
        ("user", {KEY_FILE, KEY_JSON, PROJECT}),
        ("reauth_confirm", {KEY_FILE, KEY_JSON}),
        ("reconfigure", {KEY_FILE, KEY_JSON, PROJECT}),
    ],
)
async def test_credential_forms_and_their_strings(hass, step, fields):
    # Spec criteria 7, 8 (the fields offered) and 13 (label and help for each)
    result = await _show_form(hass, step)
    assert result["step_id"] == step
    schema = result["data_schema"].schema
    assert {str(marker) for marker in schema} == fields

    upload_field = schema[KEY_FILE]
    assert isinstance(upload_field, FileSelector)
    assert ".json" in upload_field.config["accept"]

    assert set(STEP_STRINGS[step]["data"]) == fields
    assert set(STEP_STRINGS[step]["data_description"]) == fields


# --- Re-authentication ---------------------------------------------------------


async def test_reauth_with_uploaded_key(hass, upload, upload_dir):
    # Spec criteria 7, 11, 12
    entry = _existing_entry(hass, project="p")
    kept = probes_and_settings(entry)
    key = _key("another-project")  # the entry's project is kept all the same
    file_id = await upload(key)

    result = await entry.start_reauth_flow(hass)
    with patch_client("validate_access") as check:
        result = await _submit(hass, result, **{KEY_FILE: file_id})
        await hass.async_block_till_done()  # let the triggered reload finish
    check.assert_awaited_once()
    assert result["reason"] == "reauth_successful"
    assert FakeGeoDropsClient.created == [("p", key)]
    assert entry.data == {PROJECT: "p", KEY_JSON: key}
    assert entry.unique_id == "p"
    assert probes_and_settings(entry) == kept
    assert _held(upload_dir) == []


async def test_reauth_needs_exactly_one_key(hass, upload):
    # Spec criterion 7: the same rule as setup (criterion 4)
    entry = _existing_entry(hass)
    before = _snapshot(entry)
    result = await entry.start_reauth_flow(hass)

    result = await _submit(hass, result)
    _assert_error(result, "reauth_confirm", {"base": "key_required"})

    key = _key()
    file_id = await upload(key)
    result = await _submit(hass, result, **{KEY_FILE: file_id, KEY_JSON: key})
    _assert_error(result, "reauth_confirm", {"base": "key_both"})
    assert _snapshot(entry) == before
    assert FakeGeoDropsClient.created == []

    result = await _submit(hass, result, **{KEY_FILE: file_id})  # criterion 5
    await hass.async_block_till_done()
    assert result["reason"] == "reauth_successful"
    assert entry.data[KEY_JSON] == key


async def test_reauth_rejected_upload_leaves_the_entry_alone(hass, upload):
    # Spec criteria 5, 11
    entry = _existing_entry(hass)
    before = _snapshot(entry)
    key = _key()
    file_id = await upload(key)

    result = await entry.start_reauth_flow(hass)
    with patch_client("validate_access", side_effect=GeoDropsQueryError("403")):
        result = await _submit(hass, result, **{KEY_FILE: file_id})
    _assert_error(result, "reauth_confirm", {"base": "cannot_connect"})
    assert _snapshot(entry) == before

    result = await _submit(hass, result, **{KEY_FILE: file_id})
    await hass.async_block_till_done()
    assert result["reason"] == "reauth_successful"
    assert entry.data[KEY_JSON] == key


async def test_reauth_with_text_that_is_not_a_key(hass):
    # Spec edge case, in the re-authentication step
    entry = _existing_entry(hass)
    result = await _submit(
        hass, await entry.start_reauth_flow(hass), **{KEY_JSON: "not json"}
    )
    _assert_error(result, "reauth_confirm", {"base": "invalid_credentials"})
    assert FakeGeoDropsClient.created == []

    result = await _submit(hass, result, **{KEY_JSON: _key()})
    await hass.async_block_till_done()
    assert result["reason"] == "reauth_successful"


# --- Reconfigure -------------------------------------------------------------


async def test_reconfigure_with_nothing_filled_in_changes_nothing(hass):
    # Spec criteria 8, 11: no file and no paste keeps the stored key, and a
    # blank project id means that key's project
    stored = _key("my-ha-bigquery")
    entry = _existing_entry(hass, project="my-ha-bigquery", key=stored)
    before = _snapshot(entry)

    result = await entry.start_reconfigure_flow(hass)
    with patch_client("validate_access") as check:
        result = await _submit(hass, result)
        await hass.async_block_till_done()
    check.assert_awaited_once()
    assert result["reason"] == "reconfigure_successful"
    assert FakeGeoDropsClient.created == [("my-ha-bigquery", stored)]
    assert _snapshot(entry) == before


async def test_reconfigure_new_key_moves_to_that_keys_project(hass):
    # Spec criteria 8, 10: a blank project id means the new key's project
    entry = _existing_entry(hass, project="old-project", key=_key("old-project"))
    kept = probes_and_settings(entry)
    key = _key("new-project")

    result = await entry.start_reconfigure_flow(hass)
    result = await _submit(hass, result, **{KEY_JSON: key})
    await hass.async_block_till_done()
    assert result["reason"] == "reconfigure_successful"
    assert entry.data == {PROJECT: "new-project", KEY_JSON: key}
    assert entry.unique_id == "new-project"
    assert probes_and_settings(entry) == kept


async def test_reconfigure_with_uploaded_key(hass, upload, upload_dir):
    # Spec criteria 8, 12
    entry = _existing_entry(hass, project="old-project", key=_key("old-project"))
    key = _key("new-project")

    result = await entry.start_reconfigure_flow(hass)
    result = await _submit(hass, result, **{KEY_FILE: await upload(key)})
    await hass.async_block_till_done()
    assert result["reason"] == "reconfigure_successful"
    assert entry.data == {PROJECT: "new-project", KEY_JSON: key}
    assert entry.unique_id == "new-project"
    assert _held(upload_dir) == []


async def test_reconfigure_with_file_and_paste_asks_for_only_one(hass, upload):
    # Spec criterion 4, applied to reconfigure: neither key is silently picked
    entry = _existing_entry(hass, project="p", key=_key("p"))
    before = _snapshot(entry)
    key = _key("p", private_key="made-up-new")
    file_id = await upload(key)

    result = await entry.start_reconfigure_flow(hass)
    result = await _submit(hass, result, **{KEY_FILE: file_id, KEY_JSON: key})
    _assert_error(result, "reconfigure", {"base": "key_both"})
    assert _snapshot(entry) == before
    assert FakeGeoDropsClient.created == []

    result = await _submit(hass, result, **{KEY_FILE: file_id})  # criterion 5
    await hass.async_block_till_done()
    assert result["reason"] == "reconfigure_successful"
    assert entry.data == {PROJECT: "p", KEY_JSON: key}


async def test_reconfigure_blank_project_with_a_key_that_names_none(hass):
    # Spec edge case, in reconfigure: an entry set up before keys supplied the project
    entry = _existing_entry(hass, project="p", key='{"type":"old"}')
    before = _snapshot(entry)

    result = await _submit(hass, await entry.start_reconfigure_flow(hass))
    _assert_error(result, "reconfigure", {PROJECT: "project_required"})
    assert _snapshot(entry) == before
    assert FakeGeoDropsClient.created == []

    result = await _submit(hass, result, **{PROJECT: "p"})
    await hass.async_block_till_done()
    assert result["reason"] == "reconfigure_successful"
    assert _snapshot(entry) == before


@pytest.mark.parametrize(
    ("stored_key", "prefilled"),
    [
        (_key("my-ha-bigquery"), None),  # the key's own project: nothing to keep
        (_key("another-project"), "my-ha-bigquery"),  # typed in earlier
        ('{"type":"old"}', "my-ha-bigquery"),  # a key that names no project
        ("not json", "my-ha-bigquery"),
    ],
    ids=["keys-own", "override", "key-names-none", "key-unreadable"],
)
async def test_reconfigure_prefills_project_only_when_typed_in(
    hass, stored_key, prefilled
):
    # Spec criterion 9
    entry = _existing_entry(hass, project="my-ha-bigquery", key=stored_key)
    result = await entry.start_reconfigure_flow(hass)
    assert _suggested(result, PROJECT) == prefilled
    assert _suggested(result, KEY_JSON) is None  # the stored key is never shown


async def test_typed_project_survives_key_rotation_until_cleared(hass):
    # Spec criterion 9
    entry = _existing_entry(hass, project="billing-project", key=_key("my-ha-bigquery"))
    rotated = _key("my-ha-bigquery", private_key="made-up-new")

    result = await entry.start_reconfigure_flow(hass)
    # The form comes pre-filled, so a user who only supplies the key sends both.
    result = await _submit(
        hass, result, **{KEY_JSON: rotated, PROJECT: _suggested(result, PROJECT)}
    )
    await hass.async_block_till_done()
    assert result["reason"] == "reconfigure_successful"
    assert entry.data == {PROJECT: "billing-project", KEY_JSON: rotated}
    assert entry.unique_id == "billing-project"

    result = await entry.start_reconfigure_flow(hass)
    assert _suggested(result, PROJECT) == "billing-project"
    result = await _submit(hass, result)  # the user cleared the field
    await hass.async_block_till_done()
    assert result["reason"] == "reconfigure_successful"
    assert entry.data == {PROJECT: "my-ha-bigquery", KEY_JSON: rotated}
    assert entry.unique_id == "my-ha-bigquery"


async def test_reconfigure_to_another_entrys_project_by_key_aborts(hass):
    # Spec criterion 10
    entry = _existing_entry(hass, project="p", key=_key("p"))
    _existing_entry(hass, project="other", key=_key("other"))
    before = _snapshot(entry)

    result = await entry.start_reconfigure_flow(hass)
    result = await _submit(hass, result, **{KEY_JSON: _key("other")})
    assert result["type"] == data_entry_flow.FlowResultType.ABORT
    assert result["reason"] == "already_configured"
    assert _snapshot(entry) == before
    assert FakeGeoDropsClient.created == []


async def test_reconfigure_rejected_upload_leaves_the_entry_alone(
    hass, upload, upload_dir
):
    # Spec criteria 5, 11, 12
    entry = _existing_entry(hass, project="p", key=_key("p"))
    before = _snapshot(entry)
    key = _key("new-project")
    file_id = await upload(key)

    result = await entry.start_reconfigure_flow(hass)
    with patch_client("validate_access", side_effect=GeoDropsQueryError("403")):
        result = await _submit(hass, result, **{KEY_FILE: file_id})
    _assert_error(result, "reconfigure", {"base": "cannot_connect"})
    assert _snapshot(entry) == before
    assert _held(upload_dir) == []

    result = await _submit(hass, result, **{KEY_FILE: file_id})
    await hass.async_block_till_done()
    assert result["reason"] == "reconfigure_successful"
    assert entry.data == {PROJECT: "new-project", KEY_JSON: key}


# --- Review follow-ups -------------------------------------------------------


@contextmanager
def _reads_in(upload_dir):
    """Record every read of a file under `upload_dir` while the block runs."""
    reads = []

    def _spy(real):
        def _wrapper(self, *args, **kwargs):
            if self.is_relative_to(upload_dir):
                reads.append(self.name)
            return real(self, *args, **kwargs)

        return _wrapper

    with (
        patch.object(Path, "open", _spy(Path.open)),
        patch.object(Path, "read_bytes", _spy(Path.read_bytes)),
        patch.object(Path, "read_text", _spy(Path.read_text)),
    ):
        yield reads


@pytest.mark.parametrize(
    "content",
    [_key() + " " * MAX_KEY_BYTES, b"\xff\xfe\x00not utf-8"],
    ids=["too-large", "not-utf-8"],
)
async def test_rejected_upload_is_still_not_a_key_when_submitted_again(
    hass, upload, content
):
    # Spec edge case: the form sends the same upload again, and the answer
    # must stay "not a key", not turn into "choose the file again"
    file_id = await upload(content)
    result = await _submit(hass, await _start(hass), **{KEY_FILE: file_id})
    _assert_error(result, "user", {"base": "invalid_credentials"})

    result = await _submit(hass, result, **{KEY_FILE: file_id})
    _assert_error(result, "user", {"base": "invalid_credentials"})
    assert FakeGeoDropsClient.created == []

    await _finish(hass, await _submit(hass, result, **{KEY_FILE: await upload(_key())}))


async def test_key_file_with_a_byte_order_mark_is_accepted(hass, upload):
    # Spec edge case: a key saved by an editor that adds a UTF-8 BOM is still
    # UTF-8 JSON
    key = _key("my-ha-bigquery")
    file_id = await upload(b"\xef\xbb\xbf" + key.encode())

    result = await _submit(hass, await _start(hass), **{KEY_FILE: file_id})
    result = await _finish(hass, result)
    assert result["data"] == {PROJECT: "my-ha-bigquery", KEY_JSON: key}


async def test_oversized_upload_is_never_read(hass, upload, upload_dir):
    # Spec edge case: "an oversized file is not read into memory"
    result = await _start(hass)
    file_id = await upload(_key() + " " * MAX_KEY_BYTES)
    with _reads_in(upload_dir) as reads:
        result = await _submit(hass, result, **{KEY_FILE: file_id})
    _assert_error(result, "user", {"base": "invalid_credentials"})
    assert reads == []
    assert _held(upload_dir) == []

    # The same check does see a key of normal size being read.
    file_id = await upload(_key())
    with _reads_in(upload_dir) as reads:
        result = await _submit(hass, result, **{KEY_FILE: file_id})
    assert "geodrops-key.json" in reads
    await _finish(hass, result)


async def test_upload_that_cannot_be_read(hass, upload, upload_dir):
    # Spec edge case, extended: a file Home Assistant holds but can't read
    # gets the same "choose the file again" error, and is still deleted
    file_id = await upload(_key())
    result = await _start(hass)
    with patch.object(Path, "read_bytes", side_effect=OSError("made-up failure")):
        result = await _submit(hass, result, **{KEY_FILE: file_id})
    _assert_error(result, "user", {"base": "upload_missing"})
    assert FakeGeoDropsClient.created == []
    assert _held(upload_dir) == []

    await _finish(hass, await _submit(hass, result, **{KEY_FILE: await upload(_key())}))


async def test_upload_that_cannot_be_deleted_is_reported_without_details(
    hass, upload, upload_dir, caplog
):
    # Spec criterion 12: when Home Assistant can't remove the upload, say so,
    # but never where the file is or which upload it was
    key = _key("my-ha-bigquery")
    file_id = await upload(key)
    real_rmtree = shutil.rmtree

    def _fail_in_upload_dir(path, *args, **kwargs):
        if Path(path).is_relative_to(upload_dir):
            raise OSError(f"made-up failure removing {path}")
        return real_rmtree(path, *args, **kwargs)

    result = await _start(hass)
    with patch(
        "homeassistant.components.file_upload.shutil.rmtree",
        side_effect=_fail_in_upload_dir,
    ):
        result = await _submit(hass, result, **{KEY_FILE: file_id})
    assert _held(upload_dir) == ["geodrops-key.json"]  # the key is still on disk

    warnings = [
        record
        for record in caplog.records
        if record.levelno == logging.WARNING
        and record.name.startswith("custom_components.geodrops")
    ]
    assert len(warnings) == 1
    assert "could not delete" in warnings[0].getMessage()
    assert warnings[0].exc_info is None
    assert str(upload_dir) not in caplog.text
    assert file_id not in caplog.text
    assert "made-up failure" not in caplog.text

    # The key itself was read, so setup carries on.
    result = await _finish(hass, result)
    assert result["data"] == {PROJECT: "my-ha-bigquery", KEY_JSON: key}


async def test_error_text_naming_the_account_is_never_logged(
    hass, upload, upload_dir, caplog
):
    # Spec criterion 12: Google's error text can name the service account and
    # the project, and a library error could quote the key
    caplog.set_level(logging.DEBUG)
    key = _key(private_key="made-up-secret-in-the-key")
    account = json.loads(key)["client_email"]
    file_ids = []

    result = await _start(hass)
    for error, shown in (
        (
            GeoDropsQueryError(f"403 {account} lacks bigquery.jobs.create"),
            "cannot_connect",
        ),
        (GeoDropsAuthError(f"invalid_grant for {account}"), "invalid_auth"),
        (GeoDropsCredentialsError(f"private_key could not be loaded: {key}"), None),
    ):
        file_ids.append(await upload(key))
        if shown is None:
            with patch_client_init(error):
                result = await _submit(hass, result, **{KEY_FILE: file_ids[-1]})
            shown = "invalid_credentials"
        else:
            with patch_client("validate_access", side_effect=error):
                result = await _submit(hass, result, **{KEY_FILE: file_ids[-1]})
        _assert_error(result, "user", {"base": shown})

    assert "made-up-secret" not in caplog.text
    assert account not in caplog.text
    assert str(upload_dir) not in caplog.text
    assert "geodrops-key.json" not in caplog.text
    assert [file_id for file_id in file_ids if file_id in caplog.text] == []
