# coding: utf-8

import io


def fake_file(content, name='/dummy-file.txt'):
    """Return a real file-like object usable as multipart payload by requests."""
    data = content if isinstance(content, bytes) else content.encode('utf-8')
    result = io.BytesIO(data)
    result.name = name
    return result
