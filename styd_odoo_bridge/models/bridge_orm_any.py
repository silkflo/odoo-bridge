"""0.13: every installed model the asking Odoo user can read (docs/ANY_INSTALLED_MODEL_0_13.md).

Odoo is the source of truth: a model outside the 0.12 allow-list (custom models,
Studio models, any installed module's models) is read as the asking member's own
Odoo user over the outbound channel, and as the reporting user on the HTTP token
path. Never with sudo. Odoo's access rights and record rules decide; only secrets
stay hidden, and they never fail a read: they come back as a marker.

This file holds the pure rules (no Odoo model): which models are never read,
which fields are secrets and how a hidden value looks. bridge_orm.py applies them.
"""

import re

# The capability STYD reads in /health's supported_features (a closed list, as 0.12's).
ANY_MODEL_CAPABILITY = "any_installed_model_v1"

# 0.13: the owner's rule on the allow-listed models too, when STYD asks for it with
# "rules": "owner_v1" (channel args, HTTP body, ?rules= on the fields route). Without
# it the allow-listed models answer as in 0.12, byte for byte (an older STYD).
OWNER_RULE_CAPABILITY = "owner_rule_v1"
OWNER_RULES = "owner_v1"

# Odoo refused the asking user this read (access rights, record rules, field groups).
# Distinct from 0.12's access_denied (sale.report and the other own-rights models,
# unchanged) so STYD can say plainly that Odoo, not STYD, refused it.
ODOO_ACCESS_DENIED = "odoo_access_denied"
ODOO_ACCESS_DENIED_STATUS = 403
ODOO_ACCESS_DENIED_DETAIL = "Odoo's access rights do not let this Odoo user read this."

# Whole models never read, whoever asks: they hold secrets and nothing else.
NEVER_READ_MODELS = frozenset({
    "ir.config_parameter",      # system parameters (keys, tokens, secrets of every module)
    "res.users.apikeys",        # API keys
    "auth_totp.device",         # trusted devices (an API key model)
    "certificate.key",          # private keys (certificate module, 18+)
})
# This module's own models (pairing keys, member signing key, access log).
NEVER_READ_PREFIXES = ("styd.",)

# HR is unchanged in 0.13: its own walled list (bridge_orm.ORM_HR_FIELDS), member-only.
# Any other HR model stays refused, as in 0.12.
HR_PREFIXES = ("hr.", "resource.")

# A field whose name holds one of these as whole words (split on "_") is a secret.
# A SHORT list: no broad name guessing (require_signature, signature, share, keys of
# a grouping... are business fields and stay readable).
SECRET_WORDS = (
    ("password",), ("passwd",), ("client", "secret"), ("api", "key"), ("private", "key"),
    ("access", "token"), ("refresh", "token"), ("signup", "token"), ("totp", "secret"),
)

# Secrets by model, whatever their name.
SECRET_FIELDS = {
    "res.users": frozenset({"password", "new_password", "api_key_ids", "totp_secret", "signup_token",
                            "signup_url", "oauth_access_token", "totp_trusted_device_ids"}),
    "res.partner": frozenset({"signup_token", "signup_url"}),
    "ir.mail_server": frozenset({"smtp_pass", "smtp_ssl_private_key", "smtp_ssl_certificate"}),
    "fetchmail.server": frozenset({"password"}),
    "payment.token": frozenset({"provider_ref", "acquirer_ref"}),
    # Beyond the owner's list, found on the labs: an IAP account's token, a TURN
    # server's credential, a browser's push keys and the attendance kiosk's URL key.
    "iap.account": frozenset({"account_token"}),
    "mail.ice.server": frozenset({"credential"}),
    "mail.push.device": frozenset({"keys"}),
    "res.company": frozenset({"attendance_kiosk_key"}),
}
# A field of this name is a secret on every model (portal links).
SECRET_ANY_MODEL = frozenset({"access_token"})

# Payment providers (payment.acquirer on Odoo 15): every credential a provider module
# adds. Odoo puts them behind Settings' group; anything a provider module adds as text
# is treated the same (keys, secrets, webhook tokens), never guessed by name.
PAYMENT_PROVIDER_MODELS = frozenset({"payment.provider", "payment.acquirer"})
PAYMENT_BASE_MODULES = frozenset({"payment"})
SYSTEM_GROUP = "base.group_system"

# A text, char or file field Odoo restricts to Settings (base.group_system, or a group
# that implies it) is a secret: Odoo's own boundary, not a list of names. On the labs
# (Odoo 15 to 20, every installed module) all such fields are credentials or technical
# setup (passwords, OAuth tokens, API keys, page passwords, server code, callbacks).
SETTINGS_ONLY_TYPES = frozenset({"char", "text", "html", "binary"})

# The Python code of automations, server actions and scheduled actions.
CODE_FIELDS = {
    "base.automation": frozenset({"code"}),
    "ir.actions.server": frozenset({"code"}),
    "ir.cron": frozenset({"code"}),
}

# Bank account numbers: shown as their last 4 characters.
BANK_MODEL = "res.partner.bank"
# Bank account numbers: acc_number up to 19, account_number from 20.
BANK_FIELDS = frozenset({"acc_number", "sanitized_acc_number", "bank_acc_number", "account_number",
                         "sanitized_account_number", "bank_account_number", "partner_bank_account_number"})
BANK_WORDS = ("iban",)

# What a hidden value is (the "hidden" key of a marker, and of /fields' description).
HIDDEN_SECRET = "secret"
HIDDEN_CODE = "code"
HIDDEN_FILE = "file"
HIDDEN_LAST4 = "last4"
HIDDEN_HR = "hr"
# Read (then masked or sized) rather than skipped.
HIDDEN_READ = frozenset({HIDDEN_LAST4, HIDDEN_FILE})

# A named one2many / many2many returns at most this many [id, name] pairs per record.
X2MANY_MAX = 100

_WORD_SPLIT = re.compile(r"[^a-z0-9]+")


def name_words(name):
    return [w for w in _WORD_SPLIT.split(str(name or "").lower()) if w]


def has_words(words, phrase):
    n = len(phrase)
    return any(tuple(words[i:i + n]) == phrase for i in range(len(words) - n + 1))


def is_secret_name(name):
    """The short whole-word list: password, passwd, client_secret, api_key, private_key,
    access_token, refresh_token, signup_token, totp_secret."""
    words = name_words(name)
    return any(has_words(words, phrase) for phrase in SECRET_WORDS)


def never_read_model(model):
    return isinstance(model, str) and (model in NEVER_READ_MODELS or model.startswith(NEVER_READ_PREFIXES))


def hr_model(model):
    return isinstance(model, str) and model.startswith(HR_PREFIXES)


def field_groups(field):
    return [g.strip() for g in (getattr(field, "groups", None) or "").split(",") if g.strip()]


def hr_group_field(field):
    """A field Odoo keeps for HR officers (an hr / hr_* group): HR is unchanged in 0.13."""
    for xmlid in field_groups(field):
        module = xmlid.split(".", 1)[0]
        if module == "hr" or module.startswith("hr_"):
            return True
    return False


def payment_credential(model, field):
    if model not in PAYMENT_PROVIDER_MODELS:
        return False
    if SYSTEM_GROUP in field_groups(field):
        return True
    module = getattr(field, "_module", None)
    return bool(module) and module not in PAYMENT_BASE_MODULES and field.type in ("char", "text")


def bank_number(record):
    """A bank account's number (acc_number up to 19, account_number from 20)."""
    for name in ("account_number", "acc_number"):
        if name in record._fields:
            return record[name]
    return False


def is_bank_field(model, field):
    if field.type != "char":
        return False
    if field.name in BANK_FIELDS:
        return True
    words = name_words(field.name)
    return any(w in words for w in BANK_WORDS)


def settings_only(field, is_settings_group):
    """True when Odoo restricts this text, char or file field to Settings: every group
    of its ``groups`` is base.group_system or implies it (``is_settings_group(xmlid)``)."""
    if field.type not in SETTINGS_ONLY_TYPES or is_settings_group is None:
        return False
    groups = field_groups(field)
    if not groups or any(g.startswith("!") for g in groups):
        return False
    return all(is_settings_group(g) for g in groups)


def hidden_kind(model, field, is_settings_group=None):
    """Why ``field`` of ``model`` is hidden (HIDDEN_*), or None when it is read as is.
    ``is_settings_group(xmlid)``: True for base.group_system and the groups implying it
    (bridge_orm gives it; without it the Settings rule is not applied)."""
    name = field.name
    if name in SECRET_ANY_MODEL or name in SECRET_FIELDS.get(model, ()) or is_secret_name(name):
        return HIDDEN_SECRET
    if settings_only(field, is_settings_group):
        # (server code is Settings-only too: it keeps its own marker)
        return HIDDEN_CODE if name in CODE_FIELDS.get(model, ()) else HIDDEN_SECRET
    if payment_credential(model, field):
        return HIDDEN_SECRET
    relation = getattr(field, "comodel_name", None)
    if relation and never_read_model(relation):
        return HIDDEN_SECRET
    related = getattr(field, "related_field", None) if getattr(field, "related", None) else None
    if related is not None and related is not field and related.model_name != model:
        inner = hidden_kind(related.model_name, related, is_settings_group)
        if inner:
            return inner
    if name in CODE_FIELDS.get(model, ()):
        return HIDDEN_CODE
    if hr_group_field(field):
        return HIDDEN_HR
    if model == BANK_MODEL and name in BANK_FIELDS or is_bank_field(model, field):
        return HIDDEN_LAST4
    if field.type == "binary":
        return HIDDEN_FILE
    return None


_HUMAN_SIZE = re.compile(r"^\d+(?:\.\d+)? [A-Za-z]+$")


def file_size(value):
    """The size Odoo gives for a file read with bin_size ("22.00 bytes", as text or
    bytes), or None. Anything else (the content itself) is never passed on."""
    if isinstance(value, (bytes, bytearray, memoryview)):
        value = bytes(value)[:40].decode("ascii", "replace")
    if isinstance(value, str) and len(value) <= 32 and _HUMAN_SIZE.match(value):
        return value
    return None


def last4(value):
    """A bank account number as its last 4 letters or digits: ``****1234``."""
    if not value or not isinstance(value, str):
        return value
    chars = [c for c in value if c.isalnum()]
    return "****" + "".join(chars[-4:]) if len(chars) > 4 else "****"


def marker(kind, **extra):
    out = {"hidden": kind}
    out.update(extra)
    return out
