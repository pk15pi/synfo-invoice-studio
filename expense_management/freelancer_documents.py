from io import BytesIO
from xml.sax.saxutils import escape

from django.core.exceptions import ValidationError
from reportlab.lib import colors
from reportlab.lib.enums import TA_RIGHT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.lib.units import mm
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle


def _money(amount, currency):
    return f'{currency} {amount:,.2f}'


def _paragraph(value, style):
    return Paragraph(escape(str(value or '')).replace('\n', '<br/>'), style)


def freelancer_service_statement(expense):
    """Render a company-prepared freelancer service statement, never a tax invoice."""
    from invoice_app.models import BusinessProfile
    from . import services
    profile = BusinessProfile.objects.filter(pk=1).first()
    vendor = expense.vendor
    lines = list(expense.freelancer_lines.all())
    output = BytesIO()
    doc = SimpleDocTemplate(output, pagesize=A4, rightMargin=12 * mm, leftMargin=12 * mm,
                            topMargin=12 * mm, bottomMargin=14 * mm)
    styles = getSampleStyleSheet()
    title = ParagraphStyle('StatementTitle', parent=styles['Title'], fontSize=17, leading=20, alignment=0)
    small = ParagraphStyle('StatementSmall', parent=styles['BodyText'], fontSize=8, leading=10)
    right = ParagraphStyle('StatementRight', parent=styles['BodyText'], alignment=TA_RIGHT)
    elements = [
        _paragraph(profile.name if profile else 'Company', styles['Heading2']),
        _paragraph(profile.address if profile else '', small),
        Spacer(1, 5 * mm),
        _paragraph('FREELANCER SERVICE BILL / STATEMENT', title),
        _paragraph('Company-prepared supporting statement - not a tax invoice', styles['BodyText']),
        Spacer(1, 4 * mm),
    ]
    info = [
        ['Statement reference', expense.expense_id, 'Bill date', expense.expense_date.strftime('%d-%m-%Y')],
        ['Freelancer', vendor.name, 'Due date', expense.due_date.strftime('%d-%m-%Y') if expense.due_date else '-'],
        ['PAN', vendor.pan or '-', 'Pay basis', expense.get_service_basis_display() or '-'],
    ]
    if expense.invoice_number:
        info.append(['Freelancer invoice number', expense.invoice_number, 'Invoice date',
                     expense.invoice_date.strftime('%d-%m-%Y') if expense.invoice_date else '-'])
    info_table = Table(info, colWidths=[38 * mm, 55 * mm, 30 * mm, 55 * mm])
    info_table.setStyle(TableStyle([
        ('VALIGN', (0, 0), (-1, -1), 'TOP'), ('FONTNAME', (0, 0), (0, -1), 'Helvetica-Bold'),
        ('FONTNAME', (2, 0), (2, -1), 'Helvetica-Bold'), ('FONTSIZE', (0, 0), (-1, -1), 8),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 5),
    ]))
    elements.append(info_table)
    elements.append(Spacer(1, 4 * mm))

    header = ParagraphStyle('StatementTableHeader', parent=styles['BodyText'], textColor=colors.white, fontSize=8)
    table_data = [[_paragraph('Service / work', header), _paragraph('Work date / period', header),
                   _paragraph('Qty', header), _paragraph('Rate', header), _paragraph('Amount', header)]]
    if expense.service_fixed_fee:
        table_data.append([_paragraph('Monthly fixed fee', styles['BodyText']), '', '1', '',
                           _paragraph(_money(expense.service_fixed_fee, expense.currency), right)])
    for line in lines:
        table_data.append([
            _paragraph(line.description, styles['BodyText']),
            _paragraph(line.work_period or '-', small),
            f'{line.quantity:,.3f}'.rstrip('0').rstrip('.'),
            _paragraph(_money(line.unit_rate, expense.currency), right),
            _paragraph(_money(line.line_total, expense.currency), right),
        ])
    known = expense.service_fixed_fee + sum(line.line_total for line in lines)
    unitemized = expense.amount_before_tax - known
    if not table_data[1:] or unitemized:
        table_data.append([_paragraph('Freelancer service amount', styles['BodyText']), '', '', '',
                           _paragraph(_money(unitemized if unitemized else expense.amount_before_tax,
                                             expense.currency), right)])
    detail_table = Table(table_data, colWidths=[67 * mm, 34 * mm, 14 * mm, 32 * mm, 35 * mm], repeatRows=1)
    detail_table.setStyle(TableStyle([
        ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#17324d')),
        ('TEXTCOLOR', (0, 0), (-1, 0), colors.white),
        ('GRID', (0, 0), (-1, -1), 0.35, colors.HexColor('#ccd5de')),
        ('VALIGN', (0, 0), (-1, -1), 'TOP'),
        ('ALIGN', (2, 1), (2, -1), 'RIGHT'),
        ('ROWBACKGROUNDS', (0, 1), (-1, -1), [colors.white, colors.HexColor('#f5f8fa')]),
        ('FONTSIZE', (0, 0), (-1, -1), 8),
        ('LEFTPADDING', (0, 0), (-1, -1), 5), ('RIGHTPADDING', (0, 0), (-1, -1), 5),
        ('TOPPADDING', (0, 0), (-1, -1), 6), ('BOTTOMPADDING', (0, 0), (-1, -1), 6),
    ]))
    elements.extend([detail_table, Spacer(1, 5 * mm)])

    tds_amount = expense.tds_amount
    tds_is_estimate = False
    if tds_amount is None:
        try:
            tds_amount, _, _ = services.calculate_bill_tds(expense, expense.due_date or expense.expense_date)
            tds_is_estimate = True
        except ValidationError:
            tds_amount = None
    if tds_amount is None:
        tds_text = 'To be calculated on first payment'
        payable_text = 'Calculated when TDS is determined'
    else:
        tds_text = _money(tds_amount, expense.currency)
        payable_text = _money(expense.total_amount - tds_amount, expense.currency)
        if tds_is_estimate:
            tds_text += ' (estimate)'
            payable_text += ' (estimated)'
    totals = [
        ['Bill total', _money(expense.total_amount, expense.currency)],
        ['TDS', tds_text],
        ['Net payable', payable_text],
    ]
    totals_table = Table(totals, colWidths=[48 * mm, 50 * mm], hAlign='RIGHT')
    totals_table.setStyle(TableStyle([
        ('ALIGN', (1, 0), (1, -1), 'RIGHT'), ('FONTNAME', (0, 0), (0, -1), 'Helvetica-Bold'),
        ('FONTNAME', (0, 2), (-1, 2), 'Helvetica-Bold'), ('LINEABOVE', (0, 2), (-1, 2), 0.8, colors.HexColor('#17324d')),
        ('FONTSIZE', (0, 0), (-1, -1), 9), ('TOPPADDING', (0, 0), (-1, -1), 4),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 4),
    ]))
    elements.append(totals_table)
    elements.append(Spacer(1, 6 * mm))
    elements.append(_paragraph(
        'This company-prepared statement records services and amounts for internal accounting. It is not a GST/tax '
        'invoice issued by the freelancer. TDS is deducted once on the first payment; any estimate shown is based '
        'on the configured rule and expected due date, and may differ from the final deduction.',
        small))
    if expense.is_draft:
        elements.append(Spacer(1, 3 * mm))
        elements.append(_paragraph('DRAFT - not finalized or posted to the ledger.', styles['Italic']))
    doc.build(elements)
    return output.getvalue()
