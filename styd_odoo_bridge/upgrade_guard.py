"""Upgrade guard: this module's data files never break an upgrade because of
required fields that other modules add to the tables they write.

During an upgrade, Odoo loads every installed module in dependency order, so
this module (base and mail only) loads its data before account, website and
the rest. A row it inserts then leaves their NOT NULL columns null: 0.11.0
failed so on res_partner.autopost_bills (account, Odoo 17+ schema), and a new
view fails so on ir_ui_view.visibility (website, Odoo 20). A fresh install is
not affected: installed modules load first.

  * No data file creates a business record (res.partner and the like): those
    are created from code once every module is loaded (the bot: ensure_bot).
  * For the technical records a data file must create (views, menus, actions,
    crons, groups, access rows, and the ir.model* rows of this module's own
    models), ``relax`` runs before this module's data in every upgrade
    (migrations/0.0.0/pre-guard.py) and drops NOT NULL on the columns of those
    tables that are NOT NULL, have no database default and that the registry
    does not know yet. ``restore`` runs once every module is loaded
    (migrations/0.0.0/end-guard.py): it fills the nulls with the field's own
    default and sets NOT NULL again.

No ``odoo.addons`` import: the pre- script loads this file by its path, before
the new code of the module is imported.
"""

import ast
import csv
import logging
import os
import re

from lxml import etree

_logger = logging.getLogger(__name__)

MODULE = "styd_odoo_bridge"
ROOT = os.path.dirname(os.path.abspath(__file__))
TAG_MODELS = {"menuitem": "ir.ui.menu", "template": "ir.ui.view", "act_window": "ir.actions.act_window"}
# Rows Odoo itself writes for this module's own models and data, in an upgrade.
META_MODELS = ("ir.model", "ir.model.fields", "ir.model.fields.selection", "ir.model.constraint",
               "ir.model.relation", "ir.model.data")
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


def guarded_tables(env):
    """The tables an upgrade of this module inserts rows into (parents of
    ``_inherits`` included: an ir.cron row is an ir_act_server row too)."""
    tables = set()
    for name in list(data_record_models()) + list(META_MODELS):
        if name not in env:
            continue
        model = env[name]
        tables.add(model._table)
        tables.update(env[parent]._table for parent in model._inherits)
    return sorted(t for t in tables if _IDENT.match(t))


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


def _columns(cr, table, nullable):
    cr.execute("""
        SELECT column_name FROM information_schema.columns
         WHERE table_schema = current_schema() AND table_name = %s
           AND is_nullable = %s AND column_default IS NULL
    """, [table, "YES" if nullable else "NO"])
    return [name for (name,) in cr.fetchall() if _IDENT.match(name)]


def _models_on(env, table):
    return [env[name] for name in env.registry if not env[name]._abstract and env[name]._table == table]


def relax(env):
    """Before this module's data loads in an upgrade: drop NOT NULL on the
    columns of the guarded tables that the registry does not know yet (they
    belong to modules loaded after this one). Returns [(table, column)]."""
    relaxed = []
    for table in guarded_tables(env):
        known = set()
        for model in _models_on(env, table):
            known |= {name for name, field in model._fields.items() if field.store and field.column_type}
        for column in _columns(env.cr, table, nullable=False):
            if column in known:
                continue
            env.cr.execute('ALTER TABLE "%s" ALTER COLUMN "%s" DROP NOT NULL' % (table, column))
            relaxed.append((table, column))
    if relaxed:
        _logger.info("STYD upgrade guard: NOT NULL lifted while modules load: %s",
                     ", ".join("%s.%s" % pair for pair in relaxed))
    return relaxed


def restore(env):
    """Once every module is loaded: for each required field that a module this
    one does not depend on adds to a guarded table, and whose column is
    nullable, fill the nulls with the field's default and set NOT NULL again.
    Returns [(table, column)]."""
    closure = dependency_closure(env.cr)
    restored = []
    for table in guarded_tables(env):
        nullable = set(_columns(env.cr, table, nullable=True))
        for model in _models_on(env, table):
            for name, field in model._fields.items():
                if name not in nullable or not (field.store and field.required and field.column_type):
                    continue
                if not set(getattr(field, "_modules", None) or ()) - closure:
                    continue
                default = model.default_get([name]).get(name)
                if default is None or not isinstance(default, (str, int, float, bool)):
                    _logger.warning("STYD upgrade guard: %s.%s left without NOT NULL (no simple default)", table, name)
                    continue
                env.cr.execute('UPDATE "%s" SET "%s" = %%s WHERE "%s" IS NULL' % (table, name, name), [default])
                env.cr.execute('ALTER TABLE "%s" ALTER COLUMN "%s" SET NOT NULL' % (table, name))
                nullable.discard(name)
                restored.append((table, name))
    if restored:
        _logger.info("STYD upgrade guard: NOT NULL set again: %s", ", ".join("%s.%s" % pair for pair in restored))
    return restored
