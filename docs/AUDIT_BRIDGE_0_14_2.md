# Bridge 0.14, second audit: the new parts (25 December 2026)

20 `d3569ed`, 19 `32c85d1`, 18 `4421839`, 17 `7e83404`, 16 `b000baf`, 15 `8c8ccc4`. Lines are those of 20, files in `models/`, unless said. "Old" = already in 0.13.2.

| Odoo | Verdict | Why | Tried live |
|---|---|---|---|
| 15, 16 | **GO AFTER FIX** | F1 (leave hours lost) and the page | 15 complete, 16 read only: its run was stopped, memory under 8 GB |
| 17, 18, 19 | **GO AFTER FIX, page only** | sentences not true with today's server | 18 yes, but not the token logins; 17, 19 read only |
| 20 | **GO AFTER FIX, page only** | same | complete |

Nobody gets more than Odoo gives them, except by F2 in the old legacy mode, which is already on the store.

## Faults
**F1. One refused row hides the value on every row (all; seen on 15). New: 0.13.2 gave it.** See it: an HR officer of company 1, colleagues of company 2 on leave too; read `hr.leave` with `number_of_hours_display`. 0.13.2: 9 rows, 8.0 each. 0.14: 13 rows, 13 times `odoo_access_denied`. Odoo gives 8.0 on those 9 when read one by one. The production server uses this field on 15 and 16; from 17 it uses a stored one, seen right on 20. Correction: in `_orm_any_read` (`bridge_orm.py` 1780), read a refused field row by row and mark only the refused rows.

**F2. Legacy token mode gives the accounts of other companies (18 to 20; seen on 18, 20). Old.** See it: `sudo` mode, reporting user of one company, read `account.account`. The model has `company_ids`, not `company_id`, so `_orm_company_domain` (669) adds nothing. Correction: there, with sudo, add `("company_ids", "in", companies.ids)`.

**F3. A customer's own key still comes out (all). Old, low: the person sees it in Odoo.** (a) The key is the record's name (`_rec_name`): shown in `display_name` and links, found letter by letter by `shop_id ilike`. (b) A computed copy under another name, or an address holding it. (c) An HTML field. Names not covered: `x_shopify_key`, `x_key`, `x_tokens`, `x_secret_code`, `x_license_key`. Correction: apply `looks_like_key` to names and links of such models, refuse text filters on them, cover `html`.

**F4. A filter on the label gives a false 0 (all). New.** A group says "hidden: secret (key c7d4167f)"; filtering on that text answers 0. Correction: refuse a value starting with "hidden: secret".

**F5. Some companies named: less than Odoo with only those ticked (all). Old, by design.** Missing: colleagues whose main company is another one, calendars, and for a branch the parent's journals. Correction: when not sudo, put the named companies in `allowed_company_ids`, without a filter.

**F6. A filter Odoo cannot apply gives every record (15, 16; seen on 15). Old, Odoo does the same.** See it: `display_name ilike "zzz"` on `product.category`. Correction: in `_orm_validate_domain`, refuse a field neither stored nor searchable.

**F7. Business values hidden or refused for nothing (all). New.** "Contains" is refused on a queue number in `queue_token`; in such a field `VF1RFB00X56789123` or `EUR1-FR75-A12B-C3D4` is hidden as a key. Correction: do not take a value with two or more dashes for a key, except a UUID (the vehicle number stays hidden).

**F8. One public employee field refused (15).** `first_contract_date` on `hr.employee`: Odoo gives it to a simple employee, the module refuses it because of the field's groups. Correction: for `hr.employee`, let Odoo's read decide.

## Your five points
1 page line on the simulation (20): **closed**. 2 customer keys: **closed** for your four names, F3 left. 3 bank number found with a number: **closed**, seen on 20, same code on 19. 4 company filter: **closed** when no company is named, else F5. 5 missing secrets, sentences, job wake-up: **closed** (by reading). Older attack 8, HR without `owner_v1`: **closed**.

## Odoo decides: every road
| Road | Reads as | Company filter | Line |
|---|---|---|---|
| Channel, member | that user | Odoo's; ours if some companies are named | `bridge_channel_executor.py` 254, 273, 333 |
| Channel, owner's operations | sudo | metadata only | same, 305 |
| Discuss | that user, plus a guard | as member | same, 399; `bridge_discuss.py` 730 |
| Token, signed member | that user; an administrator as the reporting user | as member | `controllers/bridge_api.py` 463, 555 |
| Token, reporting user or unsigned | reporting user | as member | `bridge_orm.py` 548, 551 |
| Token, legacy | **sudo** | **ours, always; accounts missing (F2)** | `bridge_orm.py` 549, 661, 669 |
| HR, timesheets, all roads | asking or reporting user, never sudo | Odoo's | `bridge_orm.py` 680, 1607 |
| Token, metadata | sudo | no business record | `controllers/bridge_api.py` 292 |

- **Person against Odoo (15, 18, 20):** 14 accounts, every model with records (123, 143, 158): same records, only the system parameters refused. Own login against the signed token, 15 and 20: same counts on 16 models. A company not theirs: `company_invalid`.
- **HR, every field:** never more than Odoo. An employee, a manager and a service user get no wage, private address, PIN or ID, not by filter, sort, group or sum either. Bank numbers show 4 digits. A leave asked for one company on 15 and 20: 13 in all; 9, 2 and 2 for the three companies.
- **Portal, archived, superuser:** refused everywhere, except ordinary models in legacy mode when they are the reporting user (old, no HR).

## Small readings, servers, upgrade
- `id:sum`, lowest and highest id, companies of an account: equal to Odoo for each person. `child_of`: an unreadable id answers like a missing one, but one such id in a list refuses the whole read, where Odoo gives the rest. 20,022 places: 0.2 s at most, 200 rows a read.
- Production server `783325da5` (read only): new features ignored, new shapes converted, no key to pair again. Servers before `9ca283216` do not convert `{"hidden": ...}`.
- Upgrade from 0.12.3 and 0.13.2 (15, 18, 20, clean databases): only the version changes, plus one technical entry on 20. Pairing, jobs and settings stay.

## Store page (lines of 19 and 20; 307 and 315 are one less on 15 to 18)
- **True only after a later server:** 307 "A colleague whose main company is another one is no longer missing"; 239 "Every model your Odoo users can read"; 270 and 315 "HR ... like every app"; 75 "HR, as your Odoo rights allow".
- **Reword now:** 60 "secrets are always hidden" to "known secrets are hidden"; 259 to "Nobody sees more than that one Odoo user can see"; 271 "limited to the companies of the reporting user" is false for accounts on 18 to 20 until F2.
- The other sentences are true.

## Not tried
17 and 19 live; 16 live, so the upgrade and a leave asked for one company there; the token logins on 18; a real older or production server against the module; the pictures' text and the guide pages; the 36 full groups.
