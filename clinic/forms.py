from django import forms

from .domain import Priority
from .models import ServiceLine, phone_validator


class PhoneField(forms.CharField):
    """Accepts '0700 000 001' or '0700-000-001': spacing is removed before validation."""

    def __init__(self, **kwargs):
        kwargs.setdefault("max_length", 20)
        kwargs.setdefault("required", False)
        super().__init__(validators=[phone_validator], **kwargs)

    def to_python(self, value):
        value = super().to_python(value)
        return value.replace(" ", "").replace("-", "") if value else value


class CheckInForm(forms.Form):
    service_line = forms.ModelChoiceField(
        queryset=ServiceLine.objects.none(),
        widget=forms.RadioSelect,
        empty_label=None,
        label="Service",
    )
    priority = forms.ChoiceField(
        choices=Priority.choices,
        initial=Priority.ROUTINE,
        widget=forms.RadioSelect,
        label="Priority",
    )
    is_return = forms.BooleanField(required=False, label="Return visit")
    patient_name = forms.CharField(max_length=120, label="Patient name")
    phone = PhoneField(label="Phone (optional, for SMS updates)")

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["service_line"].queryset = ServiceLine.objects.filter(is_active=True)


class PriorityForm(forms.Form):
    priority = forms.ChoiceField(choices=Priority.choices)


class TransferForm(forms.Form):
    service_line = forms.ModelChoiceField(queryset=ServiceLine.objects.filter(is_active=True))


class BookingForm(forms.Form):
    service_line = forms.ModelChoiceField(queryset=ServiceLine.objects.none(), label="Service")
    date = forms.DateField(widget=forms.DateInput(attrs={"type": "date"}))
    slot = forms.IntegerField(widget=forms.HiddenInput, required=True)
    patient_name = forms.CharField(max_length=120, label="Patient name")
    phone = PhoneField(label="Phone (optional)")

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["service_line"].queryset = ServiceLine.objects.filter(is_active=True)
