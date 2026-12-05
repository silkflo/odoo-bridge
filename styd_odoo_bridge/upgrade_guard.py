"""Upgrade guard: this module's data files never break an upgrade because of
required fields that other modules add to the tables they write, and the guard
never weakens a constraint.

During an upgrade, Odoo loads every installed module in dependency order, so
this module (base and mail only) loads its data before account, website and
the rest. A row it inserts then leaves their columns out of the INSERT, and a
NOT NULL column with no database default refuses the row: 0.11.0 failed so on
res_partner.autopost_bills (account), and a new view fails so on
ir_ui_view.visibility (website, Odoo 20). A fresh install is not affected:
installed modules load first.

  * No data file creates a business record (res.partner and the like): those
    are created from code once every module is loaded (the bot: ensure_bot).
  * For the technical records a data file must create (views, menus, actions,
    crons, groups, access rows, and the ir.model* rows of this module's own
    models), ``set_defaults`` runs before this module's data in every upgrade
    (migrations/0.0.0/pre-guard.py). On the columns of those tables that are
    NOT NULL, have no database default and that the registry does not know yet,
    it sets a column DEFAULT equal to the field's own declared default (read
    from the module that defines the field). NOT NULL is never dropped. Which
    columns were changed is recorded (ir_config_parameter RECORD_KEY).
  * ``drop_defaults`` removes those DEFAULTs: at the end of the upgrade
    (migrations/0.0.0/end-guard.py), or, if the upgrade stopped between the two
    (Odoo commits after each module, so a crash there keeps the DEFAULTs), at
    the next registry load (_register_hook of styd.odoo.bridge.service) or the
    next upgrade (pre-guard), with a warning in the log.

No ``odoo.addons`` import at module level: the pre- script loads this file by
its path, before the new code of the module is imported.
"""

import ast
import csv
import importlib
import json
import logging
import os
import re

from lxml import etree

_logger = logging.getLogger(__name__)

MODULE = "styd_odoo_bridge"
ROOT = os.path.dirname(os.path.abspath(__file__))
RECORD_KEY = "styd_odoo_bridge.upgrade_guard_defaults"
TAG_MODELS = {"menuitem": "ir.ui.menu", "template": "ir.ui.view", "act_window": "ir.actions.act_window"}
# Rows Odoo itself writes for this module's own models and data, in an upgrade.
META_MODELS = ("ir.model", "ir.model.fields", "ir.model.fields.selection", "ir.model.constraint",
               "ir.model.relation", "ir.model.data")
PLAIN = (str, int, float, bool)
_IDENT = re.compile(r"^[a-z_][a-z0-9_]*$")


def data_record_models(root=ROOT):
    """{model: [file, ...]} for every record the manifest's data files create."""
    with open(os.path.join(root, "__manifest__.py"), encoding="utf-8") as fh:
        manifest = ast.literal_eval(fh.read())
    found = {}
    for rel in manifest.get("data", []) + manifest.get("demo", []):
        path = os.path.join(root, rel)
        models = set()
        if rel.endswith(".xml"):
            tree = etree.parse(path)
            models |= {el.get("model") for el in tree.iter("record")}
            models |= {TAG_MODELS[el.tag] for el in tree.iter(*TAG_MODELS)}
        elif rel.endswith(".csv"):
            with open(path, encoding="utf-8") as fh:
                if next(csv.reader(fh), None):
                    models.add(os.path.basename(rel)[:-4].replace("_", "."))
        for model in models:
            found.setdefault(model, []).append(rel)
    return found


def guarded_models(env):
    """{table: [model, ...]}: the tables an upgrade of this module inserts rows
    into (parents of ``_inherits`` included: an ir.cron row is an ir_act_server
    row too), with the models stored in each."""
    tables = {}
    for name in list(data_record_models()) + list(META_MODELS):
        if name not in env:
            continue
        model = env[name]
        for model_name in [name] + list(model._inherits):
            table = env[model_name]._table
            if _IDENT.match(table):
                tables.setdefault(table, [])
                if model_name not in tables[table]:
                    tables[table].append(model_name)
    return dict(sorted(tables.items()))


def guarded_tables(env):
    return list(guarded_models(env))


def dependency_closure(cr):
    """This module and every module it depends on, directly or not."""
    cr.execute("""
        WITH RECURSIVE deps(name) AS (
            SELECT %s::varchar
            UNION
            SELECT d.name FROM ir_module_module_dependency d
              JOIN ir_module_module m ON m.id = d.module_id
              JOIN deps ON deps.name = m.name
        ) SELECT name FROM deps
    """, [MODULE])
    return {name for (name,) in cr.fetchall()}


def bare_not_null_columns(cr, table):
    """NOT NULL columns of ``table`` without a database default."""
    cr.execute("""
        SELECT column_name FROM information_schema.columns
         WHERE table_schema = current_schema() AND table_name = %s
           AND is_nullable = 'NO' AND column_default IS NULL
    """, [table])
    return [name for (name,) in cr.fetchall() if _IDENT.match(name)]


def column_default(cr, table, column):
    cr.execute("""
        SELECT column_default FROM information_schema.columns
         WHERE table_schema = current_schema() AND table_name = %s AND column_name = %s
    """, [table, column])
    row = cr.fetchone()
    return row[0] if row else None


def _model_classes(module):
    from odoo import models
    registry = getattr(models.MetaModel, "module_to_models", None)
    if registry is None:
        registry = getattr(models.MetaModel, "_module_to_models__", {})
    return registry.get(module, [])


def declared_default(cr, models, column):
    """(value, module): the default that the module defining field ``column`` of
    one of ``models`` declares for it, read from its model class (its Python is
    imported if it is not yet). The last defining module wins, as in Odoo.
    None when no plain default (str, int, float, bool) is declared."""
    from odoo import fields
    names = tuple("field_%s__%s" % (model.replace(".", "_"), column) for model in models)
    cr.execute("SELECT module FROM ir_model_data WHERE model = 'ir.model.fields' AND name IN %s ORDER BY id",
               [names])
    modules = list(dict.fromkeys(module for (module,) in cr.fetchall()))
    found = None
    for module in modules:
        try:
            importlib.import_module("odoo.addons." + module)
        except Exception:
            _logger.warning("STYD upgrade guard: could not read module %s for %s", module, column, exc_info=True)
            continue
        for cls in _model_classes(module):
            inherit = getattr(cls, "_inherit", None) or ()
            inherit = [inherit] if isinstance(inherit, str) else list(inherit)
            if not ({getattr(cls, "_name", None)} | set(inherit)) & set(models):
                continue
            field = cls.__dict__.get(column)
            if not isinstance(field, fields.Field):
                continue
            args = getattr(field, "_args__", None) or getattr(field, "args", None) or {}
            if "default" in args:
                value = args["default"]
                found = (value, module) if isinstance(value, PLAIN) else None
    return found


# ---------------------------------------------------------------------------
# the record of the DEFAULTs this guard set
# ---------------------------------------------------------------------------
def load_record(cr):
    cr.execute("SELECT value FROM ir_config_parameter WHERE key = %s", [RECORD_KEY])
    row = cr.fetchone()
    if not row:
        return None
    try:
        return [entry for entry in json.loads(row[0] or "[]") if len(entry) == 3]
    except ValueError:
        return []


def _save_record(cr, entries):
    cr.execute("""
        INSERT INTO ir_config_parameter (key, value, create_date, write_date)
        VALUES (%s, %s, NOW() AT TIME ZONE 'UTC', NOW() AT TIME ZONE 'UTC')
        ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value, write_date = EXCLUDED.write_date
    """, [RECORD_KEY, json.dumps(entries)])


def _clear_record(cr):
    cr.execute("DELETE FROM ir_config_parameter WHERE key = %s", [RECORD_KEY])


def set_default(cr, table, column, value):
    """Set ``value`` as the DEFAULT of ``table.column`` and add it to the record."""
    if not (_IDENT.match(table) and _IDENT.match(column)):
        raise ValueError("bad identifier")
    cr.execute('ALTER TABLE "%s" ALTER COLUMN "%s" SET DEFAULT %%s' % (table, column), [value])
    entries = [e for e in (load_record(cr) or []) if (e[0], e[1]) != (table, column)]
    entries.append([table, column, column_default(cr, table, column)])
    _save_record(cr, entries)


def drop_defaults(cr, leftover=False):
    """Drop every DEFAULT the record lists (only where it is still the one this
    guard set), then clear the record. ``leftover``: they were left by an upgrade
    that stopped before its end step. Returns [(table, column)]."""
    entries = load_record(cr)
    if entries is None:
        return []
    dropped = []
    for table, column, text in entries:
        if not (_IDENT.match(table) and _IDENT.match(column)):
            continue
        if column_default(cr, table, column) == text:
            cr.execute('ALTER TABLE "%s" ALTER COLUMN "%s" DROP DEFAULT' % (table, column))
            dropped.append((table, column))
    _clear_record(cr)
    names = ", ".join("%s.%s" % pair for pair in dropped) or "none"
    if leftover:
        _logger.warning("STYD upgrade guard: DEFAULT left by an upgrade that stopped before its end step, "
                        "now dropped: %s", names)
    else:
        _logger.info("STYD upgrade guard: DEFAULT dropped at the end of the upgrade: %s", names)
    return dropped


def set_defaults(env):
    """Before this module's data loads in an upgrade: on the guarded tables, give
    each NOT NULL column without default that the registry does not know yet
    (it belongs to a module loaded after this one) a DEFAULT equal to the field's
    declared default. Returns [(table, column, value)]."""
    cr = env.cr
    if load_record(cr) is not None:
        drop_defaults(cr, leftover=True)
    applied, missing = [], []
    for table, models in guarded_models(env).items():
        known = set()
        for name in env.registry:
            model = env[name]
            if not model._abstract and model._table == table:
                known |= {fname for fname, field in model._fields.items() if field.store and field.column_type}
        for column in bare_not_null_columns(cr, table):
            if column in known:
                continue
            found = declared_default(cr, models, column)
            if found is None:
                missing.append("%s.%s" % (table, column))
                continue
            set_default(cr, table, column, found[0])
            applied.append((table, column, found[0]))
    if applied:
        _logger.info("STYD upgrade guard: DEFAULT set while modules load: %s",
                     ", ".join("%s.%s = %r" % item for item in applied))
    if missing:
        _logger.warning("STYD upgrade guard: no plain declared default for %s; a row inserted now would fail",
                        ", ".join(missing))
    return applied
