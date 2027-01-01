# Bridge 0.13: every installed model the reading Odoo user can read (contract)

Status: contract for 0.13.0, on every branch (15.0 to 20.0); 0.14: one list of secrets for every read (section 5). Capability names: `any_installed_model_v1`
and `owner_rule_v1` (in `supported_features`, HTTP `/health` and the channel's `health` op).

Owner rule (11 Dec, confirmed 18 Dec 2026, no exception): Odoo is the source of truth. What a user can see in
Odoo can be asked through STYD; only secrets stay hidden. 0.13.1 applies it to HR (section 1c).

## 1. Which models

| Model | 0.13 |
|---|---|
| The 0.12 allow-list (`ORM_MODEL_ALLOWLIST`) | same access as 0.12 (sudo on the token path's legacy mode, the member over the channel, the read modes of 0.12). Field rules: **without** `"rules": "owner_v1"`, 0.12's, but for the field names (0.14, section 5; an older STYD); **with** it, the 0.13 rules of sections 2 and 3 ([section 1b](#1b-the-owners-rule-on-the-allow-listed-models-owner_rule_v1)). |
| The 0.12 HR list (`ORM_HR_MODELS`) and timesheet lines | read like any installed model, as the asking Odoo user, every field Odoo lets that user read ([section 1c](#1c-hr-0131)). 0.14: with or without `"rules": "owner_v1"` (0.13.1: only with it). |
| Any other installed model (custom modules, Studio `x_` models, any Odoo app; 0.13.1: HR too, `hr.employee`, `hr.contract`, `hr.version`, `resource.calendar`...) | readable, **never with sudo**: as the asking member over the channel; as the reporting user on the HTTP token path, whatever its read mode. Odoo's access rights, record rules and field groups decide. |
| Still refused (`model_not_allowed`) | models that only hold secrets (`ir.config_parameter`, `res.users.apikeys`, `auth_totp.device`, `certificate.key`), this module's own models (`styd.*`), abstract models and wizards (transient). |
| Not installed | `model_not_installed` (also for a name that is no model at all). |

When Odoo refuses the reading user the model (Odoo's own search as that user raises; the bridge checks no access
right of its own first, 0.13.1): HTTP **403**,
`{"ok": false, "error": "odoo_access_denied", "detail": ...}`; over the channel the same body with status 403.
A **field** the reading user may not read (its field groups, or Odoo's refusal when it is read) never fails the
read (0.13.1): named, it comes back as `{"hidden": "odoo_access_denied"}`, the other fields as Odoo reads them.
0.12's `access_denied` (sale.report, purchase.report, product.supplierinfo) is unchanged. Record rules never
refuse: they leave out the records the user may not see.

## 1b. The owner's rule on the allow-listed models (`owner_rule_v1`)

The owner's rule is one rule for every model: what a user can see in Odoo, STYD reads, and only secrets stay
hidden (bank numbers by their last 4). A STYD that knows it sends `"rules": "owner_v1"`:

- channel: in the args of `orm.search_read`, `orm.read_group`, `orm.fields`;
- HTTP: in the body of `POST /search-read` and `POST /read-group`, `?rules=owner_v1` on `GET /models/<model>/fields`.

With it, an allow-listed model answers with the field and value rules of sections 2 and 3: the secret
rule of section 3 (whole words, Odoo's Settings group, the named fields), hidden markers, bank numbers as their
last 4 (bank account names in relations too), files as `{"hidden": "file", "size": ...}`, one2many / many2many as
`{"count", "records"}`, many2one names read in the read's own access mode. 0.12's name rule (`reset`, `signup`,
`oauth`, `auth`...) and its refusal of text, file and relation fields are gone for that request.

What does not change with it: who reads (sudo where 0.12 reads with sudo, the member's or the reporting user's
own rights elsewhere, the read mode of the token), the companies (0.14: section 6), and 0.12's `access_denied`. 0.13.1: no
wall either (section 1c): timesheet lines and their amounts are read as the asking Odoo user, never sudo. Another value of `rules`:
`rules_invalid` (400). No `rules`, or `null`: 0.12's answer, but for the field names (0.14, section 5). Models outside the allow-list always
get the 0.13 rules, with or without it.

## 1c. HR (0.13.1)

With `"rules": "owner_v1"`, and since 0.14 without it too, HR is read like every installed app: as the asking Odoo user (the member over the
channel, the reporting user on the HTTP routes, never sudo), with every field and record Odoo gives that user.

- The 0.12 HR models (`hr.employee.public`, `hr.leave`, `hr.attendance`, ...) leave their walled field lists;
  the other HR models (`hr.employee` with its private fields, `hr.contract`, `hr.version`, `resource.calendar`,
  any `hr.*` or `resource.*` model) are served like every installed model, with or without the flag.
- An HR officer reads what Odoo shows an HR officer (private address, contracts, every time off and attendance).
  An employee reads their own card; a field Odoo keeps for HR officers comes back as
  `{"hidden": "odoo_access_denied"}`.
- Timesheet lines: no field list and no "journal items only" rule for the amount; read as the asking user.
- Discuss: HR is answered in any conversation, and record links may point to HR records (the asker's rights
  decide which are linked).
- Secrets stay hidden as everywhere (section 3).
- `orm.models` / `GET /models` without `"installed": true`: the list of 0.12, unchanged (no HR model on the token path).

`orm.models` / `GET /models` answer the 0.12 list as before. With `installed: true` (channel args) or
`?installed=1` (HTTP), every other model above follows, each `allowed` when the reading user may read it.

## 2. Fields of those models

`/fields` (`GET /models/<model>/fields`, channel `orm.fields`) lets Odoo decide, as the reads do (0.13.1):

- the model is described when Odoo's own search as the reading user (limit 1) does not raise; else **403**
  `odoo_access_denied`. No access-rights check of the bridge's own first: Odoo itself lets every internal user
  search `hr.employee` (each employee's public card), so an ordinary user gets its fields;
- **every** field of the model is listed, with the 0.12 keys: the ones Odoo's `fields_get` gives that user as
  Odoo describes them, and the others (field groups the user is not in), plus any field Odoo refuses when one
  record that user sees is read, with `"hidden": "odoo_access_denied"`: never dropped, never a failure. Such a
  field is described from its definition only (label, type, relation), never from its values;
- a secret keeps its own marker (`secret`, `last4`, `code`, `file`, below), before `odoo_access_denied`.

This applies to every installed model, and to the allow-listed and HR models with `"rules": "owner_v1"`;
without the flag those keep their 0.12 description. `GET /models?installed=true` (`orm.models` with
`"installed": true`) marks each model `"allowed"` as Odoo's own search answers, HR models included.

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
| `odoo_access_denied` | `{"hidden": "odoo_access_denied"}` | 0.13.1: a named field the reading Odoo user may not read (Odoo's field groups, or Odoo's refusal when it is read). Not a secret: a user Odoo lets read it gets its value. |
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
## 5. One list of secrets for every read (0.14)

Before 0.14, a read without `"rules": "owner_v1"` on an allow-listed model was refused as a whole when one field
name held a word such as `reset`, `token`, `oauth` or `auth`. That name rule is gone, for every caller:

- **One list** (`SECRET_FIELDS` in `models/bridge_orm_any.py`): exact names, model by model, plus the short word list
  and the Settings group rule of section 3. Every road uses it, with or without `rules`.
- **A secret that is named is left out and said**, never a refused read: `{"hidden": "secret"}` in the row, the other
  fields as Odoo reads them. No field named: the hidden ones are not in the answer. `/fields` and `orm.fields` list a
  hidden field with `"hidden": "<why>"` and `"groupable": false`, without `rules` too.
- **A secret is still refused** (`field_not_allowed`) as a filter, a sort, a group or a sum: its value could be guessed
  that way. A link to a bank account may not be filtered by text (Odoo would look in the full numbers), nor, on Odoo 19
  and 20, by `like` / `ilike` with a number (Odoo turns it into text there); by id it may.
- **By a linked record**: a field that copies a secret, also of the same model under another name
  (`parent_id.signup_token`), is that secret. A relation to a model that only holds secrets is one too.
- **Bank accounts** are named by their last 4 everywhere, also `display_name` and the groups of a read without `rules`.
- **Added to the list**: calendar tokens, payment terminals (`pos.payment.method`, `pos_mercury.configuration`),
  provider keys that Odoo gives no group on some versions (`payment.provider`: Worldline, Razorpay, Paymob),
  e-invoicing keys, website tool keys, the attendance kiosk's address, the two-factor set-up screen, and the settings
  screen's copies. New model never read: `res.users.identitycheck`.
- **Not on the list**: client ids, merchant numbers, public keys, customer references: business data, as Odoo's rights
  decide.

What moves for an old STYD (no `rules`): a read that was refused now answers; a hidden field is described and marked
instead of missing; HR and timesheets are read as the asking Odoo user (section 1c). The allow-list is unchanged for it. The names are checked on every
version by `tests/test_field_names_0_14.py` with `tests/data/odoo_field_names.json`.

### A customer's own text field that holds a key

A char or text field that Odoo does not know (added in Studio or by a custom module) is hidden value by value
(`models/bridge_orm_keys.py`, the same words and limits as STYD's own server): its **name** ends like a key's
(`x_token`, `x_secret`, `x_api_token`, `x_webhook_secret`...) **and** the **value** looks like a made-up key. A queue
number in a field called `x_token` is read.

- In a row: `{"hidden": "secret"}` for that value only. As a group: `hidden: secret (key 1a2b3c4d)`, the count unchanged.
- In a filter: `=`, `!=`, `in`, `not in` with whole values that do not look like a key, or `false`. A part of the value
  (`like`, `ilike`, `>`...) answers `field_not_allowed`.
- Five short names count as key names too, exactly these: `x_shopify_key`, `x_key`, `x_tokens`, `x_secret_code`,
  `x_license_key`. (STYD's own server does not have them: the module is the one that hides these.)
- An HTML field is checked like a text, on what it shows without its tags.
- When the field that gives a model's records their name (`_rec_name`) is itself such a key, or a secret of the list,
  `display_name`, its copies and the links to these records follow the same rule: `{"hidden": "secret"}` for the name,
  `[id, "hidden: secret"]` for a link or a group. They are filtered by id, never by text.
- A filter whose value begins with `hidden: secret` is refused (`field_not_allowed`): it would find nothing, which reads
  as "there is none".

### Known limits

- A short key, a key made of plain words, or one in a field with an ordinary name is not recognised.
- A business value with letters, digits and dashes (a licence number, a random reference) in a field named like a key is
  hidden: a licence key looks the same.
- A calculated field that builds its text from a key (a label) is not recognised as its copy. A record's own name is
  checked when its model has such a field.
- A field Odoo keeps from this user (its field groups) that is named in a read comes back as Odoo's refusal
  (`{"hidden": "odoo_access_denied"}`). An employee's public card is read as Odoo gives it.
- A filter Odoo cannot apply (it would answer every record) is refused, `operator_not_allowed`: a customer's balance
  (`credit`, `debit`) with an operator Odoo ignores, a ledger that does not exist (`journal_group_id`, 18), the date of journal items
  (`open_on`, 20) without a filter on `residual_at_date`. "Every record" is answered when it is true (looked up on 1000).
- A question that names some of the user's companies keeps the module's company filter (section 6): a model without a
  company rule in Odoo would otherwise give the records of the other companies.

### Added to the list after the audit of 0.14

`base.automation` `webhook_uuid`, `url`; `ir.actions.server` `webhook_url`; `discuss.channel` and `mail.channel` `uuid`,
`invitation_url`; `im_livechat.report.channel` `uuid`; `spreadsheet.dashboard.share` `full_url`; `slide.channel.partner`
`invitation_link`; `survey.survey` `session_link`; `product.feed` `url`; `l10n_pl_edi_batch.part` `download_url`; `pos.config` `self_ordering_url`;
`restaurant.table` `identifier`; `account_edi_proxy_client.user` `peppol_verification_code`,
`nemhandel_verification_code`; `res.company` and `peppol.registration` `peppol_validation_token`; `mail.push.device` and
`mail.partner.device` `endpoint`. Each is hidden where the Odoo version has it.

## 6. The companies (0.14)

- **A read as an Odoo user** (the member over the channel, the reporting user or the signed member on the token path):
  Odoo's own rules decide, with all of that user's companies ticked. The module adds no company filter.
- **`company_ids` names some of them**: only those are ticked, and only records of those companies, or of none, come back.
  Naming all of them is not a restriction.
- **Their order** (0.14): the first company gives the reports their currency, and the values kept by company (a cost, an
  account's code from Odoo 18). `company_ids` keeps its order. Without it: the user's default company, then the others in
  Odoo's order, on both roads and in the three token modes. Before, the token path without `company_ids` in the `sudo` and
  `reporting_user` modes took Odoo's own order. Which companies are read has not changed.
- **A read with more rights than a person** (the token path's `sudo` mode): the module's filter stays, as before. An
  account (`account.account`, Odoo 18 to 20) may belong to several companies: Odoo's own rule for it, word for word
  (`company_ids parent_of` the reporting user's companies), so a branch also has its parent's accounts.

## 7. What Odoo refuses on some records, and what it cannot filter on (0.14)

- **A field refused on some records only** (the hours of a leave on Odoo 15, whose employee belongs to another
  company): those records carry `{"hidden": "odoo_access_denied"}`, the others their value. A caller that adds the values
  up must say that some are missing.
- **A filter Odoo cannot apply** (a field neither stored nor searchable, `"searchable": false` in `/fields`, or a copy whose
  way there cannot be searched) is refused, `field_not_allowed`. Odoo 15 to 18 drop such a filter and give every record.
- Two are translated instead: `display_name` with `=`, `!=`, `like` or `ilike` and a text, on 15 to 17, becomes Odoo's own
  name search; a location's `warehouse_id` on 15 (is set, is not set, is one of) becomes the places below each warehouse.
