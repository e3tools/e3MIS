import mimetypes

from django.contrib.auth.mixins import LoginRequiredMixin
from django.http import FileResponse, Http404
from django.shortcuts import get_object_or_404
from django.views import View

from datahub import scope
from subprojects.models import Attachment
from trackableobjects.models import FollowUpEventResponse, TrackableObjectInstance


class AttachmentFileView(LoginRequiredMixin, scope.CanManageDataMixin, View):
    """A file answer, streamed after the access check of the data pages.

    Links to files go through here and never to the storage: a private store (the demo's blob
    store) has no public address, and a file is only for those who may see its form.
    """

    def get(self, request, pk):
        attachment = get_object_or_404(Attachment, pk=pk)
        if not attachment.file or not self._in_scope(request.user, attachment):
            raise Http404()
        name = attachment.file.name.rsplit("/", 1)[-1]
        try:
            handle = attachment.file.open("rb")
        except FileNotFoundError as exc:
            raise Http404() from exc
        content_type = mimetypes.guess_type(name)[0] or "application/octet-stream"
        return FileResponse(handle, filename=name, content_type=content_type)

    @staticmethod
    def _in_scope(user, attachment):
        ids = scope.scope_unit_ids(user)
        if attachment.trackable_object_instance_id:
            records = TrackableObjectInstance.objects.filter(pk=attachment.trackable_object_instance_id)
            return scope.records_in(records, ids).exists()
        if attachment.follow_up_event_response_id:
            responses = FollowUpEventResponse.objects.filter(pk=attachment.follow_up_event_response_id)
            return scope.responses_in(responses, ids).exists()
        # Files of the older sub-project module: MIS desktop staff only.
        return scope.is_desktop_staff(user)
