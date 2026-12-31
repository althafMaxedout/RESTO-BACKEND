from django.utils.cache import add_never_cache_headers


def private_api_responses(get_response):
    """Keep bills, account details and login responses out of shared caches."""
    def middleware(request):
        response = get_response(request)
        # Public catalog pictures explicitly opt in to caching in PictureView.
        if request.path_info.startswith("/api/") and not (
            request.path_info.startswith("/api/images/")
            and response.get("Content-Type") == "image/jpeg"
            and response.status_code == 200
        ):
            add_never_cache_headers(response)
        return response

    return middleware
