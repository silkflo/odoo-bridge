"""0.14: a key kept in a customer's own text field (x_token, shopify_token, x_app_secret).

The secret list (bridge_orm_any) holds exact names, and never "token" or "secret" alone:
a "token" is also the queue number of a clinic. So a text field that is not Odoo's own
is decided value by value, by its name AND the shape of the value together:

- the name ends with one of KEY_WORDS, whole words only (x_app_secret, authToken), and
- the value looks like a key (looks_like_key: 16 characters or more, no space, letters
  and digits mixed), or one of its words does ("Live key: ...", two keys on two lines).

A few short names are on the list as they stand (KEY_NAMES). An HTML field is checked like a
text, on what it shows and inside its tags (a key in a link's address). The name of a record
that has such a field, and the links to it, follow the same rule (bridge_orm): a custom module
may name a record with its key ("Shop (key)").

Both: that one value comes back as its marker, the rest is read. Else it is shown as it
is. A sort and a group are answered (a key's group is a mark, its count and sums stay).
A filter takes the whole value only, so that nobody finds a key letter by letter.

The same words and limits as STYD's own server (odooCustomKeys.ts), checked on the same
made-up names and values (tests/data/custom_module_keys.json); KEY_NAMES, HTML and record
names are checked here only. Pure: no Odoo here.
"""

import functools
import html
import re

# The words a key's name ends with ("key" alone is not one: sort_key, external_key).
KEY_WORDS = (
    "token", "secret", "passphrase", "passcode", "pwd", "bearer", "jwt", "hmac", "salt", "credential",
    "credentials", "apikey", "api_key", "secret_key", "secretkey", "private_key", "privatekey",
    "consumer_key", "auth_key", "authkey", "access_key", "accesskey", "app_key", "appkey", "client_key",
    "signing_key", "signature_key", "encryption_key", "hmac_key", "webhook_key", "shared_key",
    "security_key", "server_key", "service_key", "session_key", "master_key", "merchant_key",
    "account_key", "subscription_key", "integration_key", "passkey", "apitoken", "accesstoken",
    "authtoken", "clientsecret", "appsecret", "apisecret",
)
# Whole names, exactly these (a customer's own: Odoo's never start with "x_").
KEY_NAMES = frozenset({"x_shopify_key", "x_key", "x_tokens", "x_secret_code", "x_license_key"})
# What may follow the word: which one of several (x_token_live, x_studio_token_1).
_TRAILING = re.compile(r"_(?:live|prod|production|test|sandbox|staging|dev|old|new|backup|api|v?[0-9]+)\Z")
_CAMEL = re.compile(r"([a-z0-9])([A-Z])")
_PUBLIC = re.compile(r"(?:^|_)(?:public|publishable)(?:_|\Z)")

# Odoo's own fields (15 to 20) whose name ends that way and that are not on the secret
# list: read as before.
ODOO_OWN_FIELDS = frozenset({
    "calendar.calendar.google_sync_token", "calendar.user.google_sync_token",
    "google.calendar.credentials.calendar_sync_token", "iap.account.show_token",
    "mail.test.track.groups.secret", "microsoft.calendar.credentials.calendar_sync_token",
    "payment.transaction.toss_payments_payment_secret", "pos.payment.method.consumer_key",
    "res.company.gelato_webhook_secret", "res.company.l10n_hu_edi_signature_key",
    "res.company.l10n_in_edi_token", "res.company.l10n_jo_edi_secret_key",
    "res.company.l10n_pk_edi_production_auth_token", "res.company.l10n_pk_edi_test_auth_token",
    "res.company.l10n_pl_edi_session_key", "res.company.l10n_vn_edi_token",
    "res.company.sms_twilio_auth_token",
    "res.config.settings.cloud_storage_google_service_account_key",
    "res.config.settings.has_plausible_shared_key", "res.config.settings.turnstile_secret_key",
    "res.users.google_calendar_sync_token", "res.users.microsoft_calendar_sync_token",
    "res.users.settings.google_calendar_sync_token", "res.users.settings.microsoft_calendar_sync_token",
    "survey.user_input.invite_token",
})

TEXT_TYPES = frozenset({"char", "text", "html"})


@functools.lru_cache(maxsize=20000)  # (the names of fields, asked again at every read)
def ends_like_key_name(name):
    f = _CAMEL.sub(r"\1_\2", str(name or "").strip()).lower()
    while _TRAILING.search(f):
        f = _TRAILING.sub("", f)
    if _PUBLIC.search(f):
        return False
    return f in KEY_NAMES or any(f == word or f.endswith("_" + word) for word in KEY_WORDS)


def is_key_name(model, name):
    """A field that is not Odoo's own and is named like a key."""
    return ends_like_key_name(name) and "%s.%s" % (model, name) not in ODOO_OWN_FIELDS


def is_key_field(field):
    """A text field named like a key, or a related copy of one, under any name."""
    seen = set()
    while field is not None and field.type in TEXT_TYPES and (field.model_name, field.name) not in seen:
        if is_key_name(field.model_name, field.name):
            return True
        seen.add((field.model_name, field.name))
        field = getattr(field, "related_field", None) if getattr(field, "related", None) else None
    return False


_TAG = re.compile(r"<[^<>]*>")
_SCHEME = re.compile(r"^(?:bearer|basic|token)\s+", re.IGNORECASE)
# The first characters some providers give all their keys.
_KNOWN_START = re.compile(
    r"^(?:AKIA|ASIA|[srp]k_(?:live|test)_|whsec_|shp[a-z]{2}_|xox[a-z]-|gh[a-z]_|glpat-|c[ks]_[0-9a-f]{8}|SG\.|eyJ)")


# What stands around a word in a text, in an HTML tag and in a link's address.
_AROUND = re.compile(r"[\s\"'`<>=&?#,;()\[\]{}|]+")


def looks_like_key(value):
    """A key (_is_key), or a text with a key among its words. An HTML is checked without its
    tags, with its tags taken out (a key cut by one), and as it is written (a link's address)."""
    if not isinstance(value, str):
        return False
    texts = [value]
    if "<" in value:
        texts = [html.unescape(t) for t in (_TAG.sub(" ", value), _TAG.sub("", value), value)]
    return any(_is_key(text) or _has_key(text) for text in texts)


def _has_key(text):
    words = _AROUND.split(text.strip())
    if len(words) < 2:
        return False
    # (A word that is an address: each of its steps too.)
    return "-----BEGIN " in text \
        or any(_is_key(w) or "://" in w and any(_is_key(step) for step in w.split("/")) for w in words)


def _is_key(value):
    """16 characters or more, no space ("Bearer " apart), letters and digits mixed as chance
    mixes them: inside the parts between separators, one pair of neighbours in six or more
    changes kind (small letter, capital, digit). A date, "PKG-20261224-0042" or
    "LEVEL2-NORTH-GATE" change kind between their parts only. Or 28 letters of one case and
    more in a row."""
    if not isinstance(value, str):
        return False
    if "<" in value:  # (HTML: what the field shows, without its tags)
        value = html.unescape(_TAG.sub(" ", value))
    v = _SCHEME.sub("", value.strip())
    if v.startswith("-----BEGIN "):
        return True
    if len(v) < 16 or re.search(r"\s", v) or not re.search(r"[A-Za-z]", v):
        return False
    if _KNOWN_START.match(v) and re.search(r"[0-9]", v):
        return True
    if re.search(r"[a-z]{28}|[A-Z]{28}", v):
        return True
    changes = pairs = 0
    for part in re.split(r"[^A-Za-z0-9]+", v):
        # (A word with its capital is one kind: "Harbor".)
        kinds = re.sub(r"[A-Z](?=[a-z]{3})", "a", part)
        kinds = re.sub(r"[0-9]", "0", re.sub(r"[A-Z]", "A", re.sub(r"[a-z]", "a", kinds)))
        pairs += max(0, len(kinds) - 1)
        changes += sum(1 for a, b in zip(kinds, kinds[1:]) if a != b)
    mixed_case = re.search(r"[a-z]", v) and re.search(r"[A-Z]", v)
    return changes >= (5 if mixed_case else 4) and changes >= pairs / 6


def is_filter_allowed(operator, value):
    """The whole value, exactly, or whether it is set. A value that itself looks like a key
    is not tested (the answer would say whether it is the right one)."""
    if operator in ("=", "!="):
        return not isinstance(value, (list, tuple)) and not looks_like_key(value)
    if operator in ("in", "not in"):
        return isinstance(value, (list, tuple)) and not any(looks_like_key(v) for v in value)
    return False
