"""Converter Studio's formats: their IDs, MIME types and file name extensions.

The API names a format by its ID (`jpg`, `docx`, `tgz`…). The table gives the MIME type of a
result (Dify files carry one) and lets a target be written as any of its extensions (`jpeg`,
`tif`, `tar.gz`). `GET /v1/formats` says which conversions the server runs right now; this table
only names formats.
"""

from __future__ import annotations

import mimetypes

# id: (MIME type, extensions, category), as Converter Studio defines them.
FORMATS: dict[str, tuple[str, tuple[str, ...], str]] = {
    "jpg": ("image/jpeg", ("jpg", "jpeg", "jpe", "jfif"), "image"),
    "png": ("image/png", ("png",), "image"),
    "webp": ("image/webp", ("webp",), "image"),
    "heic": ("image/heic", ("heic", "heif"), "image"),
    "avif": ("image/avif", ("avif",), "image"),
    "gif": ("image/gif", ("gif",), "image"),
    "bmp": ("image/bmp", ("bmp",), "image"),
    "tiff": ("image/tiff", ("tiff", "tif"), "image"),
    "ico": ("image/x-icon", ("ico",), "image"),
    "cr2": ("image/x-canon-cr2", ("cr2",), "image"),
    "nef": ("image/x-nikon-nef", ("nef",), "image"),
    "arw": ("image/x-sony-arw", ("arw",), "image"),
    "dng": ("image/x-adobe-dng", ("dng",), "image"),
    "mp4": ("video/mp4", ("mp4", "m4v"), "video"),
    "mov": ("video/quicktime", ("mov", "qt"), "video"),
    "mkv": ("video/x-matroska", ("mkv",), "video"),
    "avi": ("video/x-msvideo", ("avi",), "video"),
    "webm": ("video/webm", ("webm",), "video"),
    "flv": ("video/x-flv", ("flv",), "video"),
    "3gp": ("video/3gpp", ("3gp", "3g2"), "video"),
    "wmv": ("video/x-ms-wmv", ("wmv",), "video"),
    "mp3": ("audio/mpeg", ("mp3",), "audio"),
    "wav": ("audio/wav", ("wav",), "audio"),
    "m4a": ("audio/mp4", ("m4a",), "audio"),
    "aac": ("audio/aac", ("aac",), "audio"),
    "flac": ("audio/flac", ("flac",), "audio"),
    "ogg": ("audio/ogg", ("ogg", "oga"), "audio"),
    "opus": ("audio/opus", ("opus",), "audio"),
    "wma": ("audio/x-ms-wma", ("wma",), "audio"),
    "aiff": ("audio/aiff", ("aiff", "aif"), "audio"),
    "pdf": ("application/pdf", ("pdf",), "document"),
    "docx": (
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        ("docx",),
        "document",
    ),
    "doc": ("application/msword", ("doc",), "document"),
    "odt": ("application/vnd.oasis.opendocument.text", ("odt",), "document"),
    "rtf": ("application/rtf", ("rtf",), "document"),
    "txt": ("text/plain", ("txt", "text"), "document"),
    "md": ("text/markdown", ("md", "markdown"), "document"),
    "html": ("text/html", ("html", "htm"), "document"),
    "xlsx": (
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        ("xlsx",),
        "spreadsheet",
    ),
    "xls": ("application/vnd.ms-excel", ("xls",), "spreadsheet"),
    "ods": ("application/vnd.oasis.opendocument.spreadsheet", ("ods",), "spreadsheet"),
    "csv": ("text/csv", ("csv",), "spreadsheet"),
    "pptx": (
        "application/vnd.openxmlformats-officedocument.presentationml.presentation",
        ("pptx",),
        "presentation",
    ),
    "ppt": ("application/vnd.ms-powerpoint", ("ppt",), "presentation"),
    "odp": ("application/vnd.oasis.opendocument.presentation", ("odp",), "presentation"),
    "json": ("application/json", ("json",), "data"),
    "xml": ("application/xml", ("xml",), "data"),
    "yaml": ("application/yaml", ("yaml", "yml"), "data"),
    "epub": ("application/epub+zip", ("epub",), "ebook"),
    "mobi": ("application/x-mobipocket-ebook", ("mobi",), "ebook"),
    "azw3": ("application/vnd.amazon.ebook", ("azw3",), "ebook"),
    "fb2": ("application/x-fictionbook+xml", ("fb2",), "ebook"),
    "srt": ("application/x-subrip", ("srt",), "subtitle"),
    "vtt": ("text/vtt", ("vtt",), "subtitle"),
    "ass": ("text/x-ssa", ("ass", "ssa"), "subtitle"),
    "zip": ("application/zip", ("zip",), "archive"),
    "7z": ("application/x-7z-compressed", ("7z",), "archive"),
    "rar": ("application/vnd.rar", ("rar",), "archive"),
    "tar": ("application/x-tar", ("tar",), "archive"),
    "tgz": ("application/gzip", ("tar.gz", "tgz"), "archive"),
    "ttf": ("font/ttf", ("ttf",), "font"),
    "otf": ("font/otf", ("otf",), "font"),
    "woff": ("font/woff", ("woff",), "font"),
    "woff2": ("font/woff2", ("woff2",), "font"),
    "svg": ("image/svg+xml", ("svg",), "vector"),
    "eps": ("application/postscript", ("eps",), "vector"),
    "ai": ("application/illustrator", ("ai",), "vector"),
}

_BY_EXTENSION = {ext: fid for fid, (_, exts, _) in FORMATS.items() for ext in exts}
_BY_MIME = {mime: fid for fid, (mime, _, _) in FORMATS.items()}


def format_of_mime(value: object) -> str | None:
    """The format a MIME type names (`application/pdf` → `pdf`), or None."""
    if not isinstance(value, str):
        return None
    return _BY_MIME.get(value.split(";")[0].strip().lower())


def format_id(value: object) -> str | None:
    """The format ID for an ID or an extension (`JPEG`, `.tif`, `tar.gz`), or None."""
    if not isinstance(value, str):
        return None
    text = value.strip().lower().lstrip(".")
    if text in FORMATS:
        return text
    return _BY_EXTENSION.get(text)


def mime_type(fid: str | None, file_name: str | None = None) -> str:
    """The MIME type of a format, or what the file name suggests, or a generic one."""
    if fid and fid in FORMATS:
        return FORMATS[fid][0]
    if file_name:
        guessed = mimetypes.guess_type(file_name)[0]
        if guessed:
            return guessed
    return "application/octet-stream"


def extension_of(file_name: str | None) -> str | None:
    """The format a file name's extension names (`report.tar.gz` → `tgz`), or None."""
    if not file_name:
        return None
    lower = file_name.lower()
    if lower.endswith(".tar.gz"):
        return "tgz"
    if "." not in lower:
        return None
    return _BY_EXTENSION.get(lower.rsplit(".", 1)[1])
