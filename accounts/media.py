"""One way to turn a stored image into a URL the frontend can load."""

def media_url(request, file_or_name):
    """
    Absolute URL for an ImageField/FileField value (or a stored file name).
    Returns None when there is no file, so the frontend shows its default avatar.
    """
    if not file_or_name:
        return None
    try:
        if hasattr(file_or_name, "url"):
            url = file_or_name.url
        else:
            from django.core.files.storage import default_storage

            url = default_storage.url(str(file_or_name))
    except ValueError:
        return None
    return request.build_absolute_uri(url) if request is not None else url


def student_photo_url(request, student):
    """The student's own photo, falling back to the linked user's profile picture."""
    url = media_url(request, getattr(student, "photo", None))
    if url:
        return url
    user = getattr(student, "user", None)
    return media_url(request, getattr(user, "profile_picture", None)) if user else None
