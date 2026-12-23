"""Local mail attachment policy. A metadata denylist, NOT malware scanning."""
from __future__ import annotations

import re
import unicodedata

PREVIEW_BYTES = 64 * 1024
_BLOCK_EXT = frozenset("""exe dll com scr cpl sys msi msp bat cmd ps1 psm1 vbs vbe js jse
 wsf wsh hta jar lnk url reg scf sh bash command app apk dmg pkg iso img desktop
 html htm xhtml svg svgz mht mhtml eml msg docm dotm xlsm xlam pptm ppam
 zip rar 7z gz tgz bz2 xz tar cab""".split())
_BLOCK_MEDIA = frozenset("""text/html application/xhtml+xml image/svg+xml text/javascript
 application/javascript application/ecmascript text/ecmascript application/x-msdownload
 application/vnd.microsoft.portable-executable application/x-dosexec application/x-msi
 application/x-sh application/x-shellscript application/x-httpd-php application/java-archive
 application/zip application/x-zip-compressed application/x-rar-compressed
 application/vnd.rar application/x-7z-compressed application/x-tar application/gzip
 application/x-gzip application/x-xz application/x-bzip2 application/x-iso9660-image
 application/vnd.ms-outlook multipart/related""".split())
# Directional formatting characters in a filename can disguise its displayed suffix.
_BIDI = frozenset(chr(x) for x in (*range(0x202A, 0x202F), *range(0x2066, 0x206A),
                                    0x200E, 0x200F, 0x061C))
BLOCK_REASON = "This attachment type is blocked by the mailbox policy."


def _basename(name):
    return unicodedata.normalize("NFKC", str(name or "attachment")).replace("\\", "/").split("/")[-1]


def blocked(filename, content_type):
    name = _basename(filename).strip().rstrip(". ").casefold()
    kind = str(content_type or "").partition(";")[0].strip().lower()
    return (any(c in _BIDI for c in name) or any(x.strip() in _BLOCK_EXT for x in name.split(".")[1:])
            or name.endswith(".blocked") or kind in _BLOCK_MEDIA
            or kind.startswith(("message/", "multipart/")) or "macroenabled" in kind)


def stored_name(original, content_type):
    """Never lose an unsafe-name decision when sanitizing/truncating metadata."""
    result = re.sub(r"[^\w. ()+-]", "_", _basename(original)).strip(" .")[:150] or "attachment"
    if blocked(original, content_type) and not blocked(result, content_type):
        result = result[:142] + ".blocked"
    return result


def metadata(part):
    denied = blocked(part.get("filename"), part.get("content_type"))
    return {"safety": "blocked_by_policy" if denied else "not_scanned",
            "download_allowed": not denied,
            "preview_available": (not denied and part.get("content_type", "").lower() == "text/plain"
                                  and 0 <= part.get("size", PREVIEW_BYTES + 1) <= PREVIEW_BYTES)}


def annotate(message):
    parts = [{**a, **metadata(a)} for a in message.get("attachments", [])]
    return {**message, "attachments": parts,
            "raw_download_allowed": all(a["download_allowed"] for a in parts)}


def preview_text(data):
    if len(data) > PREVIEW_BYTES:
        raise ValueError("Text preview too large")
    # Reject binary and non-UTF-8; neutralize confusing formatting controls.
    text = data.decode("utf-8-sig", errors="strict")
    if any((ord(c) < 32 and c not in "\n\t\r") or 127 <= ord(c) < 160 for c in text):
        raise ValueError("Not a plain text attachment")
    return "".join("\ufffd" if c in _BIDI else c for c in text)
