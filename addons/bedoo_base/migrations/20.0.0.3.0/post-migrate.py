def migrate(cr, version):
    """Keep the company bank account on customer invoices without a payment mode.

    See res_company.keep_partner_bank_without_payment_mode. Draft invoices pick the
    account up again when recomputed; posted ones keep what they were posted with.
    """
    cr.execute("UPDATE res_company SET keep_partner_bank_without_payment_mode = TRUE")
