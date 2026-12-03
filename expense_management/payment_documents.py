from io import BytesIO
from xml.sax.saxutils import escape

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.lib.units import mm
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle


def _paragraph(value, style):
    return Paragraph(escape(str(value or '')).replace('\n', '<br/>'), style)


def payment_receipt_pdf(payment):
    """Render a receipt from the recorded payment details; this is not bank-issued evidence."""
    from invoice_app.models import BusinessProfile

    expense = payment.expense
    profile = BusinessProfile.objects.filter(pk=1).first()
    vendor = expense.vendor
    if vendor:
        payee = vendor.name
    elif expense.employee_id:
        payee = expense.employee.full_name
    else:
        payee = 'Not recorded'

    styles = getSampleStyleSheet()
    small = ParagraphStyle('PaymentReceiptSmall', parent=styles['BodyText'], fontSize=8, leading=10)
    output = BytesIO()
    document = SimpleDocTemplate(
        output, pagesize=A4, rightMargin=14 * mm, leftMargin=14 * mm,
        topMargin=14 * mm, bottomMargin=14 * mm,
    )
    details = [
        ('Receipt reference', f'{expense.expense_id}-PAY-{payment.pk}'),
        ('Expense ID', expense.expense_id),
        ('Payee', payee),
        ('Category', expense.category.name),
        ('Description', expense.description),
        ('Invoice / bill number', expense.invoice_number or 'Not provided'),
        ('Paid date', payment.payment_date.strftime('%d-%m-%Y')),
        ('Payment method', payment.get_method_display()),
        ('Transaction reference', payment.reference or 'Not provided'),
        ('Bank account used', payment.bank_account or 'Not provided'),
        ('Paid from (ledger)', str(payment.bank) if payment.bank_id else 'Not provided'),
        ('Amount paid', f'{expense.currency} {payment.amount:,.2f}'),
        ('TDS deducted', f'{expense.currency} {payment.tds_amount:,.2f}'),
        ('Total settlement', f'{expense.currency} {payment.amount + payment.tds_amount:,.2f}'),
        ('Remarks', payment.remarks or '—'),
    ]
    table = Table(
        [[_paragraph(label, styles['BodyText']), _paragraph(value, styles['BodyText'])]
         for label, value in details],
        colWidths=[44 * mm, 138 * mm],
    )
    table.setStyle(TableStyle([
        ('BACKGROUND', (0, 0), (0, -1), colors.HexColor('#f1f5f8')),
        ('FONTNAME', (0, 0), (0, -1), 'Helvetica-Bold'),
        ('GRID', (0, 0), (-1, -1), 0.35, colors.HexColor('#dce5ed')),
        ('VALIGN', (0, 0), (-1, -1), 'TOP'),
        ('FONTSIZE', (0, 0), (-1, -1), 9),
        ('LEFTPADDING', (0, 0), (-1, -1), 7),
        ('RIGHTPADDING', (0, 0), (-1, -1), 7),
        ('TOPPADDING', (0, 0), (-1, -1), 6),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 6),
    ]))
    company_name = profile.name if profile and profile.name else 'Company'
    elements = [
        _paragraph(company_name, styles['Heading2']),
        _paragraph(profile.address if profile else '', small),
        Spacer(1, 5 * mm),
        _paragraph('PAYMENT RECEIPT / CONFIRMATION', styles['Title']),
        Spacer(1, 4 * mm),
        table,
        Spacer(1, 6 * mm),
        _paragraph(
            'Generated from the expense payment recorded in this application. This document is not a '
            'bank-issued proof of transfer.',
            small,
        ),
    ]
    document.build(elements)
    return output.getvalue()
