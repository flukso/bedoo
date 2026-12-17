from markupsafe import Markup, escape

from odoo import api, models

from ..tools import bedoo_config

# Ribbon per server role. The colours must pass the component's validStrColour()
# check (any CSS colour). Text colours are chosen for contrast on the background.
RIBBONS = {
    'dev': {'label': 'DEV', 'color': '#ffffff', 'background_color': 'rgba(25, 135, 84, 0.85)'},
    'test': {'label': 'TEST', 'color': '#212529', 'background_color': 'rgba(253, 126, 20, 0.85)'},
}
NO_RIBBON = {'name': False, 'color': False, 'background_color': False}


class WebEnvironmentRibbonBackend(models.AbstractModel):
    _inherit = 'web.environment.ribbon.backend'

    @api.model
    def get_environment_ribbon(self):
        """The ribbon follows the server's ``[bedoo] role``, read at every page load.

        The module's ``ribbon.*`` parameters are ignored: they live in the database and
        would travel with a copy of it, while the role belongs to the server. So a
        production database restored on a dev or test server shows its ribbon at once.
        A falsy name hides the ribbon (prod). The web client puts the name into the
        page with ``innerHTML``, so the database name is escaped.
        """
        ribbon = RIBBONS.get(bedoo_config.role())
        if not ribbon:
            return dict(NO_RIBBON)
        name = Markup('{label}<br/>({db_name})').format(label=ribbon['label'], db_name=escape(self.env.cr.dbname))
        return {
            'name': str(name),
            'color': ribbon['color'],
            'background_color': ribbon['background_color'],
        }
