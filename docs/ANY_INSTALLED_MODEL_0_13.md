# Bridge 0.13: every installed model the reading Odoo user can read (contract)

Status: contract for 0.13.0, on every branch (15.0 to 20.0). Capability names: `any_installed_model_v1`
and `owner_rule_v1` (in `supported_features`, HTTP `/health` and the channel's `health` op).

Owner rule (11 Dec, confirmed 18 Dec 2026): Odoo is the source of truth. What a user can see in Odoo can be
asked through STYD; only secrets stay hidden.

## 1. Which models

| Model | 0.13 |
|---|---|
| The 0.12 allow-list (`ORM_MODEL_ALLOWLIST`) | same access as 0.12 (sudo on the token path's legacy mode, the member over the channel, the read modes of 0.12). Field rules: **without** `"rules": "owner_v1"`, 0.12's, byte for byte (an older STYD); **with** it, the 0.13 rules of sections 2 and 3 ([section 1b](#1b-the-owners-rule-on-the-allow-listed-models-owner_rule_v1)). |
| HR (`ORM_HR_FIELDS`) and timesheet lines | **unchanged**: member-only, over the channel, walled fields. |
| Any other installed model (custom modules, Studio `x_` models, any Odoo app) | readable, **never with sudo**: as the asking member over the channel; as the reporting user on the HTTP token path, whatever its read mode. Odoo's access rights, record rules and field groups decide. |
| Still refused (`model_not_allowed`) | models that only hold secrets (`ir.config_parameter`, `res.users.apikeys`, `auth_totp.device`, `certificate.key`), this module's own models (`styd.*`), HR outside the wall (`hr.*`, `resource.*`), abstract models and wizards (transient). |
| Not installed | `model_not_installed` (also for a name that is no model at all). |

When Odoo refuses the reading user (no read right on the model, or a field they may not read): HTTP **403**,
`{"ok": false, "error": "odoo_access_denied", "detail": ...}`; over the channel the same body with status 403.
0.12's `access_denied` (sale.report, purchase.report, product.supplierinfo) is unchanged. Record rules never
refuse: they leave out the records the user may not see.

## 1b. The owner's rule on the allow-listed models (`owner_rule_v1`)

The owner's rule is one rule for every model: what a user can see in Odoo, STYD reads, and only secrets stay
hidden (bank numbers by their last 4). A STYD that knows it sends `"rules": "owner_v1"`:

- channel: in the args of `orm.search_read`, `orm.read_group`, `orm.fields`;
- HTTP: in the body of `POST /search-read` and `POST /read-group`, `?rules=owner_v1` on `GET /models/<model>/fields`.

With it, an allow-listed model (not HR) answers with the field and value rules of sections 2 and 3: the secret
rule of section 3 (whole words, Odoo's Settings group, the named fields), hidden markers, bank numbers as their
last 4 (bank account names in relations too), files as `{"hidden": "file", "size": ...}`, one2many / many2many as
`{"count", "records"}`, many2one names read in the read's own access mode. 0.12's name rule (`reset`, `signup`,
`oauth`, `auth`...) and its refusal of text, file and relation fields are gone for that request.

What does not change with it: who reads (sudo where 0.12 reads with sudo, the member's or the reporting user's
own rights elsewhere, the read mode of the token), the company scoping, HR (`ORM_HR_FIELDS` models, timesheet
lines and pay on analytic lines keep their walls), and 0.12's `access_denied`. Another value of `rules`:
`rules_invalid` (400). No `rules`, or `null`: 0.12's answer, byte for byte. Models outside the allow-list always
get the 0.13 rules, with or without it.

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
| `secret` | `{"hidden": "secret"}` (never read) | a char, text, html or binary field Odoo restricts to Settings: every group of its `groups` is `base.group_system` or a group that implies it (Odoo's own boundary: the field definition, not its name); a name holding, as whole words, `password`, `passwd`, `client_secret`, `api_key`, `private_key`, `access_token`, `refresh_token`, `signup_token`, `totp_secret`; `access_token` on any model; res.users `password`, `new_password`, `api_key_ids`, `totp_secret`, `signup_token`, `signup_url`, `oauth_access_token`, `totp_trusted_device_ids`; res.partner `signup_token`, `signup_url`; ir.mail_server `smtp_pass` and its SSL key and certificate; fetchmail.server `password`; payment.provider (payment.acquirer on 15) every field behind Settings' group and every text field a provider module adds; payment.token `provider_ref` (`acquirer_ref` on 15); iap.account `account_token`, mail.ice.server `credential`, mail.push.device `keys`, res.company `attendance_kiosk_key`; any relation to a model that only holds secrets; a related field whose target is one of these. |
| `code` | `{"hidden": "code"}` | `code` (Python) of base.automation, ir.actions.server, ir.cron. |
| `hr` | `{"hidden": "hr"}` | a field Odoo keeps for an HR group (for example the private address on res.users): HR is unchanged in 0.13. |
| `last4` | `"****1234"` | res.partner.bank `acc_number`, `sanitized_acc_number` (`account_number`, `sanitized_account_number` on Odoo 20); any char field named `acc_number`, `sanitized_acc_number`, `bank_acc_number`, `account_number`, `sanitized_account_number`, `bank_account_number`, `partner_bank_account_number` or holding the word `iban`; a bank account's name in a relation. |
| `file` | `{"hidden": "file", "size": "12.34 Kb"}` (`size` is `null` when Odoo gives no size; `false` when empty) | binary fields: never the bytes. STYD gives the Odoo link instead. |

No other name pattern is used: `require_signature`, `signature`, `share`, `payment_token_id`... are read as is.

### The Settings group rule (Odoo's own boundary)

Odoo itself marks a field as Settings-only with `groups="base.group_system"`. Every such char, text, html or
binary field found on the lab databases (Odoo 15 to 20, every module installed there: 105 to 166 modules a
version) is a credential or technical setup: SMTP login and password and its SSL key, OAuth tokens and URIs of
the mail servers, IAP and Google Places keys, page and view passwords, server-action and cron code, the SFU
server of Discuss, payment callbacks, passkey keys, the Jordan e-invoicing secret. None is a business value, so
the rule is closed: such a field is a secret, whatever its name and module. A field readable by any other group
too (`base.group_system,base.group_user`), or excluded with `!`, is not this rule. Groups that imply Settings
count as Settings. Server code (`code` of ir.actions.server, ir.cron) keeps its `code` marker. The list of fields
per version is in the 0.13 release report.

## 4. Compatibility

- An old STYD on a 0.13 module: nothing it read changes (allow-listed models byte for byte, as it sends no
  `rules`; `orm.models` without `installed` unchanged). It ignores the new capability names.
- A new STYD sends `"rules": "owner_v1"` only when `owner_rule_v1` is in `supported_features`: a 0.12 module, or
  a 0.13.0 build without it, answers with 0.12's rules on the allow-listed models.
- A new STYD on a 0.12 module: `any_installed_model_v1` is absent and a model outside the allow-list
  answers `model_not_allowed`, as before: say "update your Bridge to 0.13 to read this model".
- Updating stays optional for customers.
