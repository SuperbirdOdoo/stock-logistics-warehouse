# Copyright 2013 Camptocamp SA - Guewen Baconnier
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).
from odoo import api, fields, models
from odoo.exceptions import UserError
from odoo.tools.translate import _
from odoo.tools import float_compare


class SaleOrder(models.Model):
    _inherit = "sale.order"

    @api.depends("state", "order_line.reservation_ids", "order_line.is_stock_reservable")
    def _compute_stock_reservation(self):
        for sale in self:
            has_stock_reservation = False
            is_stock_reservable = False
            for line in sale.order_line:
                if line.reservation_ids:
                    has_stock_reservation = True
                if line.is_stock_reservable:
                    is_stock_reservable = True
            if sale.state not in ("draft", "sent"):
                is_stock_reservable = False
            sale.is_stock_reservable = is_stock_reservable
            sale.has_stock_reservation = has_stock_reservation

    has_stock_reservation = fields.Boolean(
        compute="_compute_stock_reservation",
        readonly=True,
        store=True,
        string="Has Stock Reservations",
    )
    is_stock_reservable = fields.Boolean(
        compute="_compute_stock_reservation",
        readonly=True,
        store=True,
        string="Can Have Stock Reservations",
    )
    reserves_count = fields.Integer(compute="_compute_reserves_count")
    all_lines_reserved = fields.Boolean(compute="_compute_reserves_count", store=False)

    def release_all_stock_reservation(self):
        lines = self.mapped("order_line")
        lines.release_stock_reservation()
        return True

    def _compute_reserves_count(self):
        reserves = self.env["stock.reservation"].search([("sale_id", "in", self.ids)],)
        for order in self:
            lines = order.order_line.filtered(lambda ln: ln.product_id.type != "service")
            reserves_count = len(reserves.filtered(lambda rsv, so=order: rsv.sale_id == so))
            order.reserves_count = reserves_count
            order.all_lines_reserved = bool(reserves_count == len(lines))

    def action_view_reserves_products(self):
        action = self.env["ir.actions.act_window"]._for_xml_id("stock_reserve.action_stock_reservation_tree")
        action["domain"] = [("sale_id", "in", self.ids)]
        action["context"] = {"search_default_groupby_product": False}
        return action

    def action_view_reserves_stock_picking(self):
        action = self.env["ir.actions.actions"]._for_xml_id("stock.action_picking_tree_all")
        stock_picking = self.env["stock.picking"].search([("origin", "=", self.name), ("state", "!=", "cancel")], limit=1)
        if stock_picking:
            view_id = self.env.ref("stock.view_picking_form").id
            action.update(views=[(view_id, "form")], res_id=stock_picking.id)
            return action

    def action_confirm(self):
        self.release_all_stock_reservation()
        return super().action_confirm()

    def action_cancel(self):
        self.release_all_stock_reservation()
        return super().action_cancel()

    def write(self, vals):
        res = super().write(vals)
        if 'product_uom_qty' in vals:
            precision = self.env['decimal.precision'].precision_get('Product Unit of Measure')
            line_ids = self.filtered(lambda r: r.state != 'sale' and float_compare(r.product_uom_qty, vals['product_uom_qty'], precision_digits=precision) != 0)
            line_ids._update_line_quantity(vals)
        return res

    def unlink(self):
        for order in self:
            if order.has_stock_reservation:
                raise UserError(_(
                    f"Sale Order {order.name} has some reserved lines.\n"
                    "Please unreserve this lines before delete the order."
                ))
        return super().unlink()