"""Trace of answers corrected in the MIS (Brice, 20 Nov 2026: data cleaning "with full traceability")."""
from django.conf import settings
from django.db import models


class AnswerEdit(models.Model):
    """One answer changed by a person in the MIS: who, when, which field, from what to what.

    Written by ``datahub.audit.record_edits`` each time a record (trackable object instance) or a
    follow-up response is saved from its detail page. Never updated or deleted by the application.
    """

    record = models.ForeignKey(
        "trackableobjects.TrackableObjectInstance", null=True, blank=True, on_delete=models.CASCADE,
        related_name="answer_edits",
    )
    response = models.ForeignKey(
        "trackableobjects.FollowUpEventResponse", null=True, blank=True, on_delete=models.CASCADE,
        related_name="answer_edits",
    )
    field = models.CharField(max_length=255)
    label = models.CharField(max_length=500, blank=True)
    old_value = models.JSONField(null=True, blank=True)
    new_value = models.JSONField(null=True, blank=True)
    reason = models.TextField(blank=True)
    edited_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    edited_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ["-edited_at", "-id"]
        constraints = [
            models.CheckConstraint(
                condition=models.Q(record__isnull=False) | models.Q(response__isnull=False),
                name="answer_edit_has_target",
            ),
        ]

    @property
    def target(self):
        return self.record if self.record_id else self.response


class DeletionLog(models.Model):
    """Rows deleted from a data table by an administrator (Brice, 24 Dec 2026: clear the test data
    before real data comes in). One row per deletion: who, when, why, which table and filters, how
    many rows, what went with them, and a copy of everything deleted (``copy``: one block per table,
    with the columns of that table's page). Photos and attached files are not kept.
    Never updated or deleted by the application."""

    table_slug = models.CharField(max_length=64)
    table_title = models.CharField(max_length=255)
    filters = models.JSONField(default=dict, blank=True)
    row_count = models.PositiveIntegerField()
    also_deleted = models.JSONField(default=dict, blank=True)
    reason = models.TextField()
    copy = models.JSONField(default=list, blank=True)
    deleted_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    # Kept as text too: the trace must survive the account.
    deleted_by_name = models.CharField(max_length=255, blank=True)
    deleted_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ["-deleted_at", "-id"]
