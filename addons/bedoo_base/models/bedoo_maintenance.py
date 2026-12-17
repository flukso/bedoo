import logging
import re

from odoo import api, models
from odoo.exceptions import AccessError, UserError, ValidationError

from odoo.addons.base.models.res_partner_bank import sanitize_account_number

from ..tools import bedoo_config
from .account_edi_proxy_user import BINDING_PARAM
from .ir_config_parameter import PEPPOL_MODE_PARAM

# xml id of account_peppol's demo record for PEPPOL_MODE_PARAM (see _claim_peppol_demo_xmlid).
PEPPOL_DEMO_XMLID = 'account_peppol.default_account_peppol_edi_mode'

_logger = logging.getLogger(__name__)

BANK_CREDENTIAL_FIELD_RE = re.compile(r'(password|passphrase|secret|token|key|username|login|api_base)')
COMPANY_FIELDS = ('name', 'street', 'zip', 'city', 'email', 'phone', 'website')


class BedooMaintenance(models.AbstractModel):
    """Maintenance entry points used by ``bin/bedoo`` through ``odoo shell``."""

    _name = 'bedoo.maintenance'
    _description = 'bedoo maintenance'

    @api.model
    def _bedoo_check_access(self):
        if not (self.env.is_superuser() or self.env.user.has_group('base.group_system')):
            raise AccessError(self.env._("bedoo maintenance requires administrator rights."))

    # -------------------------------------------------------------------------
    # Peppol
    # -------------------------------------------------------------------------

    @api.model
    def _disable_odoobot(self):
        """Uninstall OdooBot (``mail_bot``) and keep it out.

        ``mail_bot`` auto-installs together with ``mail``. Odoo only auto-installs a
        module when one of its dependencies is being installed in the same run, so
        once ``mail`` is installed, a removed ``mail_bot`` stays removed. Marking it
        'to remove' here (install and every update of bedoo_base, see
        data/bedoo_odoobot.xml) lets the module loader uninstall it at the end of the
        same run (odoo/modules/loading.py, "Uninstall modules to remove").
        """
        self._bedoo_check_access()
        module = self.env['ir.module.module'].sudo().search([('name', '=', 'mail_bot')])
        if module.state in ('installed', 'to upgrade'):
            module.button_uninstall()
            _logger.info("bedoo: OdooBot (mail_bot) marked for removal")
            return 'to remove'
        if module.state == 'to install':
            # Installed in the same batch and not loaded yet; leave it to the next update.
            _logger.warning(
                "bedoo: OdooBot (mail_bot) is being installed in this run; "
                "it is removed by the next update of bedoo_base"
            )
        return module.state

    @api.model
    def _keep_invoice_bank_account(self):
        """Keep the company bank account on customer invoices without a payment mode.

        See res_company.keep_partner_bank_without_payment_mode. Called on install only
        (data/bedoo_invoice_bank.xml, noupdate), so an administrator may switch it off.
        """
        self._bedoo_check_access()
        companies = self.env['res.company'].sudo().search([('keep_partner_bank_without_payment_mode', '=', False)])
        companies.keep_partner_bank_without_payment_mode = True
        return companies.ids

    @api.model
    def _enforce_peppol_mode(self):
        """Force ``account_peppol.edi.mode`` to the server's non-prod mode, unless this is the
        production server. Runs on install and on every update (data/bedoo_peppol_guard.xml).
        """
        self._bedoo_check_access()
        if bedoo_config.prod_allowed():
            return False
        mode = bedoo_config.nonprod_peppol_mode()
        old = self.env['ir.config_parameter'].sudo().set_str(PEPPOL_MODE_PARAM, mode)
        if old != mode:
            _logger.info("bedoo: %s set to %r (was %r)", PEPPOL_MODE_PARAM, mode, old)
        self._claim_peppol_demo_xmlid()
        return mode

    def _claim_peppol_demo_xmlid(self):
        """Give our parameter the xml id of account_peppol's demo record.

        account_peppol's demo data creates ``account_peppol.edi.mode`` (noupdate) under
        PEPPOL_DEMO_XMLID. Since bedoo_base has already created that key, the insert hits
        the unique constraint and Odoo drops the module's demo data on every update.
        With the xml id in place the loader finds the record instead. noupdate xml ids
        are never removed by module updates, so this is harmless without demo data.
        """
        param = self.env['ir.config_parameter'].sudo().search([('key', '=', PEPPOL_MODE_PARAM)], limit=1)
        module, name = PEPPOL_DEMO_XMLID.split('.')
        IMD = self.env['ir.model.data'].sudo()
        if param and not IMD.search_count([('module', '=', module), ('name', '=', name)]):
            IMD.create(
                {
                    'module': module,
                    'name': name,
                    'model': 'ir.config_parameter',
                    'res_id': param.id,
                    'noupdate': True,
                }
            )

    @api.model
    def purge_peppol_identity(self):
        self._bedoo_check_access()
        Users = self.env['account_edi_proxy_client.user'].sudo().with_context(active_test=False)
        users = Users.search([('proxy_type', 'in', Users._get_peppol_proxy_types())])
        keys = users.private_key_id
        summary = {
            'proxy_users_removed': len(users),
            'keys_removed': len(keys),
        }
        users.unlink()
        keys.with_context(active_test=False).exists().unlink()
        companies = self.env['res.company'].sudo().with_context(active_test=False).search([])
        for company in companies:
            company._reset_peppol_configuration()
        summary['companies_reset'] = len(companies)
        binding = self.env['ir.config_parameter'].sudo().search([('key', '=', BINDING_PARAM)])
        summary['binding_removed'] = bool(binding)
        binding.unlink()
        _logger.warning("bedoo: Peppol identity purged: %s", summary)
        return summary

    @api.model
    def peppol_status(self):
        self._bedoo_check_access()
        ICP = self.env['ir.config_parameter'].sudo()
        Users = self.env['account_edi_proxy_client.user'].sudo().with_context(active_test=False)
        users = Users.search([('proxy_type', 'in', Users._get_peppol_proxy_types())])
        error = Users._bedoo_peppol_guard_error(bind_missing=False)
        return {
            'role': bedoo_config.role(),
            'peppol_mode': bedoo_config.peppol_mode(),
            'prod_allowed': bedoo_config.prod_allowed(),
            'instance_id': bedoo_config.instance_id(),
            'database_uuid': ICP.get_str('database.uuid'),
            'edi_mode_param': ICP.get_str(PEPPOL_MODE_PARAM),
            'companies': [
                {
                    'id': company.id,
                    'name': company.name,
                    'edi_mode': company._get_peppol_edi_mode(),
                    'proxy_state': company.account_peppol_proxy_state,
                }
                for company in self.env['res.company'].sudo().search([])
            ],
            'proxy_users': [
                {
                    'id': user.id,
                    'company_id': user.company_id.id,
                    'edi_mode': user.edi_mode,
                    'identification': user.edi_identification,
                    'active': user.active,
                }
                for user in users
            ],
            'binding': Users._bedoo_get_peppol_binding() or None,
            'match': not error,
            'error': error or None,
        }

    # -------------------------------------------------------------------------
    # Bank credentials
    # -------------------------------------------------------------------------

    @api.model
    def purge_bank_credentials(self):
        self._bedoo_check_access()
        model_name = 'online.bank.statement.provider'
        if model_name not in self.env:
            return {'model': model_name, 'present': False}
        Provider = self.env[model_name].sudo().with_context(active_test=False)
        cred_fields = [
            name
            for name, field in Provider._fields.items()
            if field.type in ('char', 'text')
            and field.store
            and not field.related
            and BANK_CREDENTIAL_FIELD_RE.search(name)
        ]
        providers = Provider.search([])
        vals = dict.fromkeys(cred_fields, False)
        if 'active' in Provider._fields:
            vals['active'] = False
        if providers and vals:
            providers.write(vals)
        summary = {'model': model_name, 'present': True, 'providers': len(providers), 'fields_cleared': cred_fields}
        _logger.warning("bedoo: bank credentials purged: %s", summary)
        return summary

    # -------------------------------------------------------------------------
    # Restore
    # -------------------------------------------------------------------------

    @api.model
    def after_nonprod_restore(self):
        self._bedoo_check_access()
        if bedoo_config.prod_allowed():
            raise UserError(
                self.env._(
                    "bedoo: after_nonprod_restore is refused on the production server; "
                    "a production restore keeps its Peppol identity."
                )
            )
        summary = {
            'database_uuid': self.env['ir.config_parameter'].sudo().get_str('database.uuid'),
            'peppol': self.purge_peppol_identity(),
            'bank': self.purge_bank_credentials(),
            'edi_mode': self._enforce_peppol_mode(),
        }
        _logger.warning("bedoo: non-prod restore cleanup done: %s", summary)
        return summary

    # -------------------------------------------------------------------------
    # Company master data
    # -------------------------------------------------------------------------

    @api.model
    def apply_company(self, vals):
        """Apply a company YAML (already parsed to a dict) to the current company. Idempotent."""
        self._bedoo_check_access()
        vals = vals or {}
        # real company data is always validated
        company = self.env.company.with_context(no_vat_validation=False)
        summary = {'company_id': company.id}
        summary['company'] = self._bedoo_apply_company_data(
            company, vals.get('company') or {}, vals.get('layout') or {}
        )
        summary['chart_template'] = self._bedoo_apply_chart_template(company, vals.get('chart_template'))
        summary['banks'] = [self._bedoo_apply_bank(company, bank) for bank in vals.get('banks') or []]
        _logger.info("bedoo: company %s applied: %s", company.id, summary)
        return summary

    @api.model
    def _bedoo_apply_company_data(self, company, data, layout):
        result = {}
        if code := data.get('country_code'):
            country = self.env['res.country'].search([('code', '=', code.upper())], limit=1)
            if not country:
                raise UserError(self.env._("Unknown country code %s", code))
            if company.country_id != country:
                company.country_id = country
                result['country_id'] = country.code
        write_vals = {f: data[f] for f in COMPANY_FIELDS if f in data and data[f] != company[f]}
        if (vat := data.get('vat')) and vat != company.vat:
            write_vals['vat'] = vat
        if currency_code := data.get('currency'):
            currency = (
                self.env['res.currency']
                .with_context(active_test=False)
                .search([('name', '=', currency_code.upper())], limit=1)
            )
            if not currency:
                raise UserError(self.env._("Unknown currency %s", currency_code))
            if not currency.active:
                currency.active = True
            if company.currency_id != currency:
                write_vals['currency_id'] = currency.id
        # layout.logo_path is resolved by bin/bedoo on the host; only the encoded bytes count here
        logo = layout.get('logo_base64')
        if logo:
            logo = logo.decode() if isinstance(logo, bytes) else logo
            current = company.logo.decode() if isinstance(company.logo, bytes) else company.logo
            if logo != current:
                write_vals['logo'] = logo
        if write_vals:
            vat_vals = {'vat': write_vals.pop('vat')} if 'vat' in write_vals else {}
            if write_vals:
                company.write(write_vals)
            if vat_vals:
                try:
                    with self.env.cr.savepoint():
                        company.write(vat_vals)
                except ValidationError as e:
                    raise UserError(
                        self.env._(
                            "bedoo: invalid VAT %(vat)s for company.vat; fix config/company/<name>.yaml.\n%(error)s",
                            vat=vat_vals['vat'],
                            error=e,
                        )
                    ) from e
            write_vals.update(vat_vals)
            result.update({k: ('<logo>' if k == 'logo' else v) for k, v in write_vals.items()})
        if registry := data.get('company_registry'):
            result.update(self._bedoo_apply_company_registry(company, registry))
        return result

    @api.model
    def _bedoo_apply_company_registry(self, company, registry):
        # Odoo 20 has no company_registry field: national ids live in partner.additional_identifiers.
        if company.country_id.code != 'BE':
            _logger.warning("bedoo: company_registry is only mapped for BE companies; skipped")
            return {}
        partner = company.partner_id
        identifiers = dict(partner.additional_identifiers or {})
        value = re.sub(r'\D', '', registry)
        if identifiers.get('BE_EN') == value:
            return {}
        identifiers['BE_EN'] = value
        try:
            with self.env.cr.savepoint():
                partner.additional_identifiers = identifiers
                partner.flush_recordset(['additional_identifiers'])
        except ValidationError as e:
            raise UserError(
                self.env._(
                    "bedoo: invalid company_registry %(value)s; fix config/company/<name>.yaml.\n%(error)s",
                    value=registry,
                    error=e,
                )
            ) from e
        return {'BE_EN': value}

    @api.model
    def _bedoo_apply_chart_template(self, company, code):
        if not code:
            return {'action': 'none'}
        ChartTemplate = self.env['account.chart.template']
        if code not in ChartTemplate._get_chart_template_mapping(get_all=True):
            raise UserError(self.env._("Unknown chart template %s", code))
        if company.chart_template:
            action = 'kept' if company.chart_template == code else 'kept_different'
            return {'action': action, 'chart_template': company.chart_template}
        ChartTemplate.try_loading(code, company, install_demo=False)
        return {'action': 'loaded', 'chart_template': code}

    @api.model
    def _bedoo_apply_bank(self, company, bank):
        iban = bank.get('iban')
        if not iban:
            raise UserError(self.env._("A bank entry needs an iban."))
        sanitized = sanitize_account_number(iban)
        bic = (bank.get('bic') or '').upper() or False
        name = bank.get('journal_name')
        result = {'iban': sanitized}
        BankAccount = self.env['res.partner.bank'].sudo().with_context(active_test=False)
        account = BankAccount.search(
            [
                ('sanitized_account_number', '=', sanitized),
                ('partner_id', '=', company.partner_id.id),
            ],
            limit=1,
        )
        if not account:
            account = BankAccount.create(
                {
                    'account_number': iban,
                    'partner_id': company.partner_id.id,
                    'bank_bic': bic,
                }
            )
            result['account'] = 'created'
        else:
            update = {}
            if bic and account.bank_bic != bic:
                update['bank_bic'] = bic
            if not account.active:
                update['active'] = True
            if update:
                account.write(update)
            result['account'] = 'updated' if update else 'unchanged'

        Journal = self.env['account.journal'].with_company(company).with_context(active_test=False)
        journal = Journal.search(
            [('company_id', '=', company.id), ('type', '=', 'bank'), ('bank_account_id', '=', account.id)], limit=1
        )
        if not journal and name:
            # e.g. the generic bank journal created by the chart template
            journal = Journal.search(
                [
                    ('company_id', '=', company.id),
                    ('type', '=', 'bank'),
                    ('bank_account_id', '=', False),
                    ('name', '=', name),
                ],
                limit=1,
            )
        if journal:
            update = {}
            if journal.bank_account_id != account:
                update['bank_account_id'] = account.id
            if name and journal.name != name:
                update['name'] = name
            if not journal.active:
                update['active'] = True
            if update:
                journal.write(update)
            result['journal'] = 'updated' if update else 'unchanged'
        else:
            journal = Journal.create(
                {
                    'name': name or sanitized,
                    'type': 'bank',
                    'company_id': company.id,
                    'bank_account_id': account.id,
                }
            )
            result['journal'] = 'created'
        result['journal_id'] = journal.id
        return result
