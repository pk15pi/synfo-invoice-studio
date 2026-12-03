"""UI action rules for the expense module: Edit only when editable, locked documents, no redundant buttons."""
from datetime import date
from decimal import Decimal as D

from django.core.exceptions import ValidationError
from django.urls import reverse

from . import services
from .models import CompanyExpense, EmployeeExpenseClaim as C, Vendor
from .tests import Base, pdf


class ExpenseUIActionTests(Base):
    def draft(self, **kw):
        e = self.expense(**kw)
        CompanyExpense.objects.filter(pk=e.pk).update(is_draft=True)
        e.refresh_from_db()
        return e

    def test_edit_button_only_on_editable_expense(self):
        d = self.draft()
        edit = reverse('exp:expense_edit', args=[d.pk])
        r = self.client.get(reverse('exp:expense_detail', args=[d.pk]))
        self.assertContains(r, edit)
        self.assertContains(r, 'Payments can be recorded after this draft is finalized.')
        self.client.post(reverse('exp:expense_finalize', args=[d.pk]))
        r = self.client.get(reverse('exp:expense_detail', args=[d.pk]))
        self.assertNotContains(r, edit)
        self.assertNotContains(r, 'Finalize &amp; post')
        all_page = self.client.get(reverse('exp:all')).content.decode()
        self.assertNotIn(edit, all_page)

    def test_edit_button_only_on_editable_claim(self):
        c = self.claim()
        edit = reverse('exp:claim_edit', args=[c.pk])
        self.assertContains(self.client.get(reverse('exp:claim_detail', args=[c.pk])), edit)
        services.submit_claim(c); services.start_review(c); services.approve_claim(c)
        self.assertFalse(c.is_editable)
        r = self.client.get(reverse('exp:claim_detail', args=[c.pk]))
        self.assertNotContains(r, edit)
        self.assertRedirects(self.client.get(edit), reverse('exp:claim_detail', args=[c.pk]))

    def test_documents_locked_after_finalize(self):
        d = self.draft()
        att = services.add_attachment(d, pdf(), 'vendor_invoice')
        rep = reverse('exp:att_replace', args=['company', att.pk])
        dele = reverse('exp:att_delete', args=['company', att.pk])
        self.assertContains(self.client.get(reverse('exp:expense_detail', args=[d.pk])), rep)
        self.client.post(reverse('exp:expense_finalize', args=[d.pk]))
        r = self.client.get(reverse('exp:expense_detail', args=[d.pk]))
        self.assertNotContains(r, rep); self.assertNotContains(r, dele)
        self.assertContains(r, reverse('exp:att_view', args=['company', att.pk]))
        self.assertContains(r, reverse('exp:expense_attach', args=[d.pk]))  # can still add documents
        self.client.post(dele)
        self.assertTrue(att.__class__.objects.filter(pk=att.pk).exists())
        self.client.post(rep, {'file': pdf('new.pdf')})
        att.refresh_from_db(); self.assertNotEqual(att.original_filename, 'new.pdf')

    def test_cancelled_expense_blocks_uploads(self):
        d = self.draft()
        services.cancel_expense(d, 'duplicate')
        r = self.client.get(reverse('exp:expense_detail', args=[d.pk]))
        self.assertNotContains(r, reverse('exp:expense_attach', args=[d.pk]))
        self.client.post(reverse('exp:expense_attach', args=[d.pk]), {'doc_type': 'vendor_invoice', 'attachments': pdf()})
        self.assertEqual(d.attachments.count(), 0)

    def test_claim_documents_locked_when_closed(self):
        c = self.claim()
        att = services.add_attachment(c, pdf(), 'receipt') if hasattr(services, 'add_attachment') else None
        services.submit_claim(c); services.start_review(c); services.approve_claim(c)
        if att:
            self.client.post(reverse('exp:att_delete', args=['claim', att.pk]))
            self.assertTrue(att.__class__.objects.filter(pk=att.pk).exists())

    def test_redundant_buttons_removed(self):
        d = self.draft()
        dash = self.client.get(reverse('exp:dashboard')).content.decode()
        for label in ('View all expenses', 'Manage categories', 'Manage vendors'):
            self.assertNotIn(label, dash)
        self.assertIn('class="xm-cards"', dash)
        self.assertNotIn('>All expenses</a></div>', self.client.get(reverse('exp:expense_detail', args=[d.pk])).content.decode())
        self.assertNotContains(self.client.get(reverse('exp:claim_detail', args=[self.claim().pk])), '>Review list<')
        self.assertNotContains(self.client.get(reverse('exp:vendor_detail', args=[self.vendor.pk])), '>Vendors</a></div>')

    def test_create_finalize_pay_workflow(self):
        d = self.draft()
        self.assertTrue(d.is_editable)
        self.client.post(reverse('exp:expense_finalize', args=[d.pk]))
        d.refresh_from_db()
        self.assertFalse(d.is_editable)
        self.client.post(reverse('exp:expense_payment', args=[d.pk]),
                         {'payment_date': '2026-05-15', 'method': 'upi', 'amount': str(d.total_amount)})
        d.refresh_from_db()
        self.assertEqual(d.payment_status, CompanyExpense.PAID)

    def test_all_expenses_action_icons(self):
        d = self.draft()
        detail = reverse('exp:expense_detail', args=[d.pk])
        edit = reverse('exp:expense_edit', args=[d.pk])
        r = self.client.get(reverse('exp:all'))
        body = r.content.decode()
        self.assertIn('title="View details" aria-label="View details"', body)
        self.assertIn('title="Edit" aria-label="Edit"', body)
        self.assertIn('title="Cancel" aria-label="Cancel"', body)
        self.assertIn('class="xm-cancel"', body)
        self.assertIn('>Cancel entry</button>', body)
        self.assertIn(f'href="{detail}"', body)
        # Expense ID link and View details share the same detail URL
        self.assertIn(f'<a href="{detail}">{d.expense_id}</a>', body)
        self.assertIn(f'href="{detail}" title="View details"', body)
        self.assertIn(f'href="{edit}"', body)
        self.assertIn('<svg class="ico ico-view"', body)
        self.assertIn('<svg class="ico ico-edit"', body)
        self.assertIn('<svg class="ico ico-deactivate"', body)
        self.assertNotIn('>Edit</a>', body)
        self.assertNotIn('<summary class="button secondary">Cancel</summary>', body)

        c = self.claim()
        claim_detail = reverse('exp:claim_detail', args=[c.pk])
        body = self.client.get(reverse('exp:all')).content.decode()
        self.assertIn(f'<a href="{claim_detail}">{c.claim_id}</a>', body)
        self.assertIn(f'href="{claim_detail}" title="View details"', body)


class ExpenseFormComboTests(Base):
    """Create/Edit expense + claim forms: searchable selects, prior-period help, FY enable/disable."""

    EXPENSE_SELECTS = (
        "vendor", "category", "subcategory", "amount_mode", "currency",
        "service_basis", "tds_section", "client", "project", "department", "employee", "relates_to_fy",
    )
    CLAIM_SELECTS = (
        "employee", "category", "subcategory", "currency", "client", "project", "relates_to_fy",
    )
    PRIOR_SNIPPET = "earlier financial year"

    def test_company_expense_form_marks_selects_and_prior_ui(self):
        from accounting.models import FinancialYear
        from .forms import CompanyExpenseForm

        form = CompanyExpenseForm()
        for name in self.EXPENSE_SELECTS:
            self.assertEqual(form.fields[name].widget.attrs.get("data-combo"), name, name)
        self.assertIn(("monthly", "Monthly fixed"), form.fields["service_basis"].choices)
        self.assertIn(("work", "Work based"), form.fields["service_basis"].choices)
        self.assertIn(self.PRIOR_SNIPPET, form.fields["is_prior_period"].help_text)
        self.assertTrue(form.fields["relates_to_fy"].disabled)
        self.assertTrue(form.fields["prior_period_note"].disabled)

        fy = FinancialYear.objects.get_or_create(
            start_year=2025, defaults={"start_date": date(2025, 4, 1), "end_date": date(2026, 3, 31)}
        )[0]
        e = self.expense(is_prior_period=True, relates_to_fy=fy, prior_period_note="old bill")
        CompanyExpense.objects.filter(pk=e.pk).update(is_draft=True)
        e.refresh_from_db()
        edit = CompanyExpenseForm(instance=e)
        self.assertFalse(edit.fields["relates_to_fy"].disabled)
        self.assertFalse(edit.fields["prior_period_note"].disabled)

        # Unticked POST (FY field absent because disabled) must clear relates_to_fy / note.
        cleared = CompanyExpenseForm(
            data={
                "expense_date": "2026-05-10",
                "vendor": str(e.vendor_id),
                "category": str(e.category_id),
                "subcategory": str(e.subcategory_id),
                "description": "VPS",
                "amount_mode": e.amount_mode,
                "amount_before_tax": "10000",
                "gst_amount": "1800",
                "cgst_amount": "0",
                "sgst_amount": "0",
                "igst_amount": "1800",
                "other_taxes": "0",
                "discount": "0",
                "total_amount": "11800",
                "currency": e.currency,
                "exchange_rate": "1",
                # is_prior_period omitted => False; relates_to_fy / note omitted (disabled)
            },
            instance=e,
        )
        self.assertTrue(cleared.is_valid(), cleared.errors)
        self.assertFalse(cleared.cleaned_data["is_prior_period"])
        self.assertIsNone(cleared.cleaned_data["relates_to_fy"])
        self.assertEqual(cleared.cleaned_data["prior_period_note"], "")

    def test_claim_form_marks_selects_and_prior_ui(self):
        from .forms import ClaimForm

        form = ClaimForm()
        for name in self.CLAIM_SELECTS:
            self.assertEqual(form.fields[name].widget.attrs.get("data-combo"), name, name)
        self.assertIn(self.PRIOR_SNIPPET, form.fields["is_prior_period"].help_text)
        self.assertTrue(form.fields["relates_to_fy"].disabled)
        self.assertTrue(form.fields["prior_period_note"].disabled)

    def test_expense_new_page_markup(self):
        r = self.client.get(reverse("exp:expense_new"))
        self.assertEqual(r.status_code, 200)
        body = r.content.decode()
        self.assertIn("invoice_app/combobox.js", body)
        for name in self.EXPENSE_SELECTS:
            self.assertIn(f'data-combo="{name}"', body, name)
        self.assertIn(self.PRIOR_SNIPPET, body)
        self.assertRegex(body, r'id="id_relates_to_fy"[^>]*disabled|disabled[^>]*id="id_relates_to_fy"')
        self.assertRegex(body, r'id="id_prior_period_note"[^>]*disabled|disabled[^>]*id="id_prior_period_note"')

    def test_claim_new_page_markup(self):
        r = self.client.get(reverse("exp:claim_new"))
        self.assertEqual(r.status_code, 200)
        body = r.content.decode()
        self.assertIn("invoice_app/combobox.js", body)
        for name in self.CLAIM_SELECTS:
            self.assertIn(f'data-combo="{name}"', body, name)
        self.assertIn(self.PRIOR_SNIPPET, body)
        self.assertRegex(body, r'id="id_relates_to_fy"[^>]*disabled|disabled[^>]*id="id_relates_to_fy"')

    def test_expense_edit_prior_enables_fy(self):
        from accounting.models import FinancialYear

        fy = FinancialYear.objects.get_or_create(
            start_year=2025, defaults={"start_date": date(2025, 4, 1), "end_date": date(2026, 3, 31)}
        )[0]
        e = self.expense(is_prior_period=True, relates_to_fy=fy, prior_period_note="old")
        CompanyExpense.objects.filter(pk=e.pk).update(is_draft=True)
        r = self.client.get(reverse("exp:expense_edit", args=[e.pk]))
        self.assertEqual(r.status_code, 200)
        body = r.content.decode()
        self.assertIn('id="id_relates_to_fy"', body)
        self.assertNotRegex(body, r'<select[^>]*id="id_relates_to_fy"[^>]*disabled')
        self.assertIn('checked', body)


class FreelancerBillWorkflowTests(Base):
    def bill_data(self, **overrides):
        data = {
            'expense_date': '2026-11-30',
            'vendor': str(Vendor.objects.create(name='Freelancer One', vendor_type='freelancer').pk),
            'service_basis': 'monthly',
            'service_fixed_fee': '1000',
            'category': str(self.tech.pk),
            'subcategory': '',
            'description': 'November freelancer services',
            'invoice_number': '',
            'invoice_date': '',
            'due_date': '',
            'currency': 'INR',
            'exchange_rate': '1',
            'tds_section': '',
            'client': '',
            'project': '',
            'department': '',
            'remarks': '',
            'lines-TOTAL_FORMS': '3',
            'lines-INITIAL_FORMS': '0',
            'lines-MIN_NUM_FORMS': '0',
            'lines-MAX_NUM_FORMS': '100',
            'lines-0-description': 'Design support',
            'lines-0-work_period': 'Nov 2026',
            'lines-0-quantity': '3',
            'lines-0-unit': 'hour',
            'lines-0-unit_rate': '100',
            'lines-1-description': 'Testing work',
            'lines-1-work_period': 'Nov 2026',
            'lines-1-quantity': '2',
            'lines-1-unit': 'task',
            'lines-1-unit_rate': '250',
        }
        data.update(overrides)
        return data

    def test_bill_calculates_monthly_fee_and_work_lines_and_downloads_statement(self):
        from compliance.models import StatutoryRule

        StatutoryRule.objects.create(kind=StatutoryRule.TDS, key='194J', effective_from=date(2026, 4, 1),
                                     params={'rate': '10', 'threshold_single': None})
        data = self.bill_data()
        data['tds_section'] = '194J'
        page = self.client.get(reverse('exp:freelancer_bill_new') + f"?vendor={data['vendor']}")
        self.assertContains(page, 'Calculated bill total')
        self.assertContains(page, 'Add work line')
        response = self.client.post(reverse('exp:freelancer_bill_new'), data)
        self.assertEqual(response.status_code, 302)
        expense = CompanyExpense.objects.get(description='November freelancer services')
        self.assertEqual(expense.amount_before_tax, D('1800.00'))
        self.assertEqual(expense.total_amount, D('1800.00'))
        self.assertEqual(expense.service_fixed_fee, D('1000.00'))
        self.assertEqual(list(expense.freelancer_lines.values_list('line_total', flat=True)),
                         [D('300.00'), D('500.00')])
        self.assertTrue(expense.is_draft)
        self.assertEqual(expense.tax_treatment, CompanyExpense.TAX_TDS)

        statement = self.client.get(reverse('exp:freelancer_statement', args=[expense.pk]))
        self.assertEqual(statement.status_code, 200)
        self.assertEqual(statement['Content-Type'], 'application/pdf')
        self.assertIn(b'%PDF', statement.content[:10])
        import pymupdf
        document = pymupdf.open(stream=statement.content, filetype='pdf')
        text = '\n'.join(page.get_text() for page in document)
        self.assertIn('not a tax invoice', text)
        self.assertIn('Design support', text)
        self.assertIn('1,800.00', text)
        self.assertIn('180.00 (estimate)', text)
        self.assertIn('1,620.00 (estimated)', text)

        detail = self.client.get(reverse('exp:expense_detail', args=[expense.pk]))
        self.assertContains(detail, 'Freelancer bill breakdown')
        self.assertContains(detail, 'Download service statement PDF')

        self.client.post(reverse('exp:expense_finalize', args=[expense.pk]))
        line = expense.freelancer_lines.first()
        line.quantity = D('4')
        with self.assertRaises(ValidationError):
            line.save()

    def test_bill_requires_positive_fixed_fee_or_work_line(self):
        data = self.bill_data(service_fixed_fee='0')
        for key in list(data):
            if key.startswith('lines-0-') or key.startswith('lines-1-'):
                data[key] = ''
        response = self.client.post(reverse('exp:freelancer_bill_new'), data)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Enter a monthly fixed fee or at least one work line.')
        self.assertFalse(CompanyExpense.objects.filter(description='November freelancer services').exists())

    def test_work_based_bill_uses_quantity_times_rate_without_monthly_fee(self):
        response = self.client.post(
            reverse('exp:freelancer_bill_new'),
            self.bill_data(service_basis='work', service_fixed_fee='0'))
        self.assertEqual(response.status_code, 302)
        expense = CompanyExpense.objects.get(description='November freelancer services')
        self.assertEqual(expense.service_fixed_fee, D('0.00'))
        self.assertEqual(expense.amount_before_tax, D('800.00'))
        self.assertEqual(expense.total_amount, D('800.00'))

    def test_vendor_profile_links_to_freelancer_bill(self):
        freelancer = Vendor.objects.create(name='Freelancer Link', vendor_type='freelancer')
        response = self.client.get(reverse('exp:vendor_detail', args=[freelancer.pk]))
        self.assertContains(response, reverse('exp:freelancer_bill_new') + f'?vendor={freelancer.pk}')


class ClaimMenuNameTests(Base):
    """Expense Management menu / page labels for Add + Review Employee Claim."""

    def test_nav_menu_labels(self):
        r = self.client.get(reverse("exp:dashboard"))
        body = r.content.decode()
        self.assertIn(">Add Employee Claim</a>", body)
        self.assertIn(">Review Employee Claim</a>", body)
        self.assertNotIn(">Employee Claims</a>", body)
        self.assertNotIn(">Review Claims</a>", body)
        # Add points at the create form; Review still at the review queue (routes unchanged).
        self.assertIn(reverse("exp:claim_new"), body)
        self.assertIn(reverse("exp:review"), body)

    def test_add_claim_page_title(self):
        r = self.client.get(reverse("exp:claim_new"))
        self.assertContains(r, "Add Employee Claim")
        self.assertNotContains(r, "New employee claim")

    def test_review_page_title(self):
        r = self.client.get(reverse("exp:review"))
        self.assertContains(r, "Review Employee Claim")
        body = r.content.decode()
        self.assertNotIn(">Review claims<", body)

    def test_dashboard_and_all_quick_links(self):
        for name in ("exp:dashboard", "exp:all"):
            body = self.client.get(reverse(name)).content.decode()
            self.assertIn(">Add Employee Claim</a>", body)
            self.assertNotIn(">+ Employee claim</a>", body)


class AllExpensesFilterLayoutTests(Base):
    """All expenses filter redesign: primary row, labelled period, grouped more filters, chips."""

    def test_filter_layout_groups_and_comboboxes(self):
        r = self.client.get(reverse("exp:all"))
        self.assertEqual(r.status_code, 200)
        body = r.content.decode()
        self.assertIn("ae-filter-primary", body)
        self.assertIn("ae-filter-period", body)
        self.assertIn(">Date period<", body)
        self.assertIn("ae-more-grouped", body)
        self.assertIn(">Claim workflow<", body)
        self.assertIn(">Vendor / Paid by<", body)
        self.assertIn(">Organisation<", body)
        # Type + Payment status are plain native selects (no typing); other filters keep comboboxes.
        self.assertNotIn("data-combo=\"ae-type\"", body)
        self.assertNotIn("data-combo=\"ae-payment-status\"", body)
        self.assertRegex(body, r'<select class="field" name="type"(?! data-combo)')
        self.assertRegex(body, r'<select class="field" name="payment_status"(?! data-combo)')
        self.assertIn("data-combo=\"ae-category\"", body)
        self.assertIn("data-combo=\"ae-vendor\"", body)
        self.assertIn("invoice_app/combobox.js", body)
        from pathlib import Path as P
        from django.conf import settings
        css = (P(settings.BASE_DIR) / "expense_management" / "static" / "expense_management" / "expense.css").read_text(encoding="utf-8")
        self.assertIn("ae-period-wrap .standard-period-filter", css)
        self.assertIn("flex:0 1 auto!important", css)
        self.assertIn("gap:8px!important", css)
        # More filters stays closed by default
        self.assertIn('<details class="more-filters"', body)
        self.assertNotRegex(body, r'<details class="more-filters"\s+open')

    def test_more_filters_open_when_entity_active_and_chips_remove_one(self):
        d = self.expense()
        CompanyExpense.objects.filter(pk=d.pk).update(is_draft=True)
        r = self.client.get(reverse("exp:all"), {"vendor": str(d.vendor_id), "type": "company"})
        body = r.content.decode()
        self.assertRegex(body, r'<details class="more-filters"\s+open')
        self.assertIn("ae-filter-chips", body)
        self.assertIn("Vendor:", body)
        self.assertIn("Type: Company expenses", body)
        # Removing Type keeps vendor
        self.assertIn(f"vendor={d.vendor_id}", body)
        # Entity filter still works with no period (all dates)
        self.assertGreaterEqual(r.context["total_rows"], 1)
        # Chip URL for type drops only type
        chips = {c["key"]: c for c in r.context["filter_chips"]}
        self.assertIn("type", chips)
        self.assertIn("vendor", chips)
        self.assertNotIn("type=", chips["type"]["url"])
        self.assertIn(f"vendor={d.vendor_id}", chips["type"]["url"])


    def test_claim_status_keeps_company_expenses(self):
        e = self.expense()
        c = self.claim()
        r = self.client.get(reverse("exp:all"), {"claim_status": "draft"})
        self.assertEqual(r.status_code, 200)
        body = r.content.decode()
        self.assertIn(e.expense_id, body)
        self.assertIn(c.claim_id, body)
        self.assertIn("Claim status: Draft", body)
        # Type=claim still hides company rows
        body = self.client.get(reverse("exp:all"), {"claim_status": "draft", "type": "claim"}).content.decode()
        self.assertNotIn(e.expense_id, body)
        self.assertIn(c.claim_id, body)

    def test_unassigned_employee_and_department_filters_and_chips(self):
        unassigned = self.expense()
        assigned = self.expense(employee=self.emp, department=self.dept, invoice_number="ASN-1")
        # Unassigned options are in the More filters dropdowns
        page = self.client.get(reverse("exp:all")).content.decode()
        self.assertIn('name="employee"', page)
        self.assertRegex(page, r'name="employee"[\s\S]*?<option value="none"')
        self.assertRegex(page, r'name="department"[\s\S]*?<option value="none"')
        body = self.client.get(reverse("exp:all"), {"employee": "none"}).content.decode()
        self.assertIn(unassigned.expense_id, body)
        self.assertNotIn(assigned.expense_id, body)
        self.assertIn("Employee: Unassigned", body)
        body = self.client.get(reverse("exp:all"), {"department": "none"}).content.decode()
        self.assertIn(unassigned.expense_id, body)
        self.assertNotIn(assigned.expense_id, body)
        self.assertIn("Department: Unassigned", body)
        body = self.client.get(reverse("exp:all"), {"employee": str(self.emp.pk)}).content.decode()
        self.assertNotIn(unassigned.expense_id, body)
        self.assertIn(assigned.expense_id, body)

    def test_empty_filters_show_clear_message(self):
        self.expense()
        r = self.client.get(reverse("exp:all"), {"type": "claim"})
        self.assertEqual(r.status_code, 200)
        body = r.content.decode()
        self.assertIn("No expenses match these filters", body)
        self.assertIn("Clear filters", body)
        self.assertIn(f'href="{reverse("exp:all")}"', body)
        self.assertNotIn('id="all-table"', body)

    def test_non_numeric_entity_filter_does_not_500_and_is_ignored(self):
        e = self.expense()
        for params in ({"category": "Office"}, {"vendor": "Host Co"}, {"employee": "Asha"}, {"department": "Engineering"}):
            r = self.client.get(reverse("exp:all"), params)
            self.assertEqual(r.status_code, 200, params)
            body = r.content.decode()
            self.assertIn(e.expense_id, body)
            # No removable chip for the invalid value (hidden filter-summary may still echo the raw query).
            self.assertNotRegex(body, r'class="ae-chip"[^>]*>\s*(Category|Vendor|Employee|Department):')
