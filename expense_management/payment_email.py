import smtplib

from django.core.mail import EmailMessage, get_connection

from employee_management import email_config as EC

from .payment_documents import payment_receipt_pdf


def confirmation_defaults(payment):
    expense = payment.expense
    vendor = expense.vendor
    if vendor:
        payee = vendor.name
        email = vendor.email
    elif expense.employee_id:
        payee = expense.employee.full_name
        email = getattr(expense.employee, 'email', '')
    else:
        payee = 'there'
        email = ''

    from invoice_app.models import BusinessProfile
    profile = BusinessProfile.objects.filter(pk=1).first()
    company = (profile.name or '').strip() if profile else ''
    company = company or 'Company'
    paid = f'{expense.currency} {payment.amount:,.2f}'
    tds = f'{expense.currency} {payment.tds_amount:,.2f}'
    body = (
        f'Dear {payee},\n\n'
        f'This is to confirm a payment of {paid} made on {payment.payment_date:%d-%m-%Y} '
        f'against expense {expense.expense_id} ({expense.description}).\n'
        f'Payment method: {payment.get_method_display()}\n'
        f'Transaction reference: {payment.reference or "Not provided"}\n'
        f'TDS deducted: {tds}\n\n'
        f'Regards,\n{company}\n'
    )
    return {
        'to_email': email,
        'subject': f'Payment confirmation: {expense.expense_id}',
        'body': body,
        'attach_documents': True,
    }


def send_payment_confirmation(payment, *, recipient, subject, body, attach_documents, config=None):
    config = config or EC.load_config()
    mapped = EC.require_ready(config)
    connection = get_connection(
        host=mapped['HOST'],
        port=mapped['PORT'],
        username=mapped['HOST_USER'],
        password=mapped['HOST_PASSWORD'],
        use_tls=mapped['USE_TLS'],
        use_ssl=mapped['USE_SSL'],
        fail_silently=False,
    )
    message = EmailMessage(
        subject=subject,
        body=body,
        from_email=mapped['FROM'],
        to=[recipient],
        connection=connection,
    )
    if attach_documents:
        expense = payment.expense
        filename = f'{expense.expense_id}-payment-{payment.pk}-receipt.pdf'
        message.attach(filename, payment_receipt_pdf(payment), 'application/pdf')
        if expense.vendor_id and expense.vendor.vendor_type == 'freelancer':
            from .freelancer_documents import freelancer_service_statement
            message.attach(
                f'{expense.expense_id}-service-statement.pdf',
                freelancer_service_statement(expense),
                'application/pdf',
            )
    if message.send(fail_silently=False) != 1:
        raise smtplib.SMTPException('Outgoing email backend did not confirm delivery.')
