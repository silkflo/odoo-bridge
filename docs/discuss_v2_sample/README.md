# discuss.v2 sample answer

One realistic v2 answer (fictional data), posted in the admin's chat with the assistant on a fresh database
(`mail` + the module), then screenshot in headless Chromium. The answer has: understood-as and filter
lines, a headline figure with a delta, a 4-column table (record links, amounts, shares, ranking bars) with
a total row, a paragraph with two deltas, a closed details block, the "Open in STYD" button and a CSV
attachment. The description it was made from is the shape of
[DISCUSS_CONTRACT.md §12.11](../DISCUSS_CONTRACT.md#1211-a-complete-example).

| File | Odoo | How it was posted |
|---|---|---|
| [18.png](18.png) | `odoo:18.0-20261015`, module `18.0.0.12.0` of the 18.0 line | The module's own path: `styd.discuss.inbox._deliver` (validation), then the Discuss job (`_process_answers` → `_post_v2`: record checks as the asker, CSV attachment on the chat, `_post_bot`). |
| [16.png](16.png) | `odoo:16.0-20250909`, an early 0.12 build of the 16.0 line | Made before the 16.0 branch had v2 code. The HTML and the CSV come from the 18.0 line's `bridge_discuss_v2.render`, and are posted as the assistant with the same `message_post` call as `_post_bot` plus `attachment_ids`. |

On both, the stored message body equals the HTML that was built: the sanitizer changed nothing. The
button's link is `https://speaktoyourdatabase.com/chat?workspace=42&thread=ckx9q2m7p4w8r1t6y0u5i2o3a`, a
fictional workspace and thread. Odoo 16 draws buttons in capitals ("OPEN IN STYD").

On 16.0 `bridge_discuss_v2.py` is the 18.0 file unchanged, posted by the module's own `_post_v2` in a
`mail.channel`: the same description gives the HTML of 16.png. `test_discuss_v2` checks on 16 that the
stored body equals it.

On 15.0 (this branch) the file writes the Bootstrap 4 forms of three classes (DISCUSS_CONTRACT.md §12.10).
Screenshots on Odoo 15 (`odoo:15.0`, module `15.0.0.12.3`, demo data, posted with `_post_bot` after
`bridge_discuss_v2.render`, stored body equal to the built HTML): the store page's
`styd_odoo_bridge/static/description/images/discuss-v2-answer.png` and `discuss-v2-csv.png`.
