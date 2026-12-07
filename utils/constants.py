"""
Application constants.
"""

SUPPORTED_MEDIA = (
    "photo",
    "video",
    "document",
    "audio",
    "voice",
    "video_note",
    "animation",
)

MAX_QUEUE_SIZE = 1000
MAX_MEDIA_GROUP_SIZE = 10
MAX_CAPTION_LENGTH = 1024

MEDIA_TYPE_TAGS = {
    "photo": "#Photo",
    "video": "#Video",
    "document": "#Document",
    "audio": "#Audio",
    "voice": "#Voice",
    "video_note": "#VideoNote",
    "animation": "#GIF",
    "album": "#Album",
}

# Telegram Bot API physical file transfer limits
BOT_API_MAX_DOWNLOAD_BYTES = 20 * 1024 * 1024  # 20 MB
BOT_API_MAX_UPLOAD_BYTES = 50 * 1024 * 1024    # 50 MB
LOCAL_API_MAX_BYTES = 2000 * 1024 * 1024       # 2000 MB (~2 GB)