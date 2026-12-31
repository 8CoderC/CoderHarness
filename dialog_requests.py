"""Decode the local chat form without embedding attachments in JSON."""

from dataclasses import dataclass
from access import MODES
from email import policy
from email.parser import BytesParser
import json
from pathlib import PureWindowsPath
import re

from dialogs import DIALOG_ID, Upload


FILE_LIMIT = 24 * 1024 * 1024
DEFAULT_REPLY_TOKENS = 8192
MAX_REPLY_TOKENS = 131072
REASONING_LEVELS = ("off", "low", "high", "xhigh", "improve3")
MEDIA = {
    "image/png", "image/jpeg", "image/webp",
    "video/mp4", "video/webm", "video/quicktime",
}


@dataclass(frozen=True)
class Draft:
    dialog_id: str | None
    revision: int
    prompt: str
    limit: int
    continuation: bool
    attachments: tuple[Upload, ...]
    project_id: str | None = None
    effort: str | None = None
    improve: int | None = None
    web_search: bool = False
    search_query: str = ""
    folder: str | None = None
    access: str = "ask"
    web_auto: bool = False


def reply_limit(fields):
    limit = fields.get("max_tokens", DEFAULT_REPLY_TOKENS)
    if type(limit) is not int or not 32 <= limit <= MAX_REPLY_TOKENS:
        raise ValueError("Лимит ответа должен быть от 32 до 131 072 токенов.")
    return limit


def read_draft(content_type, payload):
    attachments = []
    if content_type.startswith("multipart/form-data"):
        fields, attachments = _multipart(content_type, payload)
    else:
        fields = _object(payload)
    dialog_id = fields.get("dialog")
    if dialog_id is not None and (not isinstance(dialog_id, str) or not re.fullmatch(DIALOG_ID, dialog_id)):
        raise ValueError("Неверный идентификатор диалога.")
    project_id = fields.get("project")
    if project_id is not None and (not isinstance(project_id, str) or not re.fullmatch(DIALOG_ID, project_id)):
        raise ValueError("Неверный идентификатор проекта.")
    effort = fields.get("reasoning_effort")
    if effort is not None and effort not in REASONING_LEVELS:
        raise ValueError("Неизвестный уровень рассуждений.")
    revision = fields.get("revision", 0)
    if type(revision) is not int or revision < 0:
        raise ValueError("Неверная версия диалога.")
    limit = reply_limit(fields)
    prompt = fields.get("prompt", "")
    if not isinstance(prompt, str):
        raise ValueError("Сообщение должно быть текстом.")
    continuation = fields.get("continuation", False)
    if type(continuation) is not bool:
        raise ValueError("Неверный параметр продолжения.")
    improve = fields.get("improve")
    search = fields.get("web_search", False)
    web_auto = fields.get("web_auto", False)
    if type(web_auto) is not bool or (web_auto and not search):
        raise ValueError("Проверьте разрешение на доступ к сети.")
    query = fields.get("search_query", "")
    if type(search) is not bool or not isinstance(query, str) or len(query) > 180 or (query and not search):
        raise ValueError("Проверьте параметры веб-поиска.")
    if continuation and (search or improve is not None):
        raise ValueError("Продолжение использует сохранённый ответ и его источники.")
    if improve is not None:
        if (type(improve) is not int or not 0 < improve < 2**63 or not dialog_id or prompt or attachments):
            raise ValueError("Для улучшения выберите сохранённый ответ.")
    elif continuation:
        if not dialog_id or prompt or attachments:
            raise ValueError("Продолжение использует уже сохранённый диалог.")
    elif not prompt.strip() and not any(file.kind != "text" for file in attachments):
        raise ValueError("Добавьте текст или вложение.")
    folder = fields.get("folder")
    if folder is not None and (dialog_id or not isinstance(folder, str) or (folder and not re.fullmatch(DIALOG_ID, folder))):
        raise ValueError("Выберите папку в приложении.")
    access = fields.get("access", "ask")
    if access not in MODES:
        raise ValueError("Неизвестный режим доступа.")
    return Draft(dialog_id, revision, prompt.strip(), limit, continuation, tuple(attachments), project_id, effort,
                 improve, search, query.strip(), folder, access, web_auto)


def _object(payload):
    value = json.loads(payload)
    if not isinstance(value, dict):
        raise ValueError("Ожидался объект JSON.")
    return value


def _multipart(content_type, payload):
    header = f"Content-Type: {content_type}\r\nMIME-Version: 1.0\r\n\r\n".encode("ascii")
    message = BytesParser(policy=policy.default).parsebytes(header + payload)
    if not message.is_multipart() or message.defects:
        raise ValueError("Не удалось прочитать вложения.")
    fields = None
    attachments = []
    for part in message.iter_parts():
        key = part.get_param("name", header="content-disposition")
        data = part.get_payload(decode=True)
        if key == "request" and fields is None and data is not None:
            fields = _object(data)
        elif key == "files" and part.get_filename() and data is not None:
            attachments.append(_upload(part, data))
        else:
            raise ValueError("Неизвестное поле формы диалога.")
    if fields is None:
        raise ValueError("Отсутствует сообщение.")
    return fields, attachments


def _upload(part, data):
    if len(data) > FILE_LIMIT:
        raise ValueError("Файл больше 24 МиБ.")
    # The original name is a display label. Stored references use the attachment ID.
    name = PureWindowsPath(part.get_filename()).name.strip()
    if not name or any(ord(char) < 32 or char == "\x7f" for char in name):
        raise ValueError("Неверное имя вложения.")
    name = name[:255]
    suffix = PureWindowsPath(name).suffix.lower()
    if suffix in {".txt", ".md"}:
        return Upload(name, "text", "text/plain" if suffix == ".txt" else "text/markdown", data)
    mime = part.get_content_type()
    if mime not in MEDIA or not data:
        raise ValueError("Выберите текст, изображение или видео поддерживаемого формата.")
    return Upload(name, mime.split("/", 1)[0], mime, data)
