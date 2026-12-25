from django import template

from datahub import scope

register = template.Library()


@register.filter
def can_manage_data(user):
    return scope.can_manage_data(user)


@register.filter
def is_desktop_staff(user):
    return scope.is_desktop_staff(user)
