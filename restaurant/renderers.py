from rest_framework.renderers import JSONRenderer


class QRRenderer(JSONRenderer):
    """Accept PNG requests for the QR download and keep DRF errors in JSON."""

    media_type = "image/png"
    format = "png"

    def render(self, data, accepted_media_type=None, renderer_context=None):
        # The successful download returns an HttpResponse containing the PNG directly.
        renderer_context["response"]["Content-Type"] = "application/json"
        return super().render(data, accepted_media_type, renderer_context)
