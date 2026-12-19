# Bridge 0.13: every installed model the reading Odoo user can read (contract)

Status: contract for 0.13.0, on every branch (15.0 to 20.0). Capability name: `any_installed_model_v1`
(in `supported_features`, HTTP `/health` and the channel's `health` op).

Owner rule (11 Dec, confirmed 18 Dec 2026): Odoo is the source of truth. What a user can see in Odoo can be
asked through STYD; only secrets stay hidden.

## 1. Which models

| Model | 0.13 |
|---|---|
| The 0.12 allow-list (`ORM_MODEL_ALLOWLIST`) | **unchanged**, byte for byte: same access (sudo on the token path's legacy mode, the member over the channel), same field rules (the 0.12 name rule included), same answers. |
| HR (`ORM_HR_FIELDS`) and timesheet lines | **unchanged**: member-only, over the channel, walled fields. |
| Any other installed model (custom modules, Studio `x_` models, any Odoo app) | readable, **never with sudo**: as the asking member over the channel; as the reporting user on the HTTP token path, whatever its read mode. Odoo's access rights, record rules and field groups decide. |
| Still refused (`model_not_allowed`) | models that only hold secrets (`ir.config_parameter`, `res.users.apikeys`, `auth_totp.device`, `certificate.key`), this module's own models (`styd.*`), HR outside the wall (`hr.*`, `resource.*`), abstract models and wizards (transient). |
| Not installed | `model_not_installed` (also for a name that is no model at all). |

When Odoo refuses the reading user (no read right on the model, or a field they may not read): HTTP **403**,
`{"ok": false, "error": "odoo_access_denied", "detail": ...}`; over the channel the same body with status 403.
0.12's `access_denied` (sale.report, purchase.report, product.supplierinfo) is unchanged. Record rules never
refuse: they leave out the records the user may not see.

`orm.models` / `GET /models` answer the 0.12 list as before. With `installed: true` (channel args) or
`?installed=1` (HTTP), every other model above follows, each `allowed` when the reading user may read it.

## 2. Fields of those models

`/fields` describes every field the reading user may see (Odoo's field groups), with the 0.12 keys, plus
`"hidden": "<kind>"` on a field that is not returned as is (below).

`search_read`:

- `fields` named: any field of any type. None named: every field of the 0.12 returnable types
  (char, text, html, integer, float, monetary, boolean, date, datetime, selection, many2one).
- many2one: `[id, name]`, the name read with the reading user's rights (Odoo itself names relations as the
  superuser); `[id, null]` when that user may not read the target record.
- one2many / many2many (named only; the links Odoo gives that user: every id up to 19, only the readable ones from 20): `{"count": n, "records": [[id, name], ...]}`, at most 100 pairs, names
  as above.
- Everything else as Odoo returns it.

`read_group`: as 0.12 (group_by, aggregates, order, offset, date buckets, context_tz, count_distinct), on the
model's real field metadata; many2one groups are named with the reading user's rights.

Domains: the 0.12 shape rules (operators, 25 leaves, 200 values, no dotted path), plus one2many / many2many
filtered by record ids (`in`, `not in`, `=`, `!=` with ids or `false`). A hidden field may not be filtered,
ordered, grouped or summed (`field_not_allowed`).

## 3. Hidden values (a hidden field never fails a read)

| Kind | Value returned | Fields |
|---|---|---|
| `secret` | `{"hidden": "secret"}` (never read) | a name holding, as whole words, `password`, `passwd`, `client_secret`, `api_key`, `private_key`, `access_token`, `refresh_token`, `signup_token`, `totp_secret`; `access_token` on any model; res.users `password`, `new_password`, `api_key_ids`, `totp_secret`, `signup_token`, `signup_url`, `oauth_access_token`, `totp_trusted_device_ids`; res.partner `signup_token`, `signup_url`; ir.mail_server `smtp_pass` and its SSL key and certificate; fetchmail.server `password`; payment.provider (payment.acquirer on 15) every field behind Settings' group and every text field a provider module adds; payment.token `provider_ref` (`acquirer_ref` on 15); iap.account `account_token`, mail.ice.server `credential`, mail.push.device `keys`, res.company `attendance_kiosk_key`; any relation to a model that only holds secrets; a related field whose target is one of these. |
| `code` | `{"hidden": "code"}` | `code` (Python) of base.automation, ir.actions.server, ir.cron. |
| `hr` | `{"hidden": "hr"}` | a field Odoo keeps for an HR group (for example the private address on res.users): HR is unchanged in 0.13. |
| `last4` | `"****1234"` | res.partner.bank `acc_number`, `sanitized_acc_number` (`account_number`, `sanitized_account_number` on Odoo 20); any char field named `acc_number`, `sanitized_acc_number`, `bank_acc_number`, `account_number`, `sanitized_account_number`, `bank_account_number`, `partner_bank_account_number` or holding the word `iban`; a bank account's name in a relation. |
| `file` | `{"hidden": "file", "size": "12.34 Kb"}` (`size` is `null` when Odoo gives no size; `false` when empty) | binary fields: never the bytes. STYD gives the Odoo link instead. |

No other name pattern is used: `require_signature`, `signature`, `share`, `payment_token_id`... are read as is.

## 4. Compatibility

- An old STYD on a 0.13 module: nothing it read changes (allow-listed models byte for byte; `orm.models`
  without `installed` unchanged). It ignores the new capability name.
- A new STYD on a 0.12 module: `any_installed_model_v1` is absent and a model outside the allow-list
  answers `model_not_allowed`, as before: say "update your Bridge to 0.13 to read this model".
- Updating stays optional for customers.
