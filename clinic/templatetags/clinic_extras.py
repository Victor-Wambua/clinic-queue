from django import template

register = template.Library()

PRIORITY_LABELS = {"routine": "Routine", "urgent": "Urgent", "emergency": "Emergency"}


@register.filter
def priority_label(value: str) -> str:
    return PRIORITY_LABELS.get(value, value)


@register.simple_tag
def logo(size: int = 32) -> str:
    from django.utils.html import format_html

    return format_html(
        '<svg class="logo" width="{0}" height="{0}" viewBox="0 0 32 32" aria-hidden="true" focusable="false">'
        '<rect width="32" height="32" rx="8" fill="currentColor"/>'
        '<path d="M13 7h6v6h6v6h-6v6h-6v-6H7v-6h6z" fill="#fff"/>'
        '<circle cx="25" cy="7" r="3.2" fill="#F2A33A"/></svg>',
        size,
    )
