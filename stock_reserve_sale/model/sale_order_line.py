# Copyright 2013 Camptocamp SA - Guewen Baconnier
# Copyright 2023 - Hugo Córdoba - FactorLibre - (hugo.cordoba@factorlibre.com)
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).
from odoo import api, fields, models
from odoo.exceptions import UserError
from odoo.tools.translate import _
from odoo.tools import float_compare

class SaleOrderLine(models.Model):
    _inherit = "sale.order.line"

    reservation_ids = fields.One2many(
        "stock.reservation", "sale_line_id", string="Stock Reservation", copy=False
    )
    is_stock_reservable = fields.Boolean(
        compute="_compute_is_stock_reservable", readonly=True, string="Can be reserved"
    )
    is_readonly = fields.Boolean(compute="_compute_is_readonly", store=False)

    def _get_line_rule(self):
        """Get applicable rule for this product
        Reproduce get suitable rule from procurement
        to predict source location
        """
        product = self.product_id
        StockRoute = self.env["stock.route"]
        StockRule = self.env["stock.rule"]
        product_routes = StockRoute.search([
            "|",
            ("company_id", "=", False),
            ("company_id", "=", self.company_id.id),
            ("product_ids", "in", product.product_tmpl_id.id),
        ])
        categ_routes = product.categ_id.total_route_ids.filtered(
            lambda r: not r.company_id or r.company_id == self.company_id
        )
        all_routes = product_routes | categ_routes  # Use `|` for recordset union
        rules = StockRule.search(
            [
                ("route_id", "in", all_routes.ids),
                "|",
                ("company_id", "=", False),
                ("company_id", "=", self.company_id.id),
            ],
            order="route_sequence, sequence",
            limit=1,
        )
        if not rules:
            warehouse = self.order_id.warehouse_id
            wh_route_ids = warehouse.route_ids.filtered(lambda r: not r.company_id or r.company_id == self.company_id).ids
            domain = [
                "|",
                ("warehouse_id", "=", warehouse.id),
                ("warehouse_id", "=", False),
                ("route_id", "in", wh_route_ids),'|',("company_id", "=", False),("company_id", "=", self.company_id.id)
            ]
            rules = StockRule.search(domain, order="route_sequence, sequence", limit=1)
        return rules

    def _get_procure_method(self):
        """Get procure_method depending on product routes"""
        rule = self._get_line_rule()
        if rule:
            return rule.procure_method
        return False

    @api.depends("state", "product_id.route_ids", "product_id.type")
    def _compute_is_stock_reservable(self):
        for line in self:
            reservable = False
            if (
                not (
                    line.state not in ("draft", "sent")
                    or line._get_procure_method() == "make_to_order"
                    or not line.product_id
                    or line.product_id.type == "service"
                )
                and not line.reservation_ids
            ):
                reservable = True
            line.is_stock_reservable = reservable

    @api.depends("order_id.state", "reservation_ids")
    def _compute_is_readonly(self):
        for line in self:
            line.is_readonly = (
                len(line.reservation_ids) > 0 or line.order_id.state != "draft"
            )

    def release_stock_reservation(self):
        reservations = self.reservation_ids
        reservations.release_reserve()
        return True

    def write(self, vals):
        block_on_reserve = ("product_id", "product_uom_id", "type")
        update_on_reserve = ("price_unit", "product_uom_qty")
        keys = set(vals.keys())
        test_block = keys.intersection(block_on_reserve)
        test_update = keys.intersection(update_on_reserve)
        if test_block:
            for line in self:
                if not line.reservation_ids:
                    continue
                raise UserError(
                    _(
                        "You cannot change the product or unit of measure "
                        "of lines with a stock reservation. "
                        "Release the reservation "
                        "before changing the product."
                    ),
                )
        res = super().write(vals)
        if test_update:
            for line in self:
                if not line.reservation_ids:
                    continue
                if len(line.reservation_ids) > 1:
                    raise UserError(
                        _(
                            "Several stock reservations are linked with the "
                            "line. Impossible to adjust their quantity. "
                            "Please release the reservation "
                            "before changing the quantity."
                        ),
                    )
                line.reservation_ids.write({
                    "price_unit": line.price_unit,
                    "product_uom_qty": line.product_uom_qty,
                })
        return res

    def unlink(self):
        for line in self:
            if line.reservation_ids:
                raise UserError(_(
                    f"Sale order line '['{line.order_id.name}'] '{line.name}' has a "
                    "related reservation.\n"
                    "Please unreserve this line before delete the line"
                ))
        return super().unlink()

    def _update_line_quantity(self, values):
        precision = self.env['decimal.precision'].precision_get('Product Unit of Measure')
        line_products = self.filtered(lambda l: l.product_id.type == 'consu')
        if line_products.mapped('qty_delivered') and float_compare(values['product_uom_qty'], max(line_products.mapped('qty_delivered')), precision_digits=precision) == -1:
            raise UserError(_('The ordered quantity of a sale order line cannot be decreased below the amount already delivered. Instead, create a return in your inventory.'))
        super()._update_line_quantity(values)
