from django.contrib import messages


def add_form_errors(request, form):
    """Đưa lỗi của form ra messages, vì các template tự viết thẻ input và không in lỗi."""
    for field, errors in form.errors.items():
        label = "" if field == "__all__" else f"{form.fields[field].label or field.replace('_', ' ').title()}: "
        for error in errors:
            messages.error(request, f"{label}{error}")
