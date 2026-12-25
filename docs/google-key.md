# Managing your Google key

To create your first key, see
[Create your Google key](../README.md#create-your-google-key) in the README.

- [Replace the key or change project](#replace-the-key-or-change-project)
- [Where the key is stored](#where-the-key-is-stored)
- [Limit what a key can cost](#limit-what-a-key-can-cost)
- [Delete old keys](#delete-old-keys)
- [Bill a different project](#bill-a-different-project)

## Replace the key or change project

1. Go to **Settings → Devices & services → GeoDrops**, open the ⋮ menu and
   choose **Reconfigure**.
2. Upload or paste the new key. To keep the current key, leave both key fields
   empty.
3. Leave the project id blank to use the key's own project. If you typed one in
   before, it is filled in for you; clear it to go back to the key's project.

Your probes and settings are kept.

**If Google stops accepting the key** (it was deleted or revoked, or its
service account was disabled), polling stops and GeoDrops asks you to
re-authenticate on the Devices & services page. Choose **Reconfigure** there
and give it a new key. The project stays the same.

A permission error, such as a missing BigQuery Job User role, is different.
GeoDrops keeps retrying and recovers on its own once you fix the role.

## Where the key is stored

Home Assistant stores the key unencrypted in
`/config/.storage/core.config_entries`. That file is included in backups.
Anyone who can read your configuration directory or a backup can use the key.

With only the BigQuery Job User role, the key can run queries billed to your
project and nothing else. The risk is cost, not your data. If a key may have
leaked, delete it on the service account's **Keys** tab, then give Home
Assistant a new one.

An uploaded key file is held in Home Assistant's temporary directory, which
only Home Assistant's own user can read. It is deleted when you submit the
form, whether or not the key is accepted. If you choose a file and close the
dialog without submitting, the copy stays until Home Assistant next stops
cleanly. After a crash or power loss, it stays until the first upload after
Home Assistant starts again, or until the system's temporary directory is
cleared.

## Limit what a key can cost

If your project has no billing account, Google can't charge you. Queries stop
once the month's free 1 TiB is used up.

If it has one, set a daily quota in the [GCP Console](https://console.cloud.google.com/): IAM
& Admin → Quotas, BigQuery API, *Query usage per day*. About 30 GiB a day
matches BigQuery's free tier of 1 TiB a month.

## Delete old keys

Each run of the `gcloud` block creates another key, and Google allows 10 per
service account. In a new shell, paste the block's four variable lines first.

List your keys:

```bash
gcloud iam service-accounts keys list --iam-account "$SA_EMAIL" --managed-by=user
```

Delete one:

```bash
gcloud iam service-accounts keys delete KEY_ID --iam-account "$SA_EMAIL"
```

Go by the creation times: Home Assistant holds the key you gave it last. If you
delete that one, polling stops until you give it a new key.

## Bill a different project

Queries run, and are billed, in the project the key was made in. To use another
project of yours, enter its id in **GCP project id (optional)** and give the
service account the BigQuery Job User role there. Never enter GeoDrops' project.
