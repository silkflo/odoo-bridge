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
    "res.users.identitycheck",  # the password typed to confirm a sensitive change
})
# This module's own models (pairing keys, member signing key, access log).
NEVER_READ_PREFIXES = ("styd.",)

# 0.13.1: HR models are read like every installed model, as the asking Odoo user (its
# own rights and field groups decide). 0.14: with or without "rules": "owner_v1".

# A field whose name holds one of these as whole words (split on "_") is a secret.
# A SHORT list: no broad name guessing (require_signature, signature, share, keys of
# a grouping... are business fields and stay readable).
SECRET_WORDS = (
    ("password",), ("passwd",), ("client", "secret"), ("api", "key"), ("private", "key"),
    ("access", "token"), ("refresh", "token"), ("signup", "token"), ("totp", "secret"),
)

# THE LIST: secrets by model, exact names (0.14: the same as STYD's own list, for every
# read, with or without "rules"). Each one is a value Odoo signs in, signs or encrypts
# with, or an address that holds such a value. Never a client id, a merchant number, a
# public key or a customer's reference: business data, read as Odoo's rights decide.
CALENDAR_TOKENS = frozenset({"google_calendar_token", "google_calendar_rtoken",
                             "microsoft_calendar_token", "microsoft_calendar_rtoken"})
SECRET_FIELDS = {
    "res.users": frozenset({"password", "new_password", "api_key_ids", "totp_secret", "signup_token",
                            "signup_url", "oauth_access_token", "totp_trusted_device_ids"}) | CALENDAR_TOKENS,
    "res.users.settings": CALENDAR_TOKENS,
    "res.partner": frozenset({"signup_token", "signup_url"}),
    "ir.mail_server": frozenset({"smtp_pass", "smtp_ssl_private_key", "smtp_ssl_certificate"}),
    "fetchmail.server": frozenset({"password"}),
    "payment.token": frozenset({"provider_ref", "acquirer_ref"}),
    # Beyond the owner's list, found on the labs: an IAP account's token, a TURN
    # server's credential, a browser's push keys and the attendance kiosk's URL key.
    "iap.account": frozenset({"account_token"}),
    "iap.account.info": frozenset({"account_token"}),
    "mail.ice.server": frozenset({"credential"}),
    "mail.push.device": frozenset({"keys", "endpoint"}),
    "mail.partner.device": frozenset({"keys", "endpoint"}),
    # (attendance_kiosk_url is the kiosk's address, with the key at its end.)
    "res.company": frozenset({"attendance_kiosk_key", "attendance_kiosk_url", "l10n_gr_edi_aade_key",
                              "peppol_validation_token"}),
    # 0.14: addresses that work without signing in (whoever holds one enters, or acts), and
    # the value that makes them: an automation's webhook, the webhook a server action calls,
    # a conversation's guest link, a shared dashboard, a course invitation, a live survey,
    # a product feed, the self-order page of a point of sale and of each of its tables.
    "base.automation": frozenset({"webhook_uuid", "url"}),
    "ir.actions.server": frozenset({"webhook_url"}),
    "discuss.channel": frozenset({"uuid", "invitation_url"}),
    "mail.channel": frozenset({"uuid", "invitation_url"}),
    "im_livechat.report.channel": frozenset({"uuid"}),
    "spreadsheet.dashboard.share": frozenset({"full_url"}),
    "slide.channel.partner": frozenset({"invitation_link"}),
    "survey.survey": frozenset({"session_link"}),
    "product.feed": frozenset({"url"}),
    "l10n_pl_edi_batch.part": frozenset({"download_url"}),  # (an e-invoicing download, no sign-in)
    "restaurant.table": frozenset({"identifier"}),
    # The one-time code of an e-invoice registration.
    "account_edi_proxy_client.user": frozenset({"peppol_verification_code", "nemhandel_verification_code"}),
    # 0.14: the other keys of Odoo's standard modules (15 to 20) that Odoo gives no group,
    # or a group that is not Settings, and whose names hold no word of SECRET_WORDS.
    "website": frozenset({"plausible_shared_key", "twitter_api_secret", "website_slide_google_app_key"}),
    # Payment terminals: every cashier can read the record (the two endpoints hold
    # their verification key in the address).
    "pos.payment.method": frozenset({
        "consumer_secret", "passkey", "dpopay_bearer_token", "mp_bearer_token", "mp_webhook_secret_key",
        "paytm_merchant_key", "pine_labs_security_token", "qfpay_pos_key", "qfpay_notification_key",
        "viva_com_bearer_token", "viva_com_webhook_verification_key", "viva_com_webhook_endpoint",
        "viva_wallet_bearer_token", "viva_wallet_webhook_verification_key", "viva_wallet_webhook_endpoint"}),
    "pos_mercury.configuration": frozenset({"merchant_pwd"}),
    # Payment providers: the credentials Odoo gives no group on some versions (the others are
    # Settings-only, so hidden by their group).
    "payment.provider": frozenset({"worldline_api_secret", "worldline_webhook_key", "worldline_webhook_secret",
                                   "razorpay_key_secret", "razorpay_webhook_secret", "paymob_hmac_key"}),
    # Tax and e-invoice services.
    "pos.config": frozenset({"l10n_pk_edi_pos_token", "self_ordering_url"}),
    "l10n_eg_edi.thumb.drive": frozenset({"pin"}),
    "l10n_sa_edi.otp.wizard": frozenset({"l10n_sa_otp"}),
    "peppol.registration": frozenset({"account_peppol_migration_key", "peppol_validation_token"}),
    "peppol.config.wizard": frozenset({"account_peppol_migration_key"}),
    # Sign-in values under an older model, or on a set-up screen.
    "auth_totp.wizard": frozenset({"secret", "url"}),
    "google.calendar.credentials": frozenset({"calendar_token", "calendar_rtoken"}),
    "sms.twilio.account.manage": frozenset({"sms_twilio_auth_token"}),
    "payment.acquirer.onboarding.wizard": frozenset({"stripe_secret_key", "paypal_pdt_token"}),
    "payment.provider.onboarding.wizard": frozenset({"paypal_pdt_token"}),
    # The settings screen shows company fields and system parameters without their group.
    "res.config.settings": frozenset({
        "plausible_shared_key", "twitter_api_secret", "website_slide_google_app_key",
        "account_peppol_migration_key", "attendance_kiosk_url", "cloud_storage_google_account_info",
        "gelato_webhook_secret", "geoloc_provider_googlemap_key", "google_custom_search_key",
        "google_maps_static_api_secret", "l10n_gr_edi_aade_key", "l10n_hu_edi_replacement_key",
        "l10n_hu_edi_signature_key", "l10n_jo_edi_secret_key", "l10n_pk_edi_production_auth_token",
        "l10n_pk_edi_test_auth_token", "l10n_tw_edi_ecpay_hashkey", "l10n_tw_edi_ecpay_hashIV", "pad_key",
        "pos_l10n_pk_edi_pos_token", "sfu_server_key", "twilio_account_token", "unsplash_access_key"}),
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
# 0.13.1: a field the reading Odoo user may not read (its field groups, or Odoo's refusal
# when it is read): Odoo's own refusal, for that field only, never a failed read.
HIDDEN_DENIED = "odoo_access_denied"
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


def is_listed_secret(model, name):
    """A secret by its exact name on ``model``, by its exact name on any model, or by the
    short word list: what can be said without the field's definition."""
    return name in SECRET_ANY_MODEL or name in SECRET_FIELDS.get(model, ()) or is_secret_name(name)


def never_read_model(model):
    return isinstance(model, str) and (model in NEVER_READ_MODELS or model.startswith(NEVER_READ_PREFIXES))


def field_groups(field):
    return [g.strip() for g in (getattr(field, "groups", None) or "").split(",") if g.strip()]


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


def hidden_kind(model, field, is_settings_group=None, _seen=()):
    """Why ``field`` of ``model`` is hidden (HIDDEN_*), or None when it is read as is.
    ``is_settings_group(xmlid)``: True for base.group_system and the groups implying it
    (bridge_orm gives it; without it the Settings rule is not applied).
    ``_seen``: the copies already followed (a related field that leads back to itself)."""
    name = field.name
    if is_listed_secret(model, name):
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
    # (0.14: also a copy of a secret of the same model under another name, e.g. a contact's
    #  parent_id.signup_token, and any copy of a value of a model that only holds secrets.)
    if related is not None:
        if never_read_model(related.model_name):
            return HIDDEN_SECRET
        seen = _seen + ((model, name),)
        if (related.model_name, related.name) not in seen:
            inner = hidden_kind(related.model_name, related, is_settings_group, seen)
            if inner:
                return inner
    if name in CODE_FIELDS.get(model, ()):
        return HIDDEN_CODE
    # (0.14: a bank account's own display name is its number.)
    if model == BANK_MODEL and (name in BANK_FIELDS or name == "display_name") or is_bank_field(model, field):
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
