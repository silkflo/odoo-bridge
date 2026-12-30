# Bridge 0.12: read capabilities (contract)

Status: contract for the 0.12.0 release. Built and tested on Odoo 20.0 (`20.0.0.12.0`),
Odoo 18.0 (`18.0.0.12.0`; [what differs on 18.0](#on-180)), Odoo 19.0 (`19.0.0.12.0`;
[what differs on 19.0](#on-190)), Odoo 17.0 (`17.0.0.12.0`; [what differs on 17.0](#on-170)) and
Odoo 16.0 (`16.0.0.12.0`; eight of the nine names, [what differs on 16.0](#on-160)) and Odoo 15.0
(`15.0.0.12.5`, this branch; the same eight names as 16.0, [what differs on 15.0](#on-150)).

0.12.5 adds a tenth name on every branch (15.0 to 20.0), `agg_count_distinct_v1`: distinct counts,
[section 6](#6-distinct-counts-agg_count_distinct_v1-0125). The name counts below are those of 0.12.0.

0.13.0 adds `any_installed_model_v1` on every branch: every installed model the reading Odoo user can
read, never with sudo, secrets hidden; and `owner_rule_v1`: with `"rules": "owner_v1"` the allow-listed models
answer with the same field and value rules. 0.13.1 (same names): with `"rules": "owner_v1"`, HR and timesheet
lines are read like every installed model, as the asking Odoo user; no HR wall. 0.14: without it too. Their contract: [ANY_INSTALLED_MODEL_0_13.md](ANY_INSTALLED_MODEL_0_13.md).

0.12 lets the Bridge serve, natively and read-only, what STYD's API-key path already reads for
`odoo_find` / `odoo_read` (STYD `BPLUS_ROUND_4.md` items 1, 2, 4, 6, 7a), with the same results and the
same group shape as STYD's JSON-2 transport (`json2Transport.toBridgeGroup`). It adds no write ability
of any kind. Pairing, the relay, the Discuss assistant, the cron watchdog and every other model's access
are unchanged.

## 1. Capability names

The module advertises a **closed** list in `supported_features`, everywhere STYD already reads it:
`GET /styd_bridge/v1/health` and the channel op `health` (both build the same payload). `module_version`
is `"0.12.0"`.

| Name | Meaning |
|---|---|
| `read_group_order_v1` | read_group `order` may use `__count` (Odoo's count of each group) as well as a group_by entry or an aggregate field of the same request. Odoo sorts. Not served by 15.0 and 16.0 (Odoo 15 and 16 refuse `__count` in their order). |
| `read_group_paging_v1` | read_group takes `offset`; Odoo skips and cuts (`offset`, `limit`) after ordering. |
| `groups_total_v1` | a read_group with a group_by answers `groups_total`: how many groups exist (not just how many came back). |
| `date_buckets_v1` | group_by entries `field:day`, `field:week`, `field:month`, `field:quarter`, `field:year` on stored date / datetime fields, and the request key `context_tz`. |
| `date_minmax_v1` | aggregates `field:min` and `field:max` on stored date / datetime fields. |
| `model_sale_report_v1` | `sale.report` is readable, never with sudo (section 4). |
| `model_purchase_report_v1` | `purchase.report` is readable, never with sudo (section 4). |
| `model_supplierinfo_v1` | `product.supplierinfo` is readable, never with sudo (section 4). |
| `model_pos_config_v1` | `pos.config` is readable with at least the fields STYD reads today (section 4b). Served by 15.0, 16.0, 17.0, 18.0, 19.0 and 20.0. |
| `any_installed_model_v1` | 0.13.0: any installed model outside this list is readable with the reading Odoo user's own rights (never sudo), secrets hidden as markers ([ANY_INSTALLED_MODEL_0_13.md](ANY_INSTALLED_MODEL_0_13.md)). Served by 15.0 to 20.0. |
| `owner_rule_v1` | 0.13.0: a read sending `"rules": "owner_v1"` gets the 0.13 field and value rules on the allow-listed models too (secrets hidden, bank numbers last 4, files as their size, relations as count and records), the access mode unchanged; without it, 0.12's rules ([ANY_INSTALLED_MODEL_0_13.md](ANY_INSTALLED_MODEL_0_13.md#1b-the-owners-rule-on-the-allow-listed-models-owner_rule_v1)). Served by 15.0 to 20.0. |
| `agg_count_distinct_v1` | aggregates `field:count_distinct`: how many different values the field has (Odoo's own `COUNT(DISTINCT ...)`), on a stored many2one, char, selection, integer, date, datetime or boolean field ([section 6](#6-distinct-counts-agg_count_distinct_v1-0125)). 0.12.5, served by 15.0 to 20.0. |
| `id_sum_v1` | 0.14: the aggregate `id:sum` of a group answers under `id` on every version ([section 7](#7-four-small-readings-014)). Odoo 15 and 16 lost it before. Served by 15.0 to 20.0. |
| `id_ends_v1` | 0.14: `id:sum`, `id:min` and `id:max` in one request ([section 7](#7-four-small-readings-014)). Served by 15.0 to 20.0. |
| `child_of_v1` | 0.14: the operator `child_of` on a link to a model with a hierarchy ([section 7](#7-four-small-readings-014)). Served by 15.0 to 20.0. |

On 15.0 to 20.0 the HTTP `/health` route also adds `token_owner_rights_v1` and `token_member_rights_v1` (and a key
`token_read_mode`): the token path's read modes, [TOKEN_READ_MODES_0_12.md](TOKEN_READ_MODES_0_12.md). The
channel's `health` op does not send them.

The 0.11 names stay first, unchanged: `security_snapshot_v1`, `odoo_user_directory_v1`,
`odoo_capability_snapshot_v1`, `tz_aware_v1`, `odoo_user_directory_paging_v1`.

**STYD treats a name it does not know as absent, and a name that is absent as "not served".** A module
older than 0.12 sends none of the new names, so STYD keeps refusing these reads on that connection, as
today. The list is a literal tuple in the module (`bridge_orm.ORM_READ_CAPABILITIES`): no name is
built from a pattern, and STYD must match names exactly (no prefix or partial match).

On the STYD side, for a Bridge connection whose recorded `supported_features` holds the name:

- `read_group_paging_v1`: stop stripping `offset` in `bridgeTransport.bridgeGroupPayload`.
- `date_buckets_v1`: send the zone the API-key path puts in Odoo's context as `context_tz` (not `tz`:
  the Bridge's own `tz` also rewrites domain datetimes, which the API-key path never does). Send
  `"UTC"` when the zone is unknown, as the API-key path cuts in UTC then.
- `model_*_v1`: lift `bplusOpenedModelRefusal` for that model on that connection.

## 2. read_group (HTTP `POST /styd_bridge/v1/read-group`, channel op `orm.read_group`)

### Request

All 0.11 keys are unchanged. New keys are optional; a 0.11 request reads exactly as before.

```json
{
  "model": "sale.report",
  "domain": [["state", "=", "sale"]],
  "group_by": ["user_id", "date:quarter"],
  "aggregates": ["price_total:sum", "date:max"],
  "order": "__count desc, price_total desc",
  "offset": 0,
  "limit": 50,
  "context_tz": "Europe/Brussels"
}
```

| Key | Rule |
|---|---|
| `group_by` | at most 2 entries. A plain field (as before), or `field:granularity` with `granularity` exactly one of `day`, `week`, `month`, `quarter`, `year` on a **stored** date or datetime field. No dotted path. A plain date / datetime field still groups by month, as before. |
| `aggregates` | at most 5, `field:func`, `func` one of `sum`, `avg`, `min`, `max`, `count_distinct` (0.12.5). `sum` / `avg` on stored numeric fields (as before); `min` / `max` also on stored date and datetime fields; `count_distinct` on a stored many2one, char, selection, integer, date, datetime or boolean field that is not also in `group_by`. One aggregate per field (the result keys aggregates by field name, as STYD's `toBridgeGroup` does). |
| `order` | comma-separated terms `name [asc|desc]`. `name` is exactly `__count`, one of this request's `group_by` entries, or the field name of one of this request's aggregates. Anything else is refused. (15.0 and 16.0: not `__count`, see [On 16.0](#on-160).) |
| `offset` | whole number from 0 to 10000; absent or `""` means 0. |
| `limit` | whole number from 1 to 200; absent means 80 (unchanged). |
| `context_tz` | an IANA zone name (at most 64 characters, `^[A-Za-z][A-Za-z0-9_+-]*(?:/[A-Za-z0-9_+-]+){0,2}$`, and known to Odoo). Put in Odoo's context only: it cuts and names datetime buckets in that zone, as Odoo does on an API key. It never rewrites the domain and never converts a value. Not together with `tz` / `tz_mode`. |

### Response

```json
{
  "ok": true,
  "access_mode": "member_rights",
  "model": "sale.report",
  "groups": [
    {"user_id": [7, "Rep A"], "date:quarter": "Q1 2026", "price_total": 1250.0, "date": "2026-03-31 22:30:00", "count": 4}
  ],
  "group_by": ["user_id", "date:quarter"],
  "aggregates": ["price_total:sum", "date:max"],
  "returned_count": 1,
  "limit": 50,
  "offset": 0,
  "groups_total": 9,
  "context_tz": "Europe/Brussels"
}
```

- A group is keyed exactly as STYD's `toBridgeGroup` keys an API-key row: a bucket by its spec
  (`"date:quarter"`) with Odoo's own label as value (on 20.0 `formatted_read_group`'s `[start, label]` →
  `label`, the same on 19.0; on 18.0, 17.0, 16.0 and 15.0 the label `read_group` itself gives: `"14 Mar 2026"`, `"W11 2026"`, `"March 2026"`,
  `"Q1 2026"`, `"2026"`, in the request's `lang`);
  a many2one as `[id, display_name]`; an aggregate by field name; `count` is Odoo's `__count`.
- min / max of a date: `"YYYY-MM-DD"`; of a datetime: `"YYYY-MM-DD HH:MM:SS"`, UTC as Odoo stores it
  (never converted, `context_tz` or not), as Odoo's JSON gives it on an API key.
- `offset`: always present (0 when not sent). `context_tz`: echoed when sent.
- `groups_total` (only with a group_by): the number of groups the domain has, same name and meaning as
  STYD's API-key `groups_total`. A short page proves it (`offset + returned_count`, no extra read);
  otherwise Odoo's groups are counted (group-by keys only) up to 10000; beyond that it is the string
  `"more than 10000"`.
- With the legacy `tz`, groups still carry `ranges`; a bucket's range is the bucket's bounds.

### Refusals (HTTP 400; on the channel the same body)

Same style as every other refusal: `{"ok": false, "error": <code>, "detail": <message>}`. `X` is the
offending value, shortened.

| Code | Message | When |
|---|---|---|
| `field_not_allowed` | `group_by field not allowed: X.` | bucket on an unknown or forbidden field |
| `field_not_allowed` | `Date granularity not allowed: X (day, week, month, quarter, year).` | any other granularity (`hour`, `Month`, `month `, empty, `month:day`…) |
| `field_not_allowed` | `A granularity needs a stored date or datetime field: X.` | bucket on a non-date or non-stored field |
| `field_not_allowed` | `Invalid group_by field.` | dotted path, not a string |
| `field_not_allowed` | `Aggregate function not allowed: X.` | not `sum`/`avg`/`min`/`max`/`count_distinct` (`count`, `median`…) |
| `field_not_allowed` | `Aggregate field is not numeric/stored: X.` | `sum`/`avg` of a date; `min`/`max` of a char, many2one… |
| `field_not_allowed` | `count_distinct needs a stored many2one, char, selection, integer, date, datetime or boolean field: X.` | `count_distinct` of an x2many, a binary, an html / text, a json / properties, a float / monetary or a computed field that is not stored |
| `field_not_allowed` | `Duplicate aggregate field: X.` | two aggregates of one field |
| `field_not_allowed` | `count_distinct of a grouped field: X.` | `count_distinct` of a field that is also in `group_by` (plain or as a bucket), on every branch |
| `field_not_allowed` | `min / max of a date that is also grouped needs Odoo 17: X.` | 15.0 and 16.0 only: `min` / `max` of a date or datetime field that is also in `group_by` |
| `order_invalid` | `Order must reference a group_by or aggregate field: X.` | any other order name (`count`, `__COUNT`, a field not in the request; on 15.0 and 16.0 also `__count`) |
| `order_invalid` | `Invalid order term.` / `Invalid sort direction.` | `nulls last`, `up`… |
| `limit_exceeded` | `limit must be an integer.` / `limit must be between 1 and 200.` | |
| `limit_exceeded` | `offset must be an integer from 0 to 10000.` | negative, above 10000, a string, a boolean, a float |
| `tz_invalid` | `context_tz must be a valid IANA time zone name.` | |
| `tz_invalid` | `Send either context_tz or tz / tz_mode, not both.` | |

(Pre-existing leniency kept: an aggregate function and a sort direction are compared case-insensitively,
as in 0.11; field names, `__count` and granularities are exact.)

## 3. min / max of dates

`aggregates: ["date_deadline:min"]`, with or without a group_by. Value shapes are in section 2. To
order by it, use the field name: `"order": "date_deadline asc"`.

## 4. sale.report, purchase.report, product.supplierinfo

Read-only through `orm.models`, `orm.fields`, `orm.search_read`, `orm.read_group` (and the HTTP routes
of the same name), with **Odoo's access rights and record rules applied. No sudo anywhere in their read
path.**

- **Channel** (`access_mode: "member_rights"`): as the member STYD names (the pairing's owner when it
  names none), as for every model on the channel. A salesperson with "own documents only" sees their own
  lines in `sale.report`.
- **HTTP routes** (`access_mode: "owner_rights"`, new): as the reporting user's own Odoo user
  (`with_user`), not sudo. Refused with `model_not_allowed` ("This model is read as the reporting
  user's own Odoo user: choose a reporting user (an active internal user, not the superuser) in Settings >
  Speak To Your Database.") when no owner is set, or the owner is the superuser, archived or a portal user. Every other model on
  the HTTP routes stays `sudo_company_scoped`, unchanged.
- No rights: HTTP 403 `access_denied` ("The reporting user's Odoo access rights do not allow this
  read." / on the channel "The member's Odoo access rights do not allow this read."); nothing is read.
  In `orm.models` such a model is listed with `allowed: false`.
- Company scoping is unchanged (the reader's allowed companies, plus the bridge's `company_id` filter).
- STYD keeps its own rules on top (the cost fields of `COST_MARGIN_FIELDS`, the sales / purchase area).

## 4b. pos.config (`model_pos_config_v1`, 15.0.0.12.3, 16.0.0.12.0, 17.0.0.12.0, 18.0.0.12.0, 19.0.0.12.0 and 20.0.0.12.0)

The name promises what the Bridge already served; nothing in the read changes and no access is widened.

- Read-only, through `orm.models`, `orm.fields`, `orm.search_read`, `orm.read_group` (and the HTTP routes),
  where Point of Sale is installed (otherwise `model_not_installed`, as before).
- Guaranteed fields, the ones STYD reads today: `id`, `name`, `active`, `company_id`, `currency_id`,
  `picking_type_id` (STYD sends `active in [true, false]` to see archived ones too). Other readable fields
  stay readable as before.
- Access unchanged: HTTP routes `sudo_company_scoped` (company scoping as for every model); the channel
  as the member, so a member needs Point of Sale rights (`point_of_sale.group_pos_user`) or reads
  nothing (403 `access_denied`).
- Tests: `TestCapabilities.test_03` (default) and `TestPosConfigRead` (deep) in `tests/test_read_0_12.py`.

## 5. Unchanged

The HTTP bearer token, `/models` listing mode, the channel protocol (still `discuss.v1` in hello), the
write paths (none), every other model's access mode. (HR: 0.12's channel-only list without
`"rules": "owner_v1"`; read like every model with it, 0.13.1.)

## 6. Distinct counts (`agg_count_distinct_v1`, 0.12.5)

For example: how many different customers bought this month.

```json
{"model": "sale.order", "domain": [["state", "=", "sale"]], "group_by": ["date_order:month"],
 "aggregates": ["partner_id:count_distinct"], "context_tz": "Europe/Brussels"}
```

- **Counted by Odoo.** The add-on passes `field:count_distinct` to the very call it already makes for
  `sum` on this branch, and Odoo counts (`COUNT(DISTINCT field)`; an empty value is not a value). The
  answer is keyed as every aggregate, by field name: `{"date_order:month": "March 2026",
  "partner_id": 2, "count": 3}` (a whole number, never `[id, name]`). It can be ordered by
  (`"order": "partner_id desc"`), paged and counted (`groups_total`) as any aggregate.
- **Fields.** A stored field of type many2one, char, selection, integer, date, datetime or boolean.
  Refused: one2many / many2many, binary, html, text, json / properties, float / monetary, a computed
  field that is not stored, a related path (`partner_id.country_id`), a field the read policy
  forbids (`_orm_is_forbidden_field`: tokens, passwords, signup...) and a field the reader may not
  read (not in their `fields_get`): the same checks as every other aggregate. (Odoo 15 / 16's own
  `read_group` checks only the model's access for an aggregate, not the field's `groups`; the add-on
  refuses such a field on every branch.)
- **Not of a grouped field.** `count_distinct` of a field that is also in `group_by` is refused on
  every branch: within a group that field has one value, the answer would key both by the same
  name, and Odoo 15 / 16 leave the aggregate of a grouped field out.
- **Limits unchanged:** at most 5 aggregates, one per field (`partner_id:count_distinct` with
  `partner_id:max` is a duplicate). Rights unchanged: Odoo decides each read (the member's rules on
  the channel, a salesperson with own documents counts their own orders' customers only).
- Tests: `tests/test_count_distinct_0_12_5.py` (the refusals by default; the counts, compared with
  Odoo's own answer for the same user, in the deep tests).

## On 18.0

Same names, same requests, same refusals and the same response keys as 20.0. What differs is only
how the add-on asks Odoo, so that each answer is the one STYD's API-key path gets from that Odoo:

- **Odoo call.** STYD's API-key path on 18 calls the public `read_group(domain, aggregates, group_by,
  offset, limit, orderby, lazy=False)` over JSON-RPC. The add-on makes that very call (0.11 already
  did; 0.12 adds `offset`) and passes `group_by` and `order` as sent: buckets, `__count` in the order,
  the paging and every label are Odoo 18's own (`_read_group_format_result`,
  `READ_GROUP_DISPLAY_FORMAT`). The add-on writes no label of its own.
- **Order on a field that is both a bucket and an aggregate.** Odoo 18's `read_group` maps an order
  term to the group-by entry of the same field before the aggregate: with `group_by: ["date:month"]`,
  `aggregates: ["date:max"]` and `order: "date desc"`, Odoo 18 orders by the month. STYD's API-key path
  sends the same order to the same call and gets the same groups. On 20.0 the term names the aggregate.
- **`groups_total`** counts Odoo's groups with `_read_group` on the group-by keys alone (the same
  specs `read_group` uses, via `_read_group_get_annotated_groupby`), up to 10000.
- **`context_tz`** must be a zone name exactly as `pytz.all_timezones_set` has it (Odoo 18 cuts
  datetime buckets by the context tz only for such a name; `asia/bangkok` is refused).
- **`min` / `max` of a datetime** come back as `"YYYY-MM-DD HH:MM:SS"` (UTC), as Odoo 18's JSON-RPC
  serialises them.
- Field names are 18's (`product.supplierinfo.partner_id`, `sale.order.line.tax_id` in fixtures).
- Tests: `tests/test_read_0_12.py` compares every answer with Odoo 18's own `read_group` output for
  the same read (deep tests, see `tools/release_gate/README.md`).
- **`model_pos_config_v1`** (section 4b) is served by 15.0, 16.0, 17.0, 18.0, 19.0 and 20.0 alike.

## On 19.0

Same names (all nine, `model_pos_config_v1` included), same requests, same refusals and the same
response keys as 20.0 and 18.0. STYD's API-key path reads Odoo 19 with JSON-2 `formatted_read_group`,
as on 20.0, so the add-on answers as that call does:

- **Two paths, chosen per request.** A request that uses a 0.12 feature (a date bucket
  `field:granularity`, `__count` in the order, an `offset`, min / max of a date) goes through the same
  code as 20.0: Odoo's `_read_group` with the order, offset and limit, and Odoo 19's own bucket labels
  (`_web_read_group_groupby_formatter`, the formatter of `formatted_read_group`). Every request 0.11
  already served keeps the public `read_group(..., lazy=False)` call, unchanged
  (`ORM_USE_PRIVATE_READ_GROUP` stays false; `bridge_orm._orm_uses_0_12` picks the path).
- **Order on a field that is both a bucket and an aggregate.** As on 20.0: `order: "date desc"` with
  `group_by: ["date:month"]` and `aggregates: ["date:max"]` names the aggregate (`date:max`).
- **`context_tz`** must be a zone name exactly as `pytz.all_timezones_set` has it: Odoo 19 still cuts
  datetime buckets by the context tz only for such a name (19 has no `date_utils.all_timezones`).
- **Field names** are 19's (`sale.order.line.tax_ids`, `purchase.order.line.tax_ids` in fixtures).
- Tests: `tests/test_read_0_12.py` compares every answer with Odoo 19's own `formatted_read_group`
  for the same read (deep tests, see `tools/release_gate/README.md`).

## On 17.0

Same names (all nine, `model_pos_config_v1` included), same requests, same refusals and the same
response keys as 18.0, 19.0 and 20.0. STYD's API-key path on 17 calls the public `read_group(domain,
aggregates, group_by, offset, limit, orderby, lazy=False)` over JSON-RPC, as on 18, and the add-on
makes that very call: the code is 18.0's, and Odoo 17's `read_group` is the same as 18's in every
point 0.12 relies on.

- **As on 18.0:** buckets, `__count` in the order, the paging and every label are Odoo 17's own
  (`_read_group_format_result`, `READ_GROUP_DISPLAY_FORMAT`); an order term on a field that is both a
  bucket and an aggregate goes to the bucket (`order: "date desc"` with `group_by: ["date:month"]`
  and `aggregates: ["date:max"]` orders by the month); `context_tz` must be a zone name exactly as
  `pytz.all_timezones_set` has it; min / max of a datetime come back as `"YYYY-MM-DD HH:MM:SS"` (UTC).
- **`groups_total`** counts Odoo's groups with `_read_group` on the group-by keys alone, the specs
  from `_read_group_get_annoted_groupby` (Odoo 17's spelling; 18 renamed it
  `_read_group_get_annotated_groupby`), up to 10000. This is the one line of code that differs from 18.0.
- **Field names** are 17's, the same as 18's in what 0.12 reads (`product.supplierinfo.partner_id`;
  `sale.order.line.tax_id`, `purchase.order.line.taxes_id` in fixtures).
- Tests: `tests/test_read_0_12.py` compares every answer with Odoo 17's own `read_group` output for
  the same read (deep tests, see `tools/release_gate/README.md`). `TestPosConfigRead`'s cashier is an
  internal user with Point of Sale rights (`base.group_user` and `point_of_sale.group_pos_user`), as
  Odoo 17 makes one: 17's `group_pos_user` implies no user type, and a user with no user type cannot
  read `res.lang`, which sends Odoo 17's own `env.lang` into a loop.

## On 15.0

The same eight names as 16.0 (every one but `read_group_order_v1`), the same requests, refusals and
response keys. STYD's API-key path on 15 calls the public `read_group(domain, aggregates, group_by,
offset, limit, orderby, lazy=False)` over JSON-RPC, and the add-on makes that very call: buckets, the
paging and every label are Odoo 15's own. What Odoo 15 does differently, and how the add-on covers it:

- **No order by count**, as on 16.0: Odoo 15's `_read_group_prepare` raises on `__count` in the order
  (`Invalid field '__count'`). The add-on refuses it first (`order_invalid`), exactly as on 16.0.
- **min / max of a grouped date is refused**, as on 16.0: Odoo 15's `_read_group_raw` skips any
  aggregate of a field that is also grouped (`if fname in groupby_fields: continue`).
- **`offset`** is Odoo 15's own, applied only with a limit (the add-on always sends one).
- **`groups_total`** counts Odoo's groups with `_read_group_raw(domain, ["__count"], group_by,
  limit=10001, lazy=False)`: Odoo 15 has no `_read_group` (16 has one) and skips `__count` in its
  fields, so the call reads the group keys and counts only.
- **Bucket bounds (`ranges`)**: Odoo 15's `read_group` keys `__range` by the field name (`date`), not
  by the bucket (`date:month`) as 16 and later do, one entry per field. The add-on reads it by field
  name; with the same field grouped twice (`date:month`, `date:year`), only the field's last bucket
  gets its bounds (the earlier one answers `false`), since Odoo 15 keeps only that one.
- **Many2one group labels**: Odoo 15's `read_group` gives a many2one group as `(id, lazy name)`, the
  name read on first use. The token path and the channel turn the answer into JSON after the read's
  read-only cursor is closed, so the add-on reads those names while it is open
  (`_orm_plain_group_value`): the JSON is the same `[id, "name"]` as on 16.
- **Field names** are 15's: `product.supplierinfo.name` is the vendor (`partner_id` from 16); the
  add-on validates fields against `fields_get()`, so no code differs, only the test fixtures.
- **Web traffic** (the safety net) calls the channel's entry point from `ir.http._dispatch()`: Odoo 15
  has no `_post_dispatch`.
- **The wake route**: the hub posts the wake as `application/json`, which Odoo 15's legacy HTTP layer
  hands to its JSON-RPC dispatcher (a `type="http"` route is refused there). On 15 the same
  `ir.http._dispatch()` override answers a POST to `/styd_bridge/channel/wake` of that type itself, with
  the route's own code (`controllers/bridge_wake.serve_wake`): same checks, same `{}`, same status.
- **No neutralization**: `odoo-bin neutralize` exists since Odoo 16, so 15.0 ships no
  `data/neutralize.sql`; a copy of the database (another `database.uuid`) still never streams the
  production pairings. The bearer token is not turned off on a copy of a 15 database.
- **Access log and ORM cache**: `flush()` / `invalidate_cache()` (Odoo 15) where 16 uses
  `flush_model()` / `invalidate_model()`.
- **Discuss answers (v2)**: Odoo 15 ships Bootstrap 4; the renderer writes `text-right`, `badge-*` and an
  underline style in place of three Bootstrap 5 classes (DISCUSS_CONTRACT.md §12.10).
- Tests: the deep tests compare every answer with Odoo 15's own `read_group` output; the tests that
  run Odoo's neutralization skip on 15 (`neutralization exists since Odoo 16`).

## On 16.0

Eight of the nine names: every one but `read_group_order_v1`. Otherwise the same requests, the same
refusals and the same response keys as 17.0, 18.0, 19.0 and 20.0, plus the one refusal below. STYD's
API-key path on 16 calls the public `read_group(domain, aggregates, group_by, offset, limit, orderby,
lazy=False)` over JSON-RPC, as on 17 and 18, and the add-on makes that very call: buckets, the paging
and every label are Odoo 16's own (`_read_group_format_result`, the display formats of
`_read_group_process_groupby`).

- **No order by count** (`read_group_order_v1` is not advertised: option (a) of
  [Porting](#porting-to-150190)). Odoo 16's `read_group` refuses `__count` in its order
  (`_read_group_prepare` raises), as STYD's own JSON-RPC transport does on 16
  (`ODOO_COUNT_ORDER_NEEDS_17`). The add-on refuses it before Odoo is asked, with the message any other
  name gets (`order_invalid`, `Order must reference a group_by or aggregate field: __count.`), exactly
  as 0.11 did on 16. STYD, seeing the name absent, does not send it and ranks its groups itself.
- **min / max of a grouped date is refused.** Odoo 16's `read_group` leaves out any aggregate of a
  field that is also grouped (17 returns it): `group_by: ["date:month"]` with `aggregates:
  ["date:max"]` would come back empty. The add-on refuses that read (`field_not_allowed`, `min / max of
  a date that is also grouped needs Odoo 17: date.`) rather than answer an empty value. A min / max of
  another date field per bucket, and every aggregate 0.11 already served (a sum of a grouped number
  still comes back as Odoo 16 gives it), are unchanged.
- **`offset`** is Odoo 16's own; Odoo 16 applies it only with a limit, and the add-on always sends one.
- **`groups_total`** counts Odoo's groups with `_read_group(domain, ["__count"], group_by, limit=10001,
  lazy=False)`: Odoo 16 has no read of the group keys alone (no `_read_group_get_annoted_groupby`; its
  `_read_group` is `read_group` ordered by ids, and `__count` asks for no aggregate).
- **As on 17.0:** `context_tz` must be a zone name exactly as `pytz.all_timezones_set` has it (Odoo 16 cuts
  datetime buckets by the context tz only for a name of `pytz.all_timezones`); min / max of a datetime
  come back as `"YYYY-MM-DD HH:MM:SS"` (UTC).
- **Field names** are 16's, the same as 17's in what 0.12 reads (`product.supplierinfo.partner_id`,
  `stock.lot`; `sale.order.line.tax_id`, `purchase.order.line.taxes_id` in fixtures).
- **HTTP routes** on 16 write an access-log row on every call since 0.12's token read modes, as on 17.0
  to 20.0 (before, 16.0's routes wrote none); a refused owner read answers 403 `access_denied` as on the
  other branches.
- Tests: `tests/test_read_0_12.py` compares every answer with Odoo 16's own `read_group` output for
  the same read (deep tests, see `tools/release_gate/README.md`), and checks that Odoo 16 itself
  refuses `__count` in the order and leaves out a grouped field's aggregate. `TestPosConfigRead`'s
  cashier is an internal user with Point of Sale rights, as on 17.0.

## Porting to 15.0–19.0

Each branch should advertise only the names it really serves; STYD then keeps its fallback for the
rest. What Odoo lacks natively, and how the addon should cover it:

| | 15.0 | 16.0 | 17.0 | 18.0 | 19.0 |
|---|---|---|---|---|---|
| Group API the bridge uses | public `read_group` | public `read_group` | public `read_group` (or `_read_group`) | public `read_group` (or `_read_group`) | public `read_group`, deprecated (`ORM_USE_PRIVATE_READ_GROUP` is false on 19) |
| `__count` in `orderby` | **refused by Odoo** | **refused by Odoo** | native | native | native |
| `offset` | native | native | native | native | native |
| `field:granularity` | native (`read_group`, labels by `_read_group_format_result`) | native | native | native | native |
| Labels the API-key path sees | `read_group` labels | same | same | same | `formatted_read_group` (JSON-2) |
| min / max of a date | native (`field:max`) | native | native | native | native |
| Zone list | `pytz.all_timezones` | `pytz` | `pytz` | `pytz` | `pytz` (`pytz.all_timezones_set`) |
| supplierinfo vendor field | `name` | `partner_id` | `partner_id` | `partner_id` | `partner_id` |

How to cover the gaps:

1. **Count order on 15 / 16.** Odoo refuses `__count` in `orderby` (16.0 took option (a)). Two honest options: (a) do not
   advertise `read_group_order_v1` there: STYD then refuses it unsent, as its own JSON-RPC transport
   does on 15 / 16 (`ODOO_COUNT_ORDER_NEEDS_17`), and ranks its window of 80 groups itself; or (b) read
   every group without `limit` / `offset` (capped at 10000; above that, refuse), sort in Python by
   `__count` then by the remaining order terms, then by the group_by keys ascending (the tie-break Odoo
   17+ applies), and slice `offset:offset+limit`. Option (a) is the API-key path's own behaviour and is
   recommended.
2. **Labels.** The API-key path on 15–18 goes through JSON-RPC `read_group`, so its labels are
   `read_group`'s (`_read_group_format_result` with `READ_GROUP_DISPLAY_FORMAT`). On those branches use
   the public `read_group(..., lazy=False)` (the bridge's existing legacy branch, now given `offset`)
   and take the label from the result: then the labels match whatever that Odoo returns to STYD. On 19
   the API-key path uses JSON-2 `formatted_read_group`: copy the 20.0 code (formatter from
   `_web_read_group_groupby_formatter`) after checking 19 has the same helper; else format with
   `READ_GROUP_DISPLAY_FORMAT` as 19's `formatted_read_group` does. Never write a new label format.
3. **Buckets on a datetime.** On every version Odoo cuts by the context `tz`: keep `context_tz` as a
   context key only. How a week starts differs between versions (the language's `week_start` on 20):
   read through that Odoo's own read_group and it gives the same weeks as the API-key path, whatever
   the rule; do not compute weeks in the bridge.
4. **`groups_total`.** No native count of groups on any version: page the group-by keys alone, as on
   20.0 (`read_group` with only the group_by fields and `limit=10001`).
5. **Owner rights.** `with_user` exists on 15–19. Use the bridge's existing `model_check_access` /
   `model_has_access` helpers (they already pick `check_access_rights` or `check_access` per version).
   Access lists differ by version (e.g. which groups read `purchase.report`); rely on Odoo's check, never
   on a list in the bridge.
6. **Field names.** The bridge validates fields against `fields_get()` of the running Odoo, so
   per-version field names (supplierinfo's vendor `name` on 15, `partner_id` later; sale.report's order
   field) need no code; STYD's notes already name both vendor fields. Test fixtures must use each
   version's names.
7. **Time zone names.** Validate `context_tz` against `pytz.all_timezones_set` where
   `date_utils.all_timezones` is missing (`bridge_tz.is_valid_tz` already does this per version), with
   the same regex and 64-character cap.

## 7. Four small readings (0.14)

An older module sends none of these names and answers as before.

- **`id_sum_v1`**: `"aggregates": ["id:sum"]` gives the sum of the ids of each group under the key `id`; `order` may use `id`.
- **`id_ends_v1`**: `["id:sum", "id:min", "id:max"]` together give the keys `id`, `__id_low` and `__id_high` in each group. The two
  ends alone (without the sum), with `id` as a group, or in `order` are refused. One end alone answers under `id`, as before.
- **`child_of_v1`**: `["location_id", "child_of", 12]` or a list of ids: the records whose link is that place or any place
  below it. Only on a many2one to a model that keeps a hierarchy (`_parent_store`), else `operator_not_allowed`; ids only, and
  each must be readable by the read itself, else `domain_invalid`. **Archived places below are included on every version**
  (Odoo's own `child_of` on a link leaves them out on 15 and 16, and includes them since 17). The read stops after the usual time limit.
- `account_company_ids_v1` is not served here: an account belongs to one company until Odoo 18 (`company_id`).

## 8. Large reads (0.14)

Exact words, examples and limits: `docs/LARGE_READS_0_14.md`.

- **`large_pages_v1`**: with `"large_page": true`, `search_read` and `read_group` take up to 2,000 rows or groups, and groups can be paged past
  10,000. A page heavier than 2,000,000 bytes or longer than 15 s to build is refused with `answer_too_large` and `try_limit`. Without the word: as before.
- **`read_mode_said_v1`** (token path only): with `"say_read_mode": true` (`say_read_mode=1` on the two GET routes), the answer says in `token_read_mode` the mode
  its figures were read in. Without the word: no such key.
