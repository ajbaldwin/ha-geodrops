# Spec: simpler Google Cloud setup

## Problem

First-time setup is six Google Cloud console steps, then two fields: a project id copied by hand, and a multi-line JSON key pasted into a text area, which goes wrong easily on a phone. The key file already names its project (`project_id`), and Home Assistant can take the file as an upload.

## Scope and non-goals

- In scope: the credential steps `user`, `reauth_confirm` and `reconfigure`, their strings, `"dependencies": ["file_upload"]` in `manifest.json`, the README, and the matching rows of `docs/QUALITY_SCALE.md`.
- Out of scope: the probe steps and the options flow (separate spec), other ways to authenticate, changes to `aiogeodrops`, raising the minimum Home Assistant (2026.3.0) or the test pin, new Python dependencies.
- No stored-data change. An entry still holds `project_id` and `credentials_json`, and its unique id is still the project the queries bill to, so existing entries need no migration.
- Checked: `FileSelector` and `process_uploaded_file` exist in Home Assistant 2026.3.0. hassfest fails an integration that imports `file_upload` without declaring it; HACS validation ignores that key. The existing flow tests pass on the pinned test version with the dependency declared.

## Behavior

The forms offer **Key file** (upload, `.json`), **Key JSON** (paste, as today) and **Project id** (optional).

1. Setup with only an uploaded key file reaches the probe step, and the entry's project id and unique id are the key's `project_id`.
2. Setup with only pasted key JSON does the same.
3. If Project id is filled in, queries bill to that project instead of the key's, and it becomes the entry's project id and unique id. Spaces around it are ignored.
4. With neither a file nor pasted JSON, the form comes back with an error asking for one. With both, it comes back with an error asking for only one. Neither key is silently picked.
5. After any error the user can fix the cause and submit again without choosing the file again (for example when the role was not yet granted).
6. Setup aborts with "already configured" when the resulting project already has an entry, before a probe is asked for.
7. Re-authentication offers the same upload and paste fields under rule 4, and keeps the entry's project, probes and settings.
8. Reconfigure offers all three fields, all optional. No file and no paste keeps the stored key. A blank Project id means the project of the key in use (new or stored).
9. In Reconfigure, Project id is pre-filled only when the entry's project is not its stored key's own project. A project the user typed earlier therefore survives a key rotation until they clear the field.
10. Reconfigure to a project that another entry uses aborts and changes nothing. Otherwise the entry's project id and unique id follow rules 3 and 8, and probes and settings are kept.
11. On every path the key is checked with a live BigQuery call before anything is saved, as today.
12. After a submit that includes an upload, the file is gone from Home Assistant's temporary directory whether the key was accepted or not. Neither the key's contents nor the file's path is ever logged.
13. Every field has a label and help text (`data_description`) in each step, and `strings.json` equals `translations/en.json`.
14. README "Prerequisites" gains a copy-paste `gcloud` block, placed above the console steps, which stay as the manual route. Pasted into Cloud Shell it: reads the project id, service-account name and key file name from variables at the top (placeholders only, such as `my-ha-bigquery`); creates the project only if it is missing; enables the BigQuery API; creates the service account only if it is missing; grants it `roles/bigquery.jobUser` on that project and nothing else; then creates one JSON key as the last command. It never prints the key, and a failed step stops the rest without closing the shell (`&&` chain, no `set -e`).
15. The README then says how to download the key from Cloud Shell, and to delete it there and on the user's device once setup succeeds. "Configuration", "Rotating the key or changing project", "Keeping the key safe" and the "Could not query BigQuery" entry describe upload or paste and the optional project id; no step tells the user to note the project id.

## Edge and failure cases

- Key has no `project_id` and Project id is blank: an error on the Project id field asks for it. With Project id filled in, setup works as it does today.
- Upload is not UTF-8 JSON, is over 64 KiB (a real key is under 3 KB), or is JSON but not a service-account key: one error, "not a service-account key" (`invalid_credentials`, reworded). An oversized file is not read into memory. Home Assistant's own upload limit is 100 MB (`file_upload/__init__.py:31` in 2026.3.0) and can't be lowered here.
- Home Assistant no longer has the upload (`process_uploaded_file` raises `ValueError`, lines 43-49): an error asks the user to choose the file again.
- Project id differs from the key's project: allowed, since that is what the field is for. A wrong value fails the live check with the existing `cannot_connect` text.
- Upload lifetime: the browser uploads on file choice, before submit, to `<tmp>/home-assistant-file_upload/<id>/` (directory mode `0700`, line 83). It is removed when the flow reads it (lines 51-55), when the frontend asks for its deletion (lines 202-220; assumed to happen when the user clears the field) and when Home Assistant stops (lines 88-92).
- Residual risk, low: a user who chooses a file and then closes the dialog leaves the key in that directory until Home Assistant stops. The flow never learns the upload id, so it can't remove it. This is the same host and user as `.storage`, where the key is kept unencrypted anyway. The README says so.
- `gcloud`: key creation is the one step that is not idempotent; each run adds a key (Google allows 10 per service account). The README says how to list and delete old keys. The placeholder project id will usually be taken, so the README tells the user to change it first.

## Open questions

1. File and paste both given: error, or let the upload win? Recommend the error. It costs one more submit but never ignores a key the user supplied.
2. Rule 5 keeps the uploaded key in the flow's memory until the flow ends. Recommend yes. The flow already holds the key between its two steps; without this, every failed check means choosing the file again.
3. Reconfigure pre-fill: rule 9, or always show the current project as today? Recommend rule 9. Always pre-filling is familiar, but a key from a new project would keep billing the old project until the field is edited.
4. Re-authentication with a key from a different project: keep the entry's project, or follow the key? Recommend keep. Re-authentication stays a key swap; moving projects stays in Reconfigure.
5. Should the README lead with the `gcloud` block or the console steps? Recommend `gcloud` first. It is faster, but assumes the user will paste into a shell.
6. Does a new project need a billing account for these queries? Not verified, and the README is silent today. Recommend the block does not attach one, and the README states what you know to be true.
7. Organisation accounts can block key creation by policy (not verified here). Recommend one Troubleshooting line saying so, rather than working around it.
