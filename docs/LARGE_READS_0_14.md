# Large reads (module 0.14)

For the session that changes STYD's side. Nothing here changes an answer for a STYD that does not ask: without the new words, the
same request gets the same bytes as before, except the list of capabilities in `/health`.

| Name in `supported_features` | Where | What it allows |
|---|---|---|
| `large_pages_v1` | token path and outbound channel, Odoo 15 to 20 | pages of up to 2,000 (section 1) |
| `read_mode_said_v1` | token path only, Odoo 15 to 20 | each answer says the read mode it was read in (section 2) |

A name that is absent: send none of its words. A name never changes meaning.

## 1. Large pages: `"large_page": true`

Only the JSON value `true`. Anything else (absent, `false`, `1`, `"true"`) is an ordinary read.

| | Ordinary read | With `"large_page": true` |
|---|---|---|
| `limit` of `search_read` and `read_group` | 1 to 200 (80 when absent) | 1 to 2000 (80 when absent) |
| `offset` of `read_group` | 0 to 10,000 | 0 to 1,000,000 |
| `groups_total` | exact up to 10,000, else `"more than 10000"` | exact up to 100,000, else `"more than 100000"` |
| Weight of the rows | no limit of ours | 2,000,000 bytes, else `answer_too_large` |
| Time to build the rows | no limit of ours | 15 seconds, else `answer_too_large` |

Unchanged with it: the fields, the rights, the companies, `rules`, the filters (25 conditions, 200 values in one list), the order, 2 groups and
5 aggregates at most, the 19 s of one SQL statement, the access log. The rows are the ones the small pages give, in the same form and order.

Request, `POST /styd_bridge/v1/read-group` (or the channel's `orm.read_group`, the same keys in `args`):

```json
{"model": "stock.quant", "domain": [["location_id", "in", [8, 22]]], "group_by": ["product_id"],
 "aggregates": ["quantity:sum"], "limit": 2000, "offset": 18000, "large_page": true}
```

Answer (the keys are the ones of today):

```json
{"ok": true, "access_mode": "member_rights", "model": "stock.quant", "group_by": ["product_id"], "aggregates": ["quantity:sum"],
 "groups": [{"product_id": [18052, "[LAB18001] Lab piece 18001"], "quantity": 2.0, "__count": 1}],
 "returned_count": 2000, "limit": 2000, "offset": 18000, "groups_total": 20000}
```

Request, `POST /styd_bridge/v1/search-read`: `{"model": "product.product", "fields": ["name"], "order": "id asc", "limit": 2000, "offset": 2000, "large_page": true}`.
Its answer has today's keys (`records`, `returned_count`, `count`, `limit`, `offset`, `truncated`).

### The refusal: `answer_too_large`

The module refuses the page before it sends it; no row is given, none is cut silently. `try_limit` is a page size that should fit, computed from the rows
already weighed.

Token path, HTTP 400:

```json
{"ok": false, "error": "answer_too_large", "detail": "This page is not sent: it is heavier than 2000000 bytes. Ask again with a smaller limit.", "try_limit": 1100}
```

Outbound channel: the result has `"ok": true`, `"status": 400` and that same object in `body`, like every refusal of a read there.

What to do: ask the same `offset` again with `"limit": try_limit`, still with `"large_page": true`, and use that size for the next pages. `try_limit` is an
estimate (later rows may be heavier): the same refusal can come back with a smaller one. A page of 1 that is refused cannot be read.

A `limit` over 2000 or an `offset` over 1,000,000: `limit_exceeded`, as today, with the new numbers in its sentence.

### Where the limits come from

- STYD takes 2 MiB (2,097,152 bytes) per answer on both roads. The module stops at 2,000,000 bytes of rows, which leaves room for the other keys. The
  weight is counted as the token path writes it (a letter outside ASCII takes six bytes); on the channel the answer STYD weighs is lighter.
- The outbound channel itself takes 16 MiB per result: it is never the limit.
- STYD waits 20 s for a read: the module stops building at 15 s.

### What STYD may leave out when the name is there

- the windows of product ids: page by `offset`, `groups_total` says how many;
- pages of 200: use up to 2000 (see the numbers in section 5).

STYD's code maps a refusal it does not know to `invalid_response`; add `answer_too_large` to the codes it knows, and read `try_limit`.

## 2. The read mode said in each answer

Token path only. The outbound channel has one mode (`member_rights`), so the name is not in its list.

- the two `POST` reads: `"say_read_mode": true` in the body (only the JSON value `true`);
- the two `GET` reads (`/models`, `/models/<model>/fields`): `say_read_mode=1` in the query. The member signature covers the path without the query, as today.

A granted answer then has one more key, `"token_read_mode"`: `"sudo"`, `"reporting_user"` or `"per_member"`.

```json
{"model": "sale.order", "fields": ["name"], "say_read_mode": true}
```
```json
{"ok": true, "access_mode": "owner_rights", "model": "sale.order", "records": [], "returned_count": 0, "count": 0, "limit": 80, "offset": 0,
 "truncated": false, "token_read_mode": "per_member"}
```

**What it is.** The module decides how to read (the plan), opens the transaction of the data, and reads the mode again there, from the table, in that same
transaction. PostgreSQL keeps one view of the database for the whole transaction, so this is the mode in force for exactly the figures given. If it
is not the mode of the plan, nothing is read:

HTTP 409: `{"ok": false, "error": "token_mode_changed", "detail": "The token read mode was changed in Odoo while this read started: nothing was read."}`

What to do: treat it as today's `token_mode_changed`.

### Is it as strong as the /health after each answer?

| The administrator changes the mode | Today: /health after the answer | The mode said in the answer | The mode said, and one /health at the end |
|---|---|---|---|
| before the read | refused | refused (the answer says the new mode) | refused |
| between the plan and the data | refused | refused by the module (409) | refused |
| while the data are read, or while the answer travels | refused when it is saved before /health | **accepted**: the figures were read, whole, in the mode it says | refused when it is saved before /health |
| twice, and back, around the read | **accepted**, although the figures were read in the other mode | refused | refused |
| in another Odoo worker that this one has not heard of | refused | refused (read from the table, not from the worker's memory) | refused |
| just after the last check | accepted | accepted | accepted |

So the word alone is **not** as strong in one case (third line). With one /health at the end it is as strong in every line, and stronger in the fourth. That is why
STYD's side has this rule:

1. Each answer that today needs the /health check (`tokenAccessModeNeedsConfirm`) must say, in `token_read_mode`, the recorded mode. Another mode:
   `token_mode_changed`, as today. No such key: the /health check of today, for that answer.
2. **One** /health, started after the last of these answers arrived and before any figure is shown or kept, must say the recorded mode. If not, all of them are refused
   (`token_mode_changed`). An answer that arrives later needs its own.
3. Pages received may be used before that only to ask the next pages.

What STYD may leave out: the /health after each answer. Never the last one.

## 3. Months for the trend cards: nothing new, it exists

The trend cards ask for the days of each month (`bucketBounds`), which STYD sends only to a module that announces `group_domains_v1`. No module announces that name, and
0.14 does not either: the same days are already given, since 0.12, under another name.

- needs: `date_buckets_v1`;
- request: a group `"field:month"` and `"tz": "UTC"`;
- answer: each group has `ranges`, first day included, last day excluded.

```json
{"model": "account.move", "domain": [["state", "=", "posted"]], "group_by": ["invoice_date:month", "move_type"],
 "aggregates": ["amount_untaxed_signed:sum"], "tz": "UTC", "limit": 200}
```
```json
{"invoice_date:month": "December 2025", "move_type": "out_invoice", "amount_untaxed_signed": 1250.0, "__count": 4,
 "ranges": {"invoice_date:month": {"from": "2025-12-01", "to": "2026-01-01"}}}
```

On STYD's side the option is `bucketRanges` (`odooMonthRangesServed`), which the accounting pulse already uses (`monthRanges`). The trend cards and the stockouts card can use
it in the same way: one request for all the months instead of one per month. The month is always whole: when the request ends inside a month, cut it on STYD's side.

## 4. Discuss: an answer right after the approval

No word, no change in what is exchanged. The module looked at its own copy of the pairing, read again every 10 seconds, and refused with `pairing_not_approved`
an answer that came sooner after the administrator's approval. It now asks the database before it refuses. In ordinary times nothing more is read.

## 5. Measured

On 29 December 2026, Odoo 20, made-up companies, one computer. The other versions are not measured.

**The stock value of 20,001 products**, administrator, STYD's own code (dd95fd040) against 0.14. "After" is a trial of STYD's side made for this measure only
(`large_page`, `say_read_mode`, one last /health): it exists in no branch. The same figures as SQL in every case.

| | Token path, before | after | Outbound channel, before | after |
|---|---|---|---|---|
| total | 426 requests, 6.9 s | 33 requests, 2.4 s | 213 requests, 4.9 s | 29 requests, 3.3 s |
| by category | 426 requests, 6.2 s | 33 requests, 2.3 s | 213 requests, 4.5 s | 29 requests, 3.2 s |
| by place | 842 requests, 10.7 s | 54 requests, 4.3 s | 421 requests, 7.8 s | 50 requests, 7.2 s |

**The size of a page**, 20,000 products, one Odoo worker, one request at a time:

| Rows in a page | Groups of stock: requests, time | Longest request, heaviest answer | Products: requests, time | Longest request, heaviest answer | Memory of the worker, at most |
|---|---|---|---|---|---|
| 200 | 136, 8.6 s | 0.18 s, 17 KB | 102, 8.2 s | 0.17 s, 38 KB | 169 MB |
| 500 | 41, 5.1 s | 0.25 s, 44 KB | 42, 5.4 s | 0.16 s, 96 KB | 169 MB |
| 1000 | 21, 2.9 s | 0.24 s, 88 KB | 22, 3.7 s | 0.20 s, 193 KB | 169 MB |
| 2000 | 11, 1.9 s | 0.32 s, 176 KB | 12, 3.2 s | 0.36 s, 387 KB | 170 MB |

A page of 2000 holds a worker for a third of a second and takes no more memory: there is no reason to ask less for reads of a few fields. For reads of many fields
or long texts, `try_limit` gives the size. A page of 2000 rows that was too heavy was refused after 0.2 s, and the 840 rows it proposed were accepted (1.6 MB).

**The mode**, two Odoo workers, an administrator who changes it without stopping: 702 answers, each says the mode its figures were read in, 2 requests refused with
`token_mode_changed`. In the same run the /health after each answer accepted 267, of which 183 had been read in the other mode.
