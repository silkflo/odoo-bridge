# Speak To Your Database Odoo Bridge 0.12: self-hosted installation guide

This guide installs the module `styd_odoo_bridge` 0.12 on an Odoo server that you run yourself.
It covers install, pairing, the Reporting user, time zones, upgrade from 0.11.x and uninstall.

Every step below was checked against the module code and run on a test Odoo 18 server with fictional data.

## What you need

- Odoo 16.0, 17.0, 18.0, 19.0 or 20.0, Community or Enterprise, on a server you can reach with SSH.
- Odoo 15.0 stays on the 0.11 module. Version 0.12 is not built for it.
- A folder for custom addons that Odoo reads.
- An Odoo user with the **Administration: Settings** right (an Odoo administrator).
- A Speak To Your Database account.
- Outbound HTTPS from the Odoo server to `speaktoyourdatabase.com` (port 443). No inbound port is needed.
- Two or more Odoo cron workers (`max_cron_threads = 2` or more). One works, but see "Cron workers" below.

Odoo Online cannot run custom modules. Use an Odoo API key there. No module is needed.

On Odoo.sh, follow [INSTALL_ODOO_SH.md](INSTALL_ODOO_SH.md).

## Module name

The technical name is `styd_odoo_bridge`.

The module is read-only. It has no write path to your business records.

## 1. Copy the module to the server

Get the module for your Odoo version.
Unzip it. You get one folder named `styd_odoo_bridge`.

Copy it to the server:

```bash
scp -r ./styd_odoo_bridge YOUR_SERVER_USER@YOUR_SERVER_IP:/tmp/styd_odoo_bridge
```

Connect to the server:

```bash
ssh YOUR_SERVER_USER@YOUR_SERVER_IP
```

Move the folder into your custom addons directory:

```bash
sudo mkdir -p /opt/odoo/custom-addons
sudo rm -rf /opt/odoo/custom-addons/styd_odoo_bridge
sudo mv /tmp/styd_odoo_bridge /opt/odoo/custom-addons/styd_odoo_bridge
```

Replace:

- `YOUR_SERVER_USER` with your SSH user.
- `YOUR_SERVER_IP` with your server address.

The folder must contain `__manifest__.py` directly:

```text
/opt/odoo/custom-addons/styd_odoo_bridge/__manifest__.py
```

## 2. Add the folder to `addons_path`

Back up the Odoo config file:

```bash
sudo cp /etc/odoo/odoo.conf /etc/odoo/odoo.conf.backup
```

Show the current value:

```bash
grep '^addons_path' /etc/odoo/odoo.conf
```

Open the file:

```bash
sudo nano /etc/odoo/odoo.conf
```

Add the parent folder to `addons_path`:

```ini
addons_path = /usr/lib/python3/dist-packages/odoo/addons,/opt/odoo/custom-addons
```

Add `/opt/odoo/custom-addons`.
Do not add `/opt/odoo/custom-addons/styd_odoo_bridge`. Odoo scans a folder that contains modules.

Check the result:

```bash
grep '^addons_path' /etc/odoo/odoo.conf
```

Your paths may differ. Keep the paths you already have and add yours.

## 3. Set permissions

```bash
sudo chown -R odoo:odoo /opt/odoo/custom-addons
sudo chmod 755 /opt/odoo/custom-addons
sudo find /opt/odoo/custom-addons -type d -exec chmod 755 {} \;
sudo find /opt/odoo/custom-addons -type f -exec chmod 644 {} \;
```

This lets the `odoo` system user read every file.

## 4. Restart Odoo

```bash
sudo systemctl restart odoo.service
sudo systemctl status odoo.service --no-pager
```

## 5. Install the module

Option A, in Odoo:

1. Turn on developer mode.
2. Open **Apps**.
3. Click **Update Apps List**.
4. Search for `styd_odoo_bridge`.
5. Click **Activate**.

Option B, on the server:

```bash
sudo -u odoo /usr/bin/python3 /usr/bin/odoo --config /etc/odoo/odoo.conf -d YOUR_DATABASE -i styd_odoo_bridge --stop-after-init
sudo systemctl restart odoo.service
```

Replace `YOUR_DATABASE` with your database name.

A new install changes these things:

- The Bridge is off.
- No token exists.
- No Reporting user is chosen.
- The token reads use the mode **With the reporting user's own Odoo rights**.

Until a Reporting user is chosen, every read over the bridge token is refused. The outbound connection and Discuss do not use that token, so they are not affected.

## 6. Choose the Reporting user

The Reporting user is the Odoo user that Speak To Your Database reads as when it reads over the bridge token.
It is also the user that answers the directory and schema reads of the outbound connection.

Use a dedicated user. Give it only the read rights that answers may use.

The user must be:

- active,
- internal (not a portal user),
- not the superuser (OdooBot).

Odoo shows a warning when the Reporting user is an administrator.

Steps:

1. Open **Speak To Your Database → Connection Setup**.
2. Set **Bridge Enabled** to Yes.
3. Choose the **Reporting user**.
4. Click **Save Settings**.

The same two fields are in **Settings → Speak To Your Database**.

If **Only members of the STYD group** is on, the Reporting user must also be in the group **Speak To Your Database: member**.
Settings shows a warning when it is not.

The Connection Setup menu and the other menus of the module are visible to Odoo administrators only.

## 7. Pair with Speak To Your Database (no port to open)

With this path Odoo opens the connection out to Speak To Your Database.
You open no port, need no certificate and change no firewall rule.
It works on localhost, on a private network and on plain http.
The Discuss assistant needs this connection.

1. Open **Speak To Your Database → Connect without opening a port**.
2. If the page says the Bridge is off, click **Turn on the Bridge**.
3. Check the **Reporting user** field. It starts with the user you saved in step 6.
4. Click **Show pairing code**.
5. In Speak To Your Database, open **Settings → Connections → Connect without opening a port**.
6. Type the code there.
7. Wait. The Odoo page updates by itself every few seconds.

About the code:

- It has 8 characters, shown as `ABCD-EFGH`.
- It is valid for 15 minutes and works once.
- Never share it, not even in a screenshot. Whoever types it first connects their workspace to this Odoo.
- **Cancel the code** removes it.
- The pairing keeps the Reporting user that the page showed when you clicked **Show pairing code**.

After the code is typed, one of two things happens.

**Approved automatically.** This happens when Speak To Your Database sends a verified email for the person who typed the code, and that email is the email or the login of the administrator who showed the code.
The page shows **Connected without opening a port** and says that it was approved automatically.

**Waiting for your approval.** This happens in every other case.
The page shows the workspace name, who typed the code and the time.
The administrator who showed the code also gets the request in their Discuss chat with the assistant, with **Approve** and **Refuse** buttons.

1. Check the workspace name and who typed the code.
2. Click **Approve**, or **Refuse** if you did not type the code.

**Refuse** unpairs the workspace on both sides.

Until the pairing is approved, Odoo answers every request with `pairing_not_approved` and reads nothing.

To disconnect later, open the same page and click **Disconnect**.
The table at the bottom also has **Unpair**, **Rotate the secret** and **Remove an unpaired row**.

### The time shown on the pairing page

The times in the connected line and in the request box use the time zone of the Odoo user who looks at the page.
They show the zone after the time, for example `2026-12-11 14:42 CET`.

- A user with no time zone sees `UTC`.
- A zone with no short name is shown as an offset, for example `UTC+07`.
- The **Last contact** column of the table is always in UTC.

Set your zone in your Odoo user preferences (**Preferences → Time zone**).

### Unpair before copying a database

A pairing belongs to the database that showed the code.

- A copy made with Odoo's own tools (**Duplicate** in the database manager) gets a new database identity and never connects.
- On Odoo 16 and later, neutralizing a database also unpairs it, turns the Bridge off and deletes the token. This is what Odoo.sh does to its staging and development copies. The copy then never connects, even with web traffic and the Bridge turned on again. To use Speak To Your Database on the copy, pair it on purpose with its own code.

A copy made another way (`pg_dump` and restore, a disk or virtual machine snapshot) keeps the same identity.
The copy and the original would both connect as the same pairing.

Before you make such a copy:

1. In **Connect without opening a port**, choose the pairing in **Pairing** and click **Unpair**.
2. Make the copy.
3. In the original database, show a new pairing code, pair it again and approve it.

Pair the copy only if it should answer on its own, with its own code.

### Where the connection runs (no scheduled action needed)

One Odoo process holds the outbound connection for the database. Three things start it, and any one is enough:

- **A question from Speak To Your Database** (module 0.12 and later). If the connection is down when a question arrives, Speak To Your Database wakes it: it calls your Odoo's own address once, `POST <web.base.url>/styd_bridge/channel/wake`, signed with the pairing's secret. Odoo starts the connection at once and the question is answered a moment later. The call carries no data and gets none back.
- **The scheduled action** *Speak To Your Database: keep the outbound channel alive*, every minute, in a cron worker.
- **Web traffic.** Any page or call to Odoo checks the connection, at most once every 30 seconds in each Odoo process. The check runs in the background once Odoo has built the answer, so the page does not wait for it.

So the module works with cron workers turned off (`max_cron_threads = 0`) and on hosts that run scheduled actions late, such as Odoo.sh.

The wake needs no open port beyond your normal https site. It is sent only when `web.base.url` (**Settings → Technical → System Parameters**) is an `https://` address that Speak To Your Database can reach from the internet: set it to the address your users open and set `web.base.url.freeze` to `True` so Odoo keeps it. Your reverse proxy must pass `POST /styd_bridge/channel/wake` to Odoo like any other page. If your Odoo is not reachable from the internet, or its address is `http://`, nothing is sent and the scheduled action and web traffic start the connection as before.
Pairing, approval and **Turn on the Bridge** start the connection at once too.

When Odoo replaces the process that holds the connection (`limit_time_worker_cron`, `limit_request`, a memory limit, a restart):

- Another Odoo process that already stands by takes over within seconds.
- Otherwise the next web request starts it again, or the next scheduled action.

A request caught in the switch gets a `module_error` answer. Speak To Your Database retries it.

A database neutralized for testing (Odoo 16 and later: `odoo-bin neutralize`, Odoo.sh staging and development builds) never connects with the production pairing, whatever the traffic, and refuses a wake. See [Unpair before copying a database](#unpair-before-copying-a-database).

## 8. Choose how the bridge token reads

You can skip this section when you use only the outbound connection.

The bridge token is the other way to connect.
Speak To Your Database calls your Odoo's address with a token. Your Odoo must be reachable from the internet.
It serves AI apps only. Discuss needs the outbound connection.

Open **Settings → Speak To Your Database → Token path reads** and choose a mode:

| Mode | Business reads run as |
|---|---|
| With the reporting user's own Odoo rights | The Reporting user. Odoo's access rights and record rules apply. A read it may not do is refused. A new install starts here. |
| With each person's own Odoo rights | The person who asks, with a signed request. An administrator's reads run as the Reporting user. Needs **Only members of the STYD group**. |
| As before | The module reads with sudo in the Reporting user's companies, without Odoo's rights. An upgrade from 0.11 keeps this. |

HR is never read over the bridge token, in any mode.

For **With each person's own Odoo rights**:

1. Turn on **Only members of the STYD group**.
2. Choose the mode and save.
3. Copy the **Member signing key** shown right after saving. It is shown once.
4. Paste it in Speak To Your Database.

**Regenerate** makes a new key and the old one stops working at once.

### Generate the token

1. Open **Speak To Your Database → Connection Setup**.
2. Set **Bridge Enabled** to Yes and choose the **Reporting user**.
3. Click **Generate Token**.
4. Copy the token. It is shown once. Odoo keeps only a hash of it.
5. In Speak To Your Database, open **Settings → Connections** and create an **Odoo Bridge** connection.
6. Paste the token and enter your Odoo base URL.
7. Click **Test connection**, then **Save connection**.

**Rotate Token** replaces the token. Update Speak To Your Database with the new one.
**Revoke Token** clears the token and turns the Bridge off.

### Health check

If the server hosts several databases, keep the `X-Odoo-Database` header.

```bash
curl -H "Authorization: Bearer YOUR_TOKEN" -H "X-Odoo-Database: YOUR_DATABASE" http://127.0.0.1:8069/styd_bridge/v1/health
```

The answer starts with `"ok": true`.
It also gives `module_version`, `token_read_mode`, `styd_group_restricted` and `timezone`.

`/health` answers even when no Reporting user is chosen.

### Answers you may see

| Status | `error` | Meaning |
|---|---|---|
| 401 | `unauthorized` | The token is missing or wrong. |
| 403 | `bridge_disabled` | The Bridge is off. Turn it on in Connection Setup. |
| 409 | `bridge_token_missing` | The Bridge is on, but no token exists. Click **Generate Token**. |
| 400 | `reporting_user_missing` | No Reporting user is chosen. Choose one in Settings. |
| 400 | `reporting_user_invalid` | The Reporting user is archived, a portal user or the superuser. |
| 403 | `reporting_user_not_in_group` | **Only members of the STYD group** is on and the Reporting user is not in the group. |
| 403 | `access_denied` | Odoo's rights do not allow this read for the Reporting user. |
| 504 | `read_timeout` | A read ran longer than 19 seconds and was stopped. |

The `409` is a setup state, not a server error.
Before 0.12 the same answer was `500`.

The time zone in `/health` is the Reporting user's time zone.
If that user has none, it is the time zone of the user's company, then of the main company, then `UTC`.

## 9. Upgrade from 0.11.x

Do these steps on the server.

1. Back up your database.
2. Replace the module folder with the 0.12 folder (step 1).
3. Set permissions (step 3).
4. Upgrade the module:

```bash
sudo -u odoo /usr/bin/python3 /usr/bin/odoo --config /etc/odoo/odoo.conf -d YOUR_DATABASE -u styd_odoo_bridge --stop-after-init
```

5. Restart Odoo:

```bash
sudo systemctl restart odoo.service
```

What stays as it was:

- The pairing stays approved. You do not pair again.
- The bridge token stays valid. You do not paste a new one.
- The token read mode stays **As before**. The upgrade stores no mode.
- The channel reconnects by itself after the restart.

What changes:

- **Connector Owner** is now called **Reporting user**. It is the same field.
- The three report models (`sale.report`, `purchase.report`, `product.supplierinfo`) are read as the Reporting user. With no usable Reporting user they answer `model_not_allowed`. Choose a Reporting user (step 6).
- Every read over the bridge token stops after 19 seconds (`read_timeout`).
- The user directory lists internal users only. Portal users are no longer listed.
- Odoo's scheduled job for the channel is not rewritten by an upgrade.

After the upgrade you can choose another mode (step 8). The upgrade never changes it for you.

Upgrading from 0.9.x or older: the upgrade hashes the old plain-text token in place.
Your Speak To Your Database connection keeps working with the same token.
After that the token can no longer be read back from Odoo.

## 10. Uninstall

Do these steps in order.

1. Open **Speak To Your Database → Connect without opening a port**.
2. Click **Disconnect** (or choose the pairing and click **Unpair**).
3. Open **Apps**, find the module and click **Uninstall**.
4. Remove the `styd_odoo_bridge` folder from the server, if you want.

Step 2 tells Speak To Your Database. Uninstalling alone does not.
Without it, Speak To Your Database keeps the pairing and shows the connection as offline.

Uninstall removes:

- the module's tables, including the pairing and its secret,
- every `styd_odoo_bridge.*` system parameter (the Bridge switch, the token hash, the read mode, the Reporting user, the channel and Discuss settings),
- the menus, the scheduled job, the group **Speak To Your Database: member** and the assistant's contact.

The bridge token stops working at once.

Uninstall removes nothing in Discuss:

- The assistant's past chats and messages stay as history.
- The pairing messages stay, but their **Approve** and **Refuse** buttons do nothing.
- The assistant's contact is removed with the module. Its old messages show no author.
- Files attached to answers (CSV files) stay in Odoo.

A reinstall starts clean: the Bridge is off, no token exists, the read mode is **With the reporting user's own Odoo rights** and no Reporting user is chosen.
