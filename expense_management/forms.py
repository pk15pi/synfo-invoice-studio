from django import forms
from django.core.exceptions import ValidationError

from employee_management.models import Department, Employee
from employee_management.validators import validate_ifsc, validate_pan
from invoice_app.models import Client, ProjectTemplate

from .models import (PAYMENT_METHODS, CompanyExpense, CompanyExpenseAttachment, EmployeeExpenseAttachment,
                     EmployeeExpenseClaim, ExpenseCategory, ExpenseSubcategory, FreelancerBillLine, Vendor)

DATE = forms.DateInput(attrs={'type': 'date'}, format='%Y-%m-%d')
GSTIN_RE = r'^[0-9]{2}[A-Z0-9]{10}[0-9A-Z]{3}$'


class StyledForm(forms.ModelForm):
    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        for f in self.fields.values():
            if isinstance(f.widget, forms.DateInput):
                f.widget = DATE
                f.input_formats = ['%Y-%m-%d', '%d-%m-%Y']
            if not isinstance(f.widget, (forms.CheckboxInput,)):
                f.widget.attrs.setdefault('class', 'field')


def _subcat_field(form, types):
    form.fields['subcategory'].queryset = ExpenseSubcategory.objects.filter(active=True).select_related('category')
    form.fields['subcategory'].label_from_instance = lambda s: s.name
    form.fields['category'].queryset = ExpenseCategory.objects.filter(active=True, category_type__in=types)
    inst = form.instance
    if inst.pk:  # keep a since-deactivated category/subcategory selectable on old records
        form.fields['category'].queryset = ExpenseCategory.objects.filter(
            pk__in=list(form.fields['category'].queryset.values_list('pk', flat=True)) + [inst.category_id])
        if inst.subcategory_id:
            form.fields['subcategory'].queryset = ExpenseSubcategory.objects.filter(
                pk__in=list(form.fields['subcategory'].queryset.values_list('pk', flat=True)) + [inst.subcategory_id])


def _link_fields(form):
    if 'client' in form.fields:
        form.fields['client'].queryset = Client.objects.all()
    if 'project' in form.fields:
        form.fields['project'].queryset = ProjectTemplate.objects.select_related('client')
    if 'department' in form.fields:
        form.fields['department'].queryset = Department.objects.all()


def _combo_selects(form):
    """Mark every <select> for the searchable combobox (strict: only existing options)."""
    for name, field in form.fields.items():
        if isinstance(field.widget, (forms.Select, forms.SelectMultiple)):
            field.widget.attrs.setdefault("data-combo", name)


def _prior_period_ui(form):
    """Help text on the checkbox; enable Relates-to-FY / note only when prior-period is ticked."""
    if "is_prior_period" not in form.fields:
        return
    form.fields["is_prior_period"].help_text = (
        "Tick if this cost belongs to an earlier financial year "
        "(e.g. a last-year bill paid now). It still posts on the expense date "
        "but goes to the Prior-period expense account and is shown separately in reports."
    )
    if form.is_bound:
        prior_on = form.add_prefix("is_prior_period") in form.data
    else:
        prior_on = bool(getattr(form.instance, "is_prior_period", False))
    for name in ("relates_to_fy", "prior_period_note"):
        if name in form.fields:
            form.fields[name].disabled = not prior_on


def _clear_prior_period_fields(cleaned):
    """Disabled fields do not POST; always clear FY/note when prior-period is unticked."""
    if not cleaned.get("is_prior_period"):
        cleaned["relates_to_fy"] = None
        cleaned["prior_period_note"] = ""
    return cleaned


class CompanyExpenseForm(StyledForm):
    tds_section = forms.ChoiceField(required=False)

    class Meta:
        model = CompanyExpense
        fields = ['expense_date', 'vendor', 'category', 'subcategory', 'description', 'invoice_number', 'invoice_date',
                  'due_date', 'service_basis', 'tds_section', 'amount_mode', 'amount_before_tax', 'gst_amount',
                  'cgst_amount', 'sgst_amount',
                  'igst_amount', 'other_taxes', 'discount', 'total_amount', 'currency', 'exchange_rate', 'client',
                  'project', 'department', 'employee', 'remarks', 'is_prior_period', 'relates_to_fy',
                  'prior_period_note']
        widgets = {'remarks': forms.Textarea(attrs={'rows': 2}), 'expense_date': DATE, 'invoice_date': DATE,
                   'due_date': DATE}

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        _subcat_field(self, [ExpenseCategory.COMPANY, ExpenseCategory.BOTH])
        _link_fields(self)
        vq = Vendor.objects.filter(status=Vendor.ACTIVE)
        if self.instance.vendor_id:
            vq = Vendor.objects.filter(pk__in=list(vq.values_list('pk', flat=True)) + [self.instance.vendor_id])
        self.fields['vendor'].queryset = vq
        self.fields['employee'].queryset = Employee.objects.select_related('department')
        self.fields['employee'].required = False
        for f in ('amount_before_tax', 'gst_amount', 'cgst_amount', 'sgst_amount', 'igst_amount', 'other_taxes',
                  'discount', 'total_amount'):
            self.fields[f].required = False
            self.fields[f].widget.attrs.update(step='0.01', min='0')
        self.fields['exchange_rate'].widget.attrs.update(step='0.0001', min='0')
        self.fields['total_amount'].help_text = 'Auto = before tax + GST + other taxes - discount (or enter directly).'
        self.fields['cgst_amount'].help_text = 'Optional split for the GST report.'
        self.fields['service_basis'].help_text = 'For freelancers, choose whether this bill is monthly fixed or work based.'
        self.fields['tds_section'].help_text = 'Select the configured section for automatic one-time TDS on the first payment.'
        self.fields['tds_section'].choices = _tds_section_choices(
            self.instance.tds_section or (self.instance.vendor.tds_section if self.instance.vendor_id else ''))
        if self.instance.vendor_id and not self.initial.get('tds_section'):
            self.initial['tds_section'] = self.instance.vendor.tds_section
        _combo_selects(self)
        _prior_period_ui(self)

    def clean(self):
        d = super().clean()
        from .models import ZERO
        for f in ('amount_before_tax', 'gst_amount', 'cgst_amount', 'sgst_amount', 'igst_amount', 'other_taxes',
                  'discount', 'total_amount'):
            if d.get(f) is None:
                d[f] = ZERO
                setattr(self.instance, f, ZERO)
        d = _clear_prior_period_fields(d)
        vendor = d.get('vendor')
        if vendor:
            if not d.get('tds_section'):
                d['tds_section'] = vendor.tds_section
                self.instance.tds_section = vendor.tds_section
        if not d.get('is_prior_period'):
            self.instance.relates_to_fy = None
            self.instance.prior_period_note = ''
        return d


class PaymentForm(forms.Form):
    payment_date = forms.DateField(widget=DATE, input_formats=['%Y-%m-%d', '%d-%m-%Y'])
    method = forms.ChoiceField(choices=PAYMENT_METHODS)
    amount = forms.DecimalField(max_digits=14, decimal_places=2, min_value=0.01)
    reference = forms.CharField(label='Transaction reference', max_length=80, required=False)
    bank_account = forms.CharField(label='Bank account used', max_length=120, required=False)
    bank = forms.ModelChoiceField(label='Paid from (ledger)', queryset=None, required=False,
                                  empty_label='Default bank account')
    tds_amount = forms.DecimalField(label='TDS deducted', max_digits=14, decimal_places=2, min_value=0,
                                    required=False)
    remarks = forms.CharField(max_length=300, required=False)

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        from bank_management.models import BankAccount
        self.fields['bank'].queryset = BankAccount.objects.filter(active=True)
        if 'tds_amount' in self.fields:
            self.fields['tds_amount'].help_text = (
                'Leave blank to calculate TDS from the configured section. Freelancer/service bills deduct it once '
                'on the first payment; enter an amount to override.')
        for f in self.fields.values():
            f.widget.attrs.setdefault('class', 'field')


class FreelancerSettlementForm(forms.Form):
    payment_date = forms.DateField(widget=DATE, input_formats=['%Y-%m-%d', '%d-%m-%Y'])
    method = forms.ChoiceField(choices=PAYMENT_METHODS)
    reference = forms.CharField(label='Transaction reference', max_length=80, required=False)
    bank_account = forms.CharField(label='Bank account used', max_length=120, required=False)
    bank = forms.ModelChoiceField(label='Paid from (ledger)', queryset=None, required=False,
                                  empty_label='Default bank account')
    tds_amount = forms.DecimalField(label='TDS override', max_digits=14, decimal_places=2, min_value=0,
                                    required=False, help_text='Leave blank to calculate TDS from the configured section.')
    remarks = forms.CharField(max_length=300, required=False)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        from bank_management.models import BankAccount
        self.fields['bank'].queryset = BankAccount.objects.filter(active=True)
        for name, field in self.fields.items():
            field.widget.attrs.setdefault('class', 'field')
            if isinstance(field.widget, forms.Select):
                field.widget.attrs.setdefault('data-combo', f'freelancer-settlement-{name}')


class PaymentConfirmationEmailForm(forms.Form):
    to_email = forms.EmailField(label='Send to')
    subject = forms.CharField(max_length=200)
    body = forms.CharField(label='Message', widget=forms.Textarea(attrs={'rows': 7}))
    attach_documents = forms.BooleanField(
        label='Attach payment receipt (and freelancer bill, if applicable)',
        required=False,
        initial=True,
        help_text='Uncheck to send only the email text.',
    )

    def clean_subject(self):
        subject = self.cleaned_data['subject'].strip()
        if '\r' in subject or '\n' in subject:
            raise ValidationError('Subject must be a single line.')
        return subject


class ReimbursementForm(PaymentForm):
    payment_date = None
    tds_amount = None
    reimbursement_date = forms.DateField(widget=DATE, input_formats=['%Y-%m-%d', '%d-%m-%Y'])
    field_order = ['reimbursement_date', 'amount', 'method', 'bank_account', 'bank', 'reference', 'remarks']


class ClaimForm(StyledForm):
    class Meta:
        model = EmployeeExpenseClaim
        fields = ['employee', 'claim_date', 'expense_date', 'category', 'subcategory', 'description', 'amount_claimed',
                  'currency', 'exchange_rate', 'business_purpose', 'client', 'project', 'travel_from', 'travel_to',
                  'travel_start_date', 'travel_end_date', 'remarks', 'is_prior_period', 'relates_to_fy',
                  'prior_period_note']
        widgets = {'remarks': forms.Textarea(attrs={'rows': 2}), 'claim_date': DATE, 'expense_date': DATE,
                   'travel_start_date': DATE, 'travel_end_date': DATE}

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        _subcat_field(self, [ExpenseCategory.CLAIM, ExpenseCategory.BOTH])
        _link_fields(self)
        eq = Employee.objects.filter(status__in=Employee.EMPLOYED)
        if self.instance.employee_id:
            eq = Employee.objects.filter(pk__in=list(eq.values_list('pk', flat=True)) + [self.instance.employee_id])
        self.fields['employee'].queryset = eq.select_related('department')
        self.fields['amount_claimed'].widget.attrs.update(step='0.01', min='0.01')
        self.fields['exchange_rate'].widget.attrs.update(step='0.0001', min='0')
        _combo_selects(self)
        _prior_period_ui(self)

    def clean(self):
        d = super().clean()
        d = _clear_prior_period_fields(d)
        if not d.get('is_prior_period'):
            self.instance.relates_to_fy = None
            self.instance.prior_period_note = ''
        return d


class VendorForm(StyledForm):
    tds_section = forms.ChoiceField(label='Default TDS section', required=False)

    class Meta:
        model = Vendor
        fields = ['name', 'vendor_type', 'contact_person', 'mobile', 'email', 'address', 'city', 'state', 'country',
                  'gstin', 'pan', 'tds_section', 'website', 'bank_name', 'bank_account_number', 'ifsc', 'remarks',
                  'status']
        widgets = {'address': forms.Textarea(attrs={'rows': 2}), 'remarks': forms.Textarea(attrs={'rows': 2})}

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self.fields['tds_section'].choices = _tds_section_choices(self.instance.tds_section)
        self.fields['tds_section'].help_text = (
            'Default configured section used for TDS on freelancer or non-GST manpower/service bills.')

    def clean_gstin(self):
        import re
        v = (self.cleaned_data.get('gstin') or '').upper().strip()
        if v and not re.match(GSTIN_RE, v):
            raise forms.ValidationError('GSTIN must be 15 characters, e.g. 06AABFQ2999K1ZQ.')
        return v

    def clean_tds_section(self):
        from compliance.models import StatutoryRule
        return StatutoryRule.norm_key(StatutoryRule.TDS, self.cleaned_data.get('tds_section', ''))

    def clean_pan(self):
        v = (self.cleaned_data.get('pan') or '').upper().strip()
        validate_pan(v)
        return v

    def clean_ifsc(self):
        v = (self.cleaned_data.get('ifsc') or '').upper().strip()
        validate_ifsc(v)
        return v


def _tds_section_choices(current=''):
    from compliance.models import StatutoryRule
    sections = list(StatutoryRule.objects.filter(
        kind=StatutoryRule.TDS, active=True).order_by('key').values_list('key', flat=True).distinct())
    if current and current not in sections:
        sections.append(current)
    return [('', '---------')] + [(section, section) for section in sections]


class QuickVendorForm(VendorForm):
    class Meta(VendorForm.Meta):
        fields = ['name', 'vendor_type', 'gstin', 'tds_section', 'mobile', 'email', 'city', 'state']


class CategoryForm(StyledForm):
    class Meta:
        model = ExpenseCategory
        fields = ['name', 'category_type', 'description', 'active']


class SubcategoryForm(StyledForm):
    class Meta:
        model = ExpenseSubcategory
        fields = ['name', 'active']


class AttachmentTypeForm(forms.Form):
    def __init__(self, choices, *a, **kw):
        super().__init__(*a, **kw)
        self.fields['doc_type'] = forms.ChoiceField(choices=choices, widget=forms.Select(attrs={'class': 'field'}))


class FreelancerBillForm(forms.Form):
    expense_date = forms.DateField(label='Bill date', widget=DATE)
    vendor = forms.ModelChoiceField(queryset=Vendor.objects.none(), label='Freelancer')
    service_basis = forms.ChoiceField(label='Pay basis', choices=CompanyExpense.SERVICE_BASES)
    service_fixed_fee = forms.DecimalField(label='Monthly fixed fee', max_digits=14, decimal_places=2,
                                           min_value=0, required=False, initial=0)
    category = forms.ModelChoiceField(queryset=ExpenseCategory.objects.none())
    subcategory = forms.ModelChoiceField(queryset=ExpenseSubcategory.objects.none(), required=False)
    description = forms.CharField(max_length=300, help_text='Short summary shown on the expense ledger.')
    invoice_number = forms.CharField(label='Freelancer invoice number (if provided)', max_length=60, required=False)
    invoice_date = forms.DateField(required=False, widget=DATE)
    due_date = forms.DateField(label='Payment due date', required=False, widget=DATE)
    currency = forms.ChoiceField(choices=CompanyExpense._meta.get_field('currency').choices, initial='INR')
    exchange_rate = forms.DecimalField(max_digits=12, decimal_places=4, min_value=0.0001, initial=1)
    tds_section = forms.ChoiceField(label='TDS section', required=False)
    client = forms.ModelChoiceField(queryset=Client.objects.all(), required=False)
    project = forms.ModelChoiceField(queryset=ProjectTemplate.objects.all(), required=False)
    department = forms.ModelChoiceField(queryset=Department.objects.all(), required=False)
    remarks = forms.CharField(max_length=300, required=False, widget=forms.Textarea(attrs={'rows': 2}))

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        vendor_qs = Vendor.objects.filter(status=Vendor.ACTIVE, vendor_type='freelancer')
        initial_vendor = self.initial.get('vendor')
        if initial_vendor:
            vendor_qs = Vendor.objects.filter(pk__in=list(vendor_qs.values_list('pk', flat=True)) +
                                               [getattr(initial_vendor, 'pk', initial_vendor)])
            if not self.initial.get('tds_section'):
                self.initial['tds_section'] = getattr(initial_vendor, 'tds_section', '')
        self.fields['vendor'].queryset = vendor_qs
        self.fields['category'].queryset = ExpenseCategory.objects.filter(
            active=True, category_type__in=[ExpenseCategory.COMPANY, ExpenseCategory.BOTH])
        self.fields['subcategory'].queryset = ExpenseSubcategory.objects.filter(active=True)
        self.fields['tds_section'].choices = _tds_section_choices(
            getattr(initial_vendor, 'tds_section', '') if initial_vendor else '')
        self.fields['tds_section'].help_text = (
            'TDS is calculated using the configured rule when the first payment is recorded.')
        self.fields['service_fixed_fee'].widget.attrs.update(step='0.01', min='0')
        self.fields['exchange_rate'].widget.attrs.update(step='0.0001', min='0.0001')
        for name, field in self.fields.items():
            field.widget.attrs.setdefault('class', 'field')
            if isinstance(field.widget, forms.Select):
                field.widget.attrs.setdefault('data-combo', f'freelancer-{name}')


class FreelancerWorkLineForm(forms.Form):
    description = forms.CharField(max_length=180, label='Service / work description')
    work_period = forms.CharField(max_length=60, label='Work date / period', required=False,
                                  help_text='For example, 1-30 Nov 2026.')
    quantity = forms.DecimalField(max_digits=12, decimal_places=3, min_value=0.001)
    unit = forms.ChoiceField(choices=FreelancerBillLine.UNITS, required=False)
    unit_rate = forms.DecimalField(max_digits=14, decimal_places=2, min_value=0, label='Rate per unit')

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for name, field in self.fields.items():
            field.widget.attrs.setdefault('class', 'field')
            if isinstance(field.widget, forms.Select):
                field.widget.attrs.setdefault('data-combo', f'freelancer-line-{name}')

    def clean(self):
        data = super().clean()
        if any(data.get(name) not in (None, '') for name in ('description', 'quantity', 'unit_rate')) and not data.get('unit'):
            self.add_error('unit', 'Choose a unit for this work line.')
        return data


FreelancerWorkLineFormSet = forms.formset_factory(
    FreelancerWorkLineForm, extra=1, can_delete=True, max_num=100, validate_max=True)


COMPANY_DOC_TYPES = CompanyExpenseAttachment.TYPES
CLAIM_DOC_TYPES = EmployeeExpenseAttachment.TYPES
