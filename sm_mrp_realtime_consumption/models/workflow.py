from odoo import fields, models


class StockMove(models.Model):
    _inherit = "stock.move"

    sm_workorder_consumed = fields.Boolean(string="Consumed at Work Order", readonly=True, copy=False, index=True)


class MrpWorkorder(models.Model):
    _inherit = "mrp.workorder"

    def button_finish(self):
        self.check_access("write")
        productions = self.production_id
        if productions:
            self.env.cr.execute("SELECT id FROM mrp_production WHERE id IN %s ORDER BY id FOR UPDATE", [tuple(sorted(productions.ids))])
        if self:
            self.env.cr.execute("SELECT id FROM mrp_workorder WHERE id IN %s ORDER BY id FOR UPDATE", [tuple(sorted(self.ids))])
            self.invalidate_recordset()
            self.check_access("write")
        pending = self.filtered(lambda workorder: workorder.state not in ("done", "cancel"))
        with self.env.cr.savepoint():
            result = super().button_finish()
            for workorder in pending.filtered(lambda item: item.state == "done"):
                moves = workorder.move_raw_ids.filtered(lambda move: move.operation_id == workorder.operation_id and move.state not in ("done", "cancel") and move.quantity > 0)
                moves.write({"sm_workorder_consumed": True})
                moves._action_done()
        return result


class MrpProduction(models.Model):
    _inherit = "mrp.production"

    def _cal_price(self, consumed_moves):
        early_moves = self.move_raw_ids.filtered(lambda move: move.sm_workorder_consumed and move.state == "done")
        return super()._cal_price(consumed_moves | early_moves)

    def _post_inventory(self, cancel_backorder=False):
        result = super()._post_inventory(cancel_backorder=cancel_backorder)
        for production in self:
            early_lines = production.move_raw_ids.filtered(lambda move: move.sm_workorder_consumed and move.state == "done").move_line_ids
            if early_lines:
                for line in production.move_finished_ids.filtered(lambda move: move.state == "done").move_line_ids:
                    line.consume_line_ids = [fields.Command.link(item.id) for item in early_lines]
        return result


    def _get_consumption_issues(self):
        issues = super()._get_consumption_issues()
        result = []
        checked = set()
        for order, product, unit, move, quantity, expected in issues:
            related = order.move_raw_ids.filtered(lambda item: move and item.bom_line_id == move.bom_line_id and item.product_id == product)
            if not move or not move.bom_line_id or not related.filtered(lambda item: item.sm_workorder_consumed and item.state == "done"):
                result.append((order, product, unit, move, quantity, expected))
                continue
            key = (order.id, product.id, move.bom_line_id.id)
            if key in checked:
                continue
            checked.add(key)
            total = sum(line.uom_id._compute_quantity(line.quantity, unit, round=False) for line in related.move_line_ids if line.picked or not line.move_id._should_bypass_set_qty_producing())
            if unit.compare(total, expected):
                result.append((order, product, unit, move, total, expected))
        return result
