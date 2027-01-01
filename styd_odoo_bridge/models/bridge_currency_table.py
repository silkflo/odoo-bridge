"""0.14, Odoo 18 and 19: the reports of a user whose companies have several currencies.

Odoo converts the amounts of sale.report, purchase.report and account.invoice.report with a
temporary table of rates, and PostgreSQL refuses to make any table in the read-only
transaction of a read (ReadOnlySqlTransaction). In that transaction only, the same rates,
from Odoo's own queries, are written inside the report's query instead. Nothing is written,
the rights are not touched, and Odoo's own screens keep Odoo's own way.

With one currency Odoo makes no table: nothing changes. Odoo 15, 16, 17 and 20 never make
one: the same file is there, and install() finds nothing to do.
"""

from odoo import fields

COLUMNS = "company_id, period_key, date_from, date_next, rate_type, rate"
NEEDED = ("_check_currency_table_monocurrency", "_get_table_builder_domestic_currency", "_get_table_builder_current")


def rates_in_the_query(currency, companies):
    """What Odoo's _create_currency_table puts in its table for one period, today's rates."""
    from odoo.tools import SQL  # (here: Odoo 15 and 16 do not have it)

    today, main = fields.Date.today(), currency.env.company
    domestic = companies.filtered(lambda c: c.currency_id == main.currency_id)
    builders = [currency._get_table_builder_domestic_currency(domestic, False)] if domestic else []
    factor = main.currency_id._get_rates(main, today)[main.currency_id.id]
    builders.append(currency._get_table_builder_current("period", main, companies - domestic, today, factor))
    return SQL("(%s) AS account_currency_table(" + COLUMNS + ")",
               SQL(" UNION ALL ").join(SQL("(%s)", builder) for builder in builders))


def install(registry):
    """On each load of the registry: account may be loaded after this module, or not be there."""
    Currency = registry["res.currency"]
    original = getattr(Currency, "_get_simple_currency_table", None)
    if original is None or getattr(original, "styd", False) or not all(hasattr(Currency, n) for n in NEEDED):
        return

    def _get_simple_currency_table(self, companies):
        if not getattr(self.env.cr, "styd_read_only", False) or self._check_currency_table_monocurrency(companies):
            return original(self, companies)
        return rates_in_the_query(self, companies)

    _get_simple_currency_table.styd = True
    Currency._get_simple_currency_table = _get_simple_currency_table
